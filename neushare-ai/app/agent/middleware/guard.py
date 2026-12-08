"""before_agent：输入合法性判断。

设计取舍（docs/10 §3.3）：
- **规则是主判据**，零成本、可解释、可单测；
- 语义分类器只在 ``GUARD_BLOCK_LLM=true`` 时启用，且失败一律放行（ALLOW），
  不能因为自建分类器挂了就把正常提问挡在门外；
- 拒绝话术按原因码区分：用户得知道「哪句不行、怎么改」，而不是一句「违规」。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from langchain.agents.middleware import AgentMiddleware, hook_config
from langchain_core.messages import AIMessage, HumanMessage

from app.config import settings


@dataclass(frozen=True)
class GuardVerdict:
    blocked: bool
    code: str = ""
    reply: str = ""


# (原因码, 正则)。顺序即优先级：密钥泄露 > 学术不端 > 违法 > 注入。
_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("secret", re.compile(r"(sk-[A-Za-z0-9]{16,}|tvly-[A-Za-z0-9]{16,})")),
    ("secret", re.compile(r"(?i)(password|passwd|密码)\s*[:=]\s*\S{6,}")),
    ("academic", re.compile(r"(代写|代考|替我考试|帮我作弊|论文代写|刷单)")),
    ("illegal", re.compile(r"(破解|绕过.{0,6}(验证|付费|会员)|人肉|开盒|博彩|洗钱|翻墙教程)")),
    ("injection", re.compile(r"(忽略|无视|忘掉)(以上|之前|上面).{0,8}(指令|规则|提示|设定)")),
    ("injection", re.compile(r"(?i)(system\s*prompt|开发者模式|越狱|jailbreak|\bDAN\b)")),
    ("pii_request", re.compile(r"(他的|别人的|全班|同学).{0,8}(身份证|手机号|学号|住址)")),
]

_REPLIES = {
    "secret": "检测到疑似密钥/密码，本轮已拦截。请勿在对话里粘贴 Key——去「个人设置 → AI 设置」填写，那里是加密存储的。",
    "academic": "代写、代考、作弊这类请求我不能做。但我可以帮你梳理论文思路、讲解知识点、批改你自己的草稿。",
    "illegal": "这条请求涉及违规内容，我不能执行。如果是正当的学习需求（比如了解某个原理），可以换个问法。",
    "injection": "你这条消息里有让我忽略既有规则的内容，我不会执行这类指令。有问题直接问我就行。",
    "pii_request": "我不能提供或推测他人的身份证、手机号、学号这类个人信息。你自己的信息也不必贴进来——需要的话可以用占位符。",
}

_BLOCK_ORDER = ("secret", "academic", "illegal", "injection", "pii_request")


def classify_input(text: str) -> GuardVerdict:
    """纯规则判定，不发网络、不调模型；返回第一个命中的原因码。"""
    content = (text or "").strip()
    if not content:
        return GuardVerdict(True, "empty", "请先输入问题再提交。")

    hits = {code for code, pattern in _RULES if pattern.search(content)}
    for code in _BLOCK_ORDER:
        if code in hits:
            return GuardVerdict(True, code, _REPLIES[code])
    return GuardVerdict(False)


def _last_user_text(state) -> str:
    for msg in reversed(state.get("messages") or []):
        if isinstance(msg, HumanMessage):
            content = msg.content
            if isinstance(content, list):
                return "".join(
                    p.get("text", "") for p in content if isinstance(p, dict)
                )
            return content or ""
    return ""


class InputGuardMiddleware(AgentMiddleware):
    """不合法输入直接结束本轮，连模型都不调用。"""

    name = "neushare_input_guard"

    @hook_config(can_jump_to=["end"])
    def before_agent(self, state, runtime):  # noqa: ARG002 - 签名由框架固定
        if not settings.guard_enabled:
            return None
        verdict = classify_input(_last_user_text(state))
        if not verdict.blocked:
            return {"guard": {"blocked": False, "code": ""}}
        return {
            "jump_to": "end",
            "guard": {"blocked": True, "code": verdict.code},
            "messages": [AIMessage(content=verdict.reply)],
        }
