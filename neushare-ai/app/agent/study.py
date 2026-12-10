"""辅助学习能力的「确定性内核」：出题 / 学习计划 / 知识大纲 / 追问建议。

这份文件里的函数有四个共同约定，改动前请先读：

1. **只用真实资料**：输入必须是站内检索返回的笔记片段（``notes``）；
   查不到资料就返回 ``mode="empty"`` + 明确说明，绝不凭空编题、编资料、编计划里的资源。
   项目护栏（guardrails.py）要求「不编造资源标题/链接/数字」，这里遵守同一口径。
2. **纯函数**：只接收普通的 list / dict，返回普通 dict；不连数据库、不发网络、不调大模型、
   不需要任何 API Key。所以离线、无 Key 也能跑单测（tests/test_study.py）。
3. **确定性**：同样的输入永远得到同样的输出。题目、计划、大纲由规则生成，
   擅长「主动回忆 + 复习节奏」这类不依赖文采的事；讲解与润色交给 LangGraph 里的模型。
4. **工具只是薄壳**：LangChain 的 ``@tool`` 在 study_tools.py 里，负责「取资料 → 调这里 →
   包成 JSON」。真正的学习逻辑集中在本文件，方便单独测试与替换。

面向零基础的说明：``dict`` 就是「键值对的字典」，``list`` 就是「列表」；
返回给前端的 JSON 就是这些字典/列表序列化后的文本。
"""
from __future__ import annotations

import re
from collections import OrderedDict

# 一次最多出几道题：太多会刷屏，也会让工具消息挤占模型上下文
MAX_QUIZ_ITEMS = 6
# 计划天数上下限：低于 1 没意义，高于 60 天的计划基本没人会照着执行
MIN_PLAN_DAYS = 1
MAX_PLAN_DAYS = 60

# 句子切分：中文句号/感叹号/问号/分号后面断开，换行也断开
_SENT_SPLIT = re.compile(r"(?<=[。！？；])\s*|\n+")
# 可以挖空的「考点」：行内代码、书名号、引号、英文术语、数字+单位
_TOKEN_RE = re.compile(
    r"`([^`]{2,40})`"
    r"|《([^》]{2,40})》"
    r"|「([^」]{2,40})」"
    r"|\b([A-Za-z][A-Za-z0-9_+#.\-]{2,30})\b"
    r"|(\d+(?:\.\d+)?(?:%|年|月|日|次|个|条|种|分|秒|MB|GB|KB)?)"
)
# 「A 是 B」这类定义句：可以把 B 挖掉，让用户主动回忆定义。
# 连接词要按「长词优先」排列：遇到「A 是指 B」时若只匹配「是」，
# 答案会变成「指 B」这种别扭的残句（离线演练抓到过，见 tests/test_study.py）。
_DEF_RE = re.compile(r"^(.{2,26}?)(?:是指|指的是|定义为|称为|是|指|即)(.+)$")
# 纯编号（1.1 / 3. / 第一章）不是考点：真实 PDF 笔记里的章节号会被挖成
# 「____ 函数的概念与性质」，答案是「1.1」，这种题毫无意义。
_NUMBERING_RE = re.compile(r"^[（(]?[\d０-９]+(?:[.．、)）][\d０-９]+)*[.．、)）]?$")
# 括号没配对的句子多半是切句切坏的碎片（真实 PDF 的「…（必背！」），别拿它出题
_BRACKET_PAIRS = (("（", "）"), ("(", ")"), ("【", "】"))
# 英文高频虚词不能当考点，否则会出「the 是什么」这种废题
_STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "are", "not",
    "you", "your", "use", "using", "can", "will", "has", "have", "into",
    "var", "int", "str", "def", "class", "return", "true", "false",
    "None", "null", "self", "http", "https", "www", "com",
}
# 判定「这一句像知识点」的关键词；知识大纲优先挑这些句子
_KEY_SENTENCE_WORDS = (
    "是", "指", "包括", "分为", "称为", "定义", "特点", "区别", "步骤",
    "注意", "定理", "公式", "算法", "原则", "因为", "所以", "条件", "结论",
    "优点", "缺点", "适用", "流程", "核心", "关键",
)

# 每个复习阶段的每日任务模板（{topic} 会被替换成用户真正问的主题）
_PHASE_TASKS = {
    "摸底": [
        "快速浏览 {topic} 的目录与大纲，标出已会 / 不会的点",
        "用 /出题 {topic} 做一次自测，把不会的点记下来",
    ],
    "基础": [
        "按章节精读 {topic} 的定义与公式，每节写 3 行自己的笔记",
        "把 {topic} 的关键概念合上资料复述一遍",
    ],
    "强化": [
        "做 {topic} 的典型题，限时完成后订正",
        "把错题按知识点归类，回看对应的站内笔记",
    ],
    "复盘": [
        "用 /梳理 {topic} 重建一遍知识框架",
        "重做 /出题 {topic}，重点检查上次标记「没会」的点",
    ],
    "集中突破": [
        "用 /梳理 {topic} 找出框架里最薄的一环",
        "针对这一环做 /出题 {topic} 自测并订正",
    ],
}
# days >= 4 时四个阶段的权重（总和不必是 100，按比例分配即可）
_PHASE_WEIGHTS = OrderedDict([("摸底", 1), ("基础", 3), ("强化", 4), ("复盘", 2)])
# 简化的间隔重复节奏：第 1、3、7 天后回顾（对应艾宾浩斯曲线的常见简化版）
_REVIEW_OFFSETS = (1, 3, 7)


# ---------------------------------------------------------------- 通用小工具

def _text(value) -> str:
    """把任意输入安全地转成去掉首尾空格的字符串；None 变成空串。"""
    return "" if value is None else str(value).strip()


def _sentences(text: str, min_len: int = 10) -> list[str]:
    """把一段笔记切成句子，丢掉太短的碎片段。"""
    parts = _SENT_SPLIT.split(text or "")
    return [p.strip() for p in parts if p and len(p.strip()) >= min_len]


def _source_title(note: dict) -> str:
    return _text(note.get("title")) or _text(note.get("file_name")) or "站内笔记"


def _ref_of(note: dict) -> int:
    """引用编号：与 retrieve_notes 返回的 ref 一致，正文写 [1] 就能对上来源卡片。"""
    try:
        return int(note.get("ref") or 0)
    except (TypeError, ValueError):
        return 0


# ---------------------------------------------------------------- ① 主动回忆小测

def _make_cloze(sentence: str) -> tuple[str, str, str] | None:
    """把一句话改造成填空题，返回 (题干, 答案, 题型)；改造不了就返回 None。

    优先级：显式标记（代码/书名号/引号） > 英文术语 > 数字 > 「A 是 B」定义句。
    每一步都只从**原句里真实出现过的内容**里挖空，答案一定是原文的子串。
    """
    if any(sentence.count(left) != sentence.count(right) for left, right in _BRACKET_PAIRS):
        return None  # 括号不配对：多半是切句切坏的碎片
    candidates: list[str] = []
    for match in _TOKEN_RE.finditer(sentence):
        token = next((g for g in match.groups() if g), "")
        token = token.strip()
        if not (2 <= len(token) <= 40):
            continue
        if token.lower() in _STOPWORDS or token.isdigit() or _NUMBERING_RE.match(token):
            continue
        candidates.append(token)
    # 长术语更像考点：先挖长的，避免把 "process" 从 "process scheduling" 里挖走
    for token in sorted(set(candidates), key=len, reverse=True):
        if token in sentence:
            question = sentence.replace(token, "____", 1)
            return question, token, "cloze"

    definition = _DEF_RE.match(sentence)
    if definition:
        answer = definition.group(2).strip("。；，, ")
        if 2 <= len(answer) <= 60 and answer in sentence:
            return sentence.replace(answer, "____", 1), answer, "definition"
    return None


def build_quiz(
    topic: str,
    notes: list[dict] | None,
    count: int = 4,
    max_distance: float | None = None,
) -> dict:
    """基于站内笔记生成一套「先想再看答案」的自测题。

    参数：
      topic  用户想测的知识点（如「进程调度」）
      notes  retrieve_notes 风格的片段列表，每项至少含 snippet，建议带 title/ref
      count  期望题数（1..MAX_QUIZ_ITEMS）
      max_distance  只从「检索距离 ≤ 该值」的片段出题（None/<=0 表示不过滤）。
                    出题要求高精确率：从跑题的片段挖空，用户看到的就是错题，
                    所以宁可少出几道，也不拿不相关的笔记凑数。

    返回 dict（会被 study_tools 包进 ``quiz`` 字段推给前端）：
      {topic, mode: local|recall|empty, count, items: [...], notice}
      items 每项：{id, type, question, answer, hint, ref, source_title, explanation}
    """
    topic = _text(topic)[:80] or "该知识点"
    try:
        count = max(1, min(int(count or 4), MAX_QUIZ_ITEMS))
    except (TypeError, ValueError):
        count = 4

    items: list[dict] = []
    seen_answers: set[str] = set()
    per_source: dict[str, int] = {}
    valid_notes = [n for n in (notes or []) if isinstance(n, dict) and _text(n.get("snippet"))]
    raw_notes = valid_notes
    if max_distance and max_distance > 0:
        kept: list[dict] = []
        for note in valid_notes:
            try:
                distance = float(note.get("score"))
            except (TypeError, ValueError):
                distance = -1.0  # 没有距离信息（单测构造的数据）一律保留
            if distance < 0 or distance <= max_distance:
                kept.append(note)
        valid_notes = kept

    for note in valid_notes:
        if len(items) >= count:
            break
        title = _source_title(note)
        ref = _ref_of(note)
        if per_source.get(title, 0) >= 2:  # 同一份笔记最多出 2 题，保证覆盖面
            continue
        for sentence in _sentences(_text(note.get("snippet")), min_len=12):
            if len(items) >= count or len(sentence) > 160:
                break
            made = _make_cloze(sentence)
            if not made:
                continue
            question, answer, kind = made
            key = answer.strip().lower()
            if key in seen_answers:
                continue
            seen_answers.add(key)
            per_source[title] = per_source.get(title, 0) + 1
            items.append({
                "id": len(items) + 1,
                "type": kind,
                "question": question[:220],
                "answer": answer,
                "hint": f"来自「{title}」" + (f" [{ref}]" if ref else ""),
                "ref": ref,
                "source_title": title,
                "explanation": sentence[:300],
            })

    # 一个空都挖不出来时，退回「概念回忆题」：仍然只用原文片段当参考答案，不编内容
    if not items and valid_notes:
        note = valid_notes[0]
        snippet = _text(note.get("snippet"))
        title = _source_title(note)
        items.append({
            "id": 1,
            "type": "recall",
            "question": f"合上资料，复述「{topic}」在「{title}」里讲了哪些要点？",
            "answer": snippet[:180],
            "hint": f"参考答案来自「{title}」" + (f" [{_ref_of(note)}]" if _ref_of(note) else ""),
            "ref": _ref_of(note),
            "source_title": title,
            "explanation": snippet[:300],
        })

    if not items:
        notice = "站内没有检索到相关笔记，本次不出题，避免凭空编题。可先用 /站内 换个关键词找资料。"
        if raw_notes and not valid_notes:
            notice = (
                "检索到的笔记与这个主题相关度太低，本次不出题，避免出跑题的题。"
                "换个更具体的知识点试试，比如「进程调度算法」而不是「操作系统」。"
            )
        return {
            "topic": topic, "mode": "empty", "count": 0, "items": [],
            "notice": notice,
        }
    mode = "local" if items[0]["type"] != "recall" else "recall"
    return {
        "topic": topic,
        "mode": mode,
        "count": len(items),
        "items": items,
        "notice": "题目由站内笔记原句生成，答案以原句为准；点「没会」会把这个知识点记进长期记忆，方便下次复习。",
    }


# ---------------------------------------------------------------- ② 学习计划

def _phases_for(days: int) -> list[tuple[str, int]]:
    """按天数划分复习阶段，返回 [(阶段名, 天数), ...]，天数之和严格等于 days。"""
    if days == 1:
        return [("集中突破", 1)]
    if days == 2:
        return [("基础", 1), ("复盘", 1)]
    if days == 3:
        return [("基础", 1), ("强化", 1), ("复盘", 1)]

    names = list(_PHASE_WEIGHTS)
    weights = list(_PHASE_WEIGHTS.values())
    total = sum(weights)
    counts = [max(1, round(days * w / total)) for w in weights]
    # 四舍五入可能让总和偏大/偏小，逐天修正到精确等于 days
    while sum(counts) > days:
        i = max(range(len(counts)), key=lambda j: counts[j])
        if counts[i] <= 1:
            break
        counts[i] -= 1
    while sum(counts) < days:
        # 补给「权重占比与当前分配差距最大」的阶段
        i = max(range(len(counts)), key=lambda j: days * weights[j] / total - counts[j])
        counts[i] += 1
    return list(zip(names, counts))


def build_study_plan(
    topic: str,
    days: int = 7,
    resources: list[dict] | None = None,
) -> dict:
    """生成按天推进、带间隔复习点的学习计划。

    计划骨架由规则生成（阶段、每日任务、复习点）；资料推荐只能来自 ``resources``
    （站内真实检索结果），没有就明确留空，绝不编造资源标题或 ID。
    """
    topic = _text(topic)[:80] or "该主题"
    # 注意：不能写 ``days or 7`` —— 用户显式传 0 会被当成「没传」而变成 7 天，
    # 而 clamp 的口径是「至少 1 天」。None 才回落到默认 7 天。
    try:
        raw = 7 if days is None else int(days)
        days = max(MIN_PLAN_DAYS, min(raw, MAX_PLAN_DAYS))
    except (TypeError, ValueError):
        days = 7

    safe_resources = []
    for r in (resources or []):
        if not isinstance(r, dict):
            continue
        rid = r.get("resource_id")
        title = _text(r.get("title"))
        if rid and title:
            safe_resources.append({"resource_id": rid, "title": title[:60]})
    safe_resources = safe_resources[:3]

    phases = _phases_for(days)
    schedule: list[dict] = []
    day_no = 0
    for phase, n_days in phases:
        for _ in range(n_days):
            day_no += 1
            tasks = [t.format(topic=topic) for t in _PHASE_TASKS[phase]]
            reviews = [day_no - offset for offset in _REVIEW_OFFSETS if day_no - offset >= 1]
            schedule.append({
                "day": day_no,
                "phase": phase,
                "goal": f"{phase}：{topic}" + ("（结合站内资料）" if safe_resources else ""),
                "tasks": tasks,
                # 简化的间隔重复：今天顺带回顾第 1/3/7 天前的内容
                "review_days": reviews,
                "checkpoint": f"用 /出题 {topic} 自测第 {day_no} 天内容；不会的点点「没会」记录下来",
                "resource_ids": [r["resource_id"] for r in safe_resources] if day_no <= 2 else [],
            })

    return {
        "study_plan": {
            "topic": topic,
            "days": days,
            "mode": "local" if safe_resources else "no_resources",
            "schedule": schedule,
            "resources": safe_resources,
            "review_policy": "每 1 / 3 / 7 天回顾一次，复习点已标在对应日期上",
            "note": (
                "计划里的资料来自站内检索；若 resources 为空，说明暂未找到配套资料，"
                "请如实告知用户，不要补写不存在的资料。"
            ),
        },
        "summary": f"已生成 {days} 天「{topic}」学习计划，含 {len(safe_resources)} 份站内资料",
    }


# ---------------------------------------------------------------- ③ 知识大纲

def _is_key_sentence(sentence: str) -> bool:
    if any(w in sentence for w in _KEY_SENTENCE_WORDS):
        return True
    # 带冒号或顿号列举的长句通常也是知识点
    return len(sentence) >= 24 and ("：" in sentence or "、" in sentence)


def build_outline(
    topic: str,
    notes: list[dict] | None,
    max_sections: int = 4,
    max_points: int = 3,
) -> dict:
    """把散落的笔记片段按来源聚成一份知识大纲（层级结构，前端渲染成卡片）。"""
    topic = _text(topic)[:80] or "该主题"
    groups: OrderedDict[str, list[dict]] = OrderedDict()
    for note in notes or []:
        if not isinstance(note, dict) or not _text(note.get("snippet")):
            continue
        groups.setdefault(_source_title(note), []).append(note)

    sections = []
    for title, group in list(groups.items())[:max(1, min(int(max_sections or 4), 8))]:
        points: list[dict] = []
        for note in group:
            sentences = _sentences(_text(note.get("snippet")), min_len=8)
            picked = [s for s in sentences if _is_key_sentence(s)] or sentences[:1]
            for sentence in picked:
                if len(points) >= max(1, min(int(max_points or 3), 6)):
                    break
                points.append({"text": sentence[:140], "ref": _ref_of(note)})
            if len(points) >= max_points:
                break
        if points:
            sections.append({"title": title, "points": points})

    if not sections:
        return {
            "outline": {
                "topic": topic, "mode": "empty", "sections": [],
                "notice": "站内没有检索到相关笔记，无法生成知识大纲；请如实说明，不要凭印象补写。",
            },
            "summary": "无站内资料，未生成大纲",
        }
    return {
        "outline": {
            "topic": topic,
            "mode": "local",
            "sections": sections,
            "notice": "大纲条目均摘自站内笔记原句，[编号] 对应本轮引用来源。",
        },
        "summary": f"已整理 {len(sections)} 组、{sum(len(s['points']) for s in sections)} 个要点",
    }


# ---------------------------------------------------------------- ④ 追问建议

def build_suggestions(
    question: str,
    sources: list[dict] | None = None,
    resources: list[dict] | None = None,
    has_quiz: bool = False,
    limit: int = 3,
) -> list[str]:
    """每轮结束后给 3 条可点击的追问，降低「不知道接着问什么」的成本。

    纯规则生成、零额外模型调用；所有文案里的主题都来自用户本轮问题或真实命中来源。
    """
    question = _text(question)
    if not question:
        return []
    topic = re.sub(r"^/\S+\s*", "", question).strip()[:16] or "这个知识点"
    sources = [s for s in (sources or []) if isinstance(s, dict)]
    resources = [r for r in (resources or []) if isinstance(r, dict)]
    first_title = _source_title(sources[0]) if sources else ""

    candidates: list[str] = []
    if first_title:
        candidates.append(f"「{first_title[:16]}」里还有哪些易错点？")
    if has_quiz:
        candidates.append(f"再出几道「{topic}」的题")
    else:
        candidates.append(f"用 /出题 测一下「{topic}」")
    candidates.append(f"用 /梳理 整理「{topic}」的知识框架")
    if resources:
        candidates.append("推荐资料里哪份最适合先学？")
    candidates.append(f"把「{topic}」换个更简单的说法讲一遍")
    candidates.append(f"给我一个「{topic}」的具体例子")

    result: list[str] = []
    for item in candidates:
        if item not in result and len(item) <= 42:
            result.append(item)
        if len(result) >= max(1, min(int(limit or 3), 5)):
            break
    return result


# ---------------------------------------------------------------- ⑤ 自评 → 长期记忆

def format_progress_memory(topic: str, mastered: bool, item_id: int | None = None) -> str:
    """把「会了 / 没会」的自评转成一条可注入 system prompt 的长期记忆文本。

    写入的是 ``category=progress``（学习进度），下一轮对话的模型会看到它，
    从而优先照顾用户还没掌握的知识点。这里不写日期，避免制造「过期」的假精确。
    """
    topic = _text(topic)[:60] or "未命名知识点"
    where = f"第 {item_id} 题" if item_id else "知识点自评"
    state = "已掌握" if mastered else "未掌握，建议按 1 / 3 / 7 天间隔复习"
    return f"[自测] {topic}｜{where}｜{state}"[:500]
