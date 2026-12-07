"""从一轮「问 + 答」里提取值得跨会话记住的用户信息。

设计要点：
  - 放在响应结束后后台跑，不阻塞 SSE，也不影响本轮回答；
  - 用最低成本配置（thinking=False + effort=low），提不出东西就返回 []；
  - 只提取「下次会话还有用」的稳定信息，不记录一次性提问与临时情绪；
  - 落库前由 store.add_memory 做去重，重复记忆不会无限膨胀。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re

from app.agent.llm import get_llm
from app.config import settings
from app.memory import store

log = logging.getLogger("memory.extract")

# 单轮回答只截取前这么多字参与提取：偏好通常在开头就出现了
ANSWER_CLIP = 1500

EXTRACT_PROMPT = """你是用户记忆提取器。从下面这一轮对话里，提取值得「下次会话」继续使用的用户信息。

只提取四类，且必须满足：下次换一个会话，这条信息还有用。
- goal        学习目标（目标院校/专业、考证、某门课的长期目标）
- preference  偏好与习惯（回答顺序、详略程度、语言风格、关注点、反感什么）
- progress    学习进度（学到第几章、复习到哪、已完成什么）
- fact        稳定基本信息（年级、专业、目标院校）

硬性规则：
1. 只提取用户**明确说过**的内容，不要推测，不要脑补。
2. 没有问题就返回空数组 []，不要硬凑。
3. 每条 content 不超过 60 字，写成陈述句。
4. 不要提取：这一轮的临时问题、情绪波动、平台资源 ID、助手自己的说法。
5. 输出严格 JSON 数组，不要解释、不要 markdown 代码块：
   [{"category":"preference","content":"用户喜欢先看代码再看原理"}]

用户问题：
{question}

助手回答（可能被截断）：
{answer}
"""


def _clean_key(key) -> str:
    """模型偶尔输出 {"\\"category\\": ...} 这种带转义引号的 key，统一剥掉。"""
    return str(key).strip().strip('"').strip("'").strip()


def _parse(text: str) -> list[dict]:
    """容错解析模型输出：截取第一个 JSON 数组，忽略前后噪声。"""
    if not text:
        return []
    m = re.search(r"\[.*\]", text, re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except Exception:  # noqa: BLE001
        return []
    if not isinstance(data, list):
        return []
    out = []
    for item in data:
        if not isinstance(item, dict):
            continue
        # 归一化 key：兼容带引号 / 带空格的脏 key
        norm = {_clean_key(k): v for k, v in item.items()}
        content = str(norm.get("content") or "").strip()
        category = str(norm.get("category") or "").strip()
        if content and category in store.CATEGORIES:
            out.append({"category": category, "content": content[:60]})
    return out[:5]


async def extract_and_save(user_id, conversation_id, question: str, answer: str) -> int:
    """后台任务入口：提取并落库，返回新增条数。任何异常都吞掉，不影响主流程。"""
    if not user_id or not question or not answer:
        return 0
    try:
        llm = get_llm(thinking=False, reasoning_effort="low")
        # 注意：prompt 里含 JSON 示例的 {}，不能用 str.format（会被当占位符），
        # 必须用 replace 精确替换两个占位符。
        prompt = EXTRACT_PROMPT.replace(
            "{question}", question[:800]
        ).replace("{answer}", answer[:ANSWER_CLIP])
        res = await llm.ainvoke([{"role": "user", "content": prompt}])
        content = getattr(res, "content", "") or ""
        if isinstance(content, list):
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        items = _parse(content)
        saved = 0
        for it in items:
            mid = store.add_memory(
                user_id,
                it.get("category"),
                it.get("content"),
                source_conversation_id=conversation_id,
            )
            if mid:
                saved += 1
        if saved:
            log.info("memory extracted: user=%s conversation=%s +%d", user_id, conversation_id, saved)
        return saved
    except Exception as e:  # noqa: BLE001
        log.warning("memory extract failed: user=%s err=%s", user_id, e)
        return 0


# 保持后台任务引用，避免被 GC 提前回收
_BG_TASKS: set[asyncio.Task] = set()


def schedule_extract(user_id, conversation_id, question: str, answer: str) -> None:
    """由主流程调用：不 await，立即返回。"""
    if not user_id or not answer:
        return
    # 记忆总开关 / 提取开关都在 config 里，关掉后完全不产生后台调用
    if not settings.memory_enabled or not settings.memory_extract_enabled:
        return
    try:
        task = asyncio.create_task(
            extract_and_save(user_id, conversation_id, question, answer)
        )
        _BG_TASKS.add(task)
        task.add_done_callback(_BG_TASKS.discard)
    except RuntimeError:
        # 没有事件循环时（同步测试）静默跳过
        pass
