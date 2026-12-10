"""运行时路由：把每一轮用户输入归到一条执行分支（条件跳转的判据）。

为什么路由放在中间件、而不是另画一张 LangGraph：
- ``create_agent`` 编出来的图内部只有 model / tools 两个节点，条件分支只能用
  ``jump_to`` 表达（docs/10 §1）；自己重画一张图会丢掉中断恢复与流式事件，
  代价远大于收益。
- 分类**只走规则**，零额外模型调用、可解释、可单测；没命中任何规则就是
  ``default``，行为与改造前完全一致 —— 这是可以随时关掉的加法。

路由表（优先级从上到下）：

    command  用户显式指令（/联网 /站内 /出题 …）
    chat     寒暄 / 致谢 / 问身份 / 问能力 —— before_agent 直接结束，不调模型
    study    出题 / 计划 / 大纲 / 讲解
    web      时效性问题（最新 / 招生简章 / 分数线 …）
    clarify  指代不明或过短（「这个」「然后呢」）—— 先 ask_user 澄清
    platform 站内资料检索（课件 / 笔记 / 真题 …）
    default  其余（保持原行为）

``ROUTE_TOOLS`` 是「动态修改」的落点：每轮只把该分支需要的工具绑给模型，
不重建 agent、不改图结构。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# 分支的中文名：SSE stats / 前端角标直接展示
ROUTE_LABELS: dict[str, str] = {
    "chat": "闲聊",
    "study": "学习辅助",
    "web": "联网核实",
    "clarify": "澄清追问",
    "platform": "站内资料",
    "default": "常规问答",
}

# 每个分支允许模型看到的工具；None = 不裁剪（保持全部工具）
ROUTE_TOOLS: dict[str, tuple[str, ...] | None] = {
    "study": (
        "retrieve_notes",
        "search_resources",
        "generate_quiz",
        "make_study_plan",
        "build_outline",
        "ask_user",
    ),
    "web": ("retrieve_notes", "search_resources", "web_search", "ask_user"),
    "platform": ("retrieve_notes", "search_resources", "ask_user"),
    "clarify": None,
    "default": None,
    "chat": None,
}

# 站内自带的工具名：按分支裁剪时只动这些；外部 MCP 工具不参与裁剪
# （它们不是每个分支的固定角色，裁剪掉等于让服务白装）
BUILTIN_TOOL_NAMES = frozenset({
    "retrieve_notes",
    "search_resources",
    "web_search",
    "generate_quiz",
    "make_study_plan",
    "build_outline",
    "ask_user",
})

# 每个分支追加到 system prompt 的约束（build_prompt 里注入）
ROUTE_HINTS: dict[str, str] = {
    "study": (
        "本轮走学习辅助分支：必须调用对应的学习工具（generate_quiz / "
        "make_study_plan / build_outline）或 retrieve_notes，不要用通用知识替代站内内容；"
        "卡片内容由界面渲染，正文只写一句引导或点评。"
    ),
    "web": (
        "本轮走联网核实分支：先调用 web_search 查证，再结合站内笔记作答；"
        "联网不可用时如实说明，不要编造网页结果。"
    ),
    "platform": (
        "本轮走站内资料分支：只使用 retrieve_notes / search_resources 检索平台内容，"
        "禁止调用 web_search；查不到就说平台暂未收录。"
    ),
    "clarify": (
        "本轮用户表述不完整：先调用 ask_user 澄清（一次只问一个问题，给出 2-4 个选项），"
        "不要猜着回答，也不要追问已经明确的信息。"
    ),
}

# 把 stream_answer 拼进用户消息的系统标记切掉，只留用户原话
_MARKER_SPLIT = re.compile(r"\n\n\[(?:资料上下文|本轮指令)\]")

_COMMAND_ROUTE: dict[str, str] = {
    "web": "web",
    "platform": "platform",
    "quiz": "study",
    "plan": "study",
    "outline": "study",
    "explain": "study",
    "compact": "default",
}

# 寒暄 / 致谢必须整句匹配：「你好，帮我出题」不能被当成闲聊
_SMALLTALK: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "greeting",
        re.compile(
            r"^(你好|您好|hi|hello|hey|在吗|在不在|早上好|中午好|晚上好|早安|晚安)"
            r"[呀啊哈呢~!！。,.，?？… ]*$",
            re.I,
        ),
        "你好👋 我是 NeuShare 的 AI 学习助手。可以直接问课程问题，"
        "也能用 /出题、/计划、/梳理 让我基于站内资料帮你复习。",
    ),
    (
        "thanks",
        re.compile(r"^(谢谢|多谢|感谢|谢了|辛苦了|好的|好|ok|嗯嗯|收到)[呀啊哈呢~!！。,.，?？… ]*$", re.I),
        "不客气～ 还要出题、列计划或查资料，随时说。",
    ),
    (
        "identity",
        re.compile(r"(你是谁|你叫什么|你是什么|介绍一下你自己|你是真人吗|你是机器人吗)"),
        "我是 NeuShare（校园学习资料分享平台）的 AI 学习助手：基于站内笔记回答，"
        "需要时效信息时会联网核实，也能出题、做计划、梳理大纲。",
    ),
    (
        "capability",
        re.compile(r"(你能做什么|你会什么|你能干什么|你有什么功能|有什么功能|怎么用你)"),
        "我能做四件事：① 基于站内笔记回答问题并标引用；② 出题自测；"
        "③ 生成按天推进的学习计划；④ 把资料梳理成大纲。时效性问题会联网查证。",
    ),
)

_STUDY_RE = re.compile(
    r"(出题|出几道|出一道|自测|测验|练习题|刷题|错题|学习计划|复习计划|"
    r"大纲|知识框架|思维导图|梳理|讲解|费曼|考点|总结一下)"
)
_WEB_RE = re.compile(
    r"(最新|今年|去年|明年|官网|招生简章|招生|分数线|政策|报名时间|考试时间|"
    r"考试大纲|版本更新|更新日志|新闻|实时|价格|排名|多少分|录取|保研政策)"
)
_CLARIFY_RE = re.compile(
    r"^(这个|那个|这|那|它|他|她|这些|那些|这里|那里|然后呢|那然后|怎么办|"
    r"然后|继续|还有呢|详细点|具体点|再具体点|不懂|没懂|啥意思)"
    r"[?？。!！…\s]*$"
)
_PLATFORM_RE = re.compile(
    r"(课件|笔记|资料|教材|真题|习题|试卷|讲义|ppt|pdf|word|视频|课程|网课|"
    r"章节|复习资料)",
    re.I,
)
_CONTINUE_RE = re.compile(
    r"^(再来|再出|再给我|继续|换一批|换一组|换个|还有吗|不够|太难|太简单|"
    r"简单点|难一点|多来点|少来点)"
)
# 只有标点、没有内容的输入（"?", "？？"）也算「没说清」
_PUNCT_ONLY_RE = re.compile(r"[?？。!！…\s]+")


@dataclass(frozen=True)
class RouteDecision:
    """一轮路由的结论；写进图状态，也用于 SSE 透出。"""

    route: str
    reason: str
    reply: str = ""

    @property
    def label(self) -> str:
        return ROUTE_LABELS.get(self.route, self.route)

    def as_dict(self) -> dict:
        return {"route": self.route, "label": self.label, "reason": self.reason}


def clean_question(text: str) -> str:
    """去掉 stream_answer 追加的「资料上下文 / 本轮指令」标记，只留用户原话。"""
    return _MARKER_SPLIT.split(text or "", maxsplit=1)[0].strip()


def route_hint(route) -> str:
    """按状态里的 route 取分支约束；未知分支返回空串（不改提示词）。"""
    if not isinstance(route, dict):
        return ""
    return ROUTE_HINTS.get(str(route.get("route") or ""), "")


def classify_route(
    question: str,
    *,
    command: str | None = None,
    previous: str = "",
    resource_id: int | None = None,
) -> RouteDecision:
    """纯规则分类：不联网、不调模型，任何异常输入都落到 default。

    previous 是上一轮的分支（存于图状态）：用户说「再来一道」「太难了」这类
    省略式追问时沿用上一轮分支，避免每句话都要出现关键词才能命中。
    """
    text = clean_question(question)

    if command in _COMMAND_ROUTE:
        return RouteDecision(_COMMAND_ROUTE[command], f"command:{command}")

    prev = previous if previous in {"study", "web", "platform"} else ""
    if prev and _CONTINUE_RE.match(text):
        return RouteDecision(prev, f"continue:{prev}")

    if len(text) <= 24:
        for kind, pattern, reply in _SMALLTALK:
            if pattern.search(text):
                return RouteDecision("chat", f"smalltalk:{kind}", reply)

    if _STUDY_RE.search(text):
        return RouteDecision("study", "keyword:study")
    if _WEB_RE.search(text):
        return RouteDecision("web", "keyword:web")
    if text and not _PUNCT_ONLY_RE.sub("", text):
        return RouteDecision("clarify", "short_or_pronoun")
    if _CLARIFY_RE.match(text) or text in {"咋办", "然后", "继续"}:
        return RouteDecision("clarify", "short_or_pronoun")
    if _PLATFORM_RE.search(text):
        return RouteDecision("platform", "keyword:platform")
    if resource_id:
        # 用户正在看某份资料：默认按站内资料分支走更稳
        return RouteDecision("platform", "resource_context")
    return RouteDecision("default", "fallback")
