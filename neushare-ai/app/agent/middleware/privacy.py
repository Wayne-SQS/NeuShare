"""before_model：敏感信息拦截 + PII 脱敏。

两级处理（docs/10 §3.2）：
- **SECRET**（``sk-`` / ``tvly-`` / 密码 / 连接串）→ 整轮拦截，永不还原；
- **PII**（身份证 / 手机号 / 银行卡 / 邮箱）→ 替换为 ``<PHONE_1>`` 之类占位符，
  模型侧看不到明文；``after_model`` 把助手回复里的占位符还原成原文，用户自己能看到。

占位符按「同值同编号」复用，且映射存 ``state["pii_map"]``：
不写库、不进日志、不进 SSE 的 stats 字段。
"""
from __future__ import annotations

import re

from langchain.agents.middleware import AgentMiddleware, hook_config
from langchain_core.messages import AIMessage

from app.config import settings

# ---- 检测规则 ----

_SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9]{16,}"),
    re.compile(r"tvly-[A-Za-z0-9]{16,}"),
    re.compile(r"(?i)(password|passwd|密码)\s*[:=]\s*\S{6,}"),
    re.compile(r"(?i)(mysql|postgres(?:ql)?|redis)://[^\s:]+:[^\s@]+@"),
]

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_ID_CARD = re.compile(
    r"(?<!\d)[1-9]\d{5}(?:18|19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"
)
_BANK_CARD = re.compile(r"(?<!\d)\d{16,19}(?!\d)")

KIND_LABELS = {
    "phone": "PHONE",
    "id_card": "ID_CARD",
    "bank_card": "BANK_CARD",
    "email": "EMAIL",
}

_PLACEHOLDER_RE = re.compile(r"<(PHONE|ID_CARD|BANK_CARD|EMAIL)_(\d+)>")

SECRET_REPLY = (
    "消息里检测到疑似密钥/密码，本轮已拦截（不会发给模型）。"
    "请勿在对话中粘贴 Key——去「个人设置 → AI 设置」填写，那里是加密存储的。"
)


def _luhn_ok(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        n = ord(ch) - 48
        if alt:
            n *= 2
            if n > 9:
                n -= 9
        total += n
        alt = not alt
    return total % 10 == 0


def find_secret(text: str) -> list[str]:
    """命中的疑似密钥片段（只用于「有没有」，不返回给前端）。"""
    out = []
    for pattern in _SECRET_PATTERNS:
        out.extend(m.group(0) for m in pattern.finditer(text or ""))
    return out


def find_pii(text: str) -> list[tuple[str, str, int, int]]:
    """返回 [(kind, value, start, end)]，按位置排序且去掉重叠。

    重叠策略：先出现者优先；同起点取更长的那条（例如 19 位卡号里嵌着手机号时，
    按位置会被手机号先切走——银行卡必须在手机号之前匹配，否则 13 位开头会被误判）。
    """
    content = text or ""
    if not content:
        return []
    raw: list[tuple[int, int, str]] = []
    for m in _BANK_CARD.finditer(content):
        if _luhn_ok(m.group(0)):
            raw.append((m.start(), m.end(), "bank_card"))
    for m in _ID_CARD.finditer(content):
        raw.append((m.start(), m.end(), "id_card"))
    for m in _PHONE.finditer(content):
        raw.append((m.start(), m.end(), "phone"))
    for m in _EMAIL.finditer(content):
        raw.append((m.start(), m.end(), "email"))

    raw.sort(key=lambda x: (x[0], -(x[1] - x[0])))
    picked: list[tuple[str, str, int, int]] = []
    cursor = -1
    for start, end, kind in raw:
        if start < cursor:
            continue
        picked.append((kind, content[start:end], start, end))
        cursor = end
    return picked


def _next_placeholder(kind: str, mapping: dict[str, str]) -> str:
    label = KIND_LABELS[kind]
    used = sum(1 for key in mapping if key.startswith(f"<{label}_"))
    return f"<{label}_{used + 1}>"


def redact_text(text: str, mapping: dict[str, str]) -> tuple[str, bool]:
    """把 PII 换成占位符；mapping 会被就地更新（占位符 -> 原文）。"""
    hits = find_pii(text)
    if not hits:
        return text, False
    reverse = {value: key for key, value in mapping.items()}
    pieces: list[str] = []
    cursor = 0
    for kind, value, start, end in hits:
        placeholder = reverse.get(value)
        if placeholder is None:
            placeholder = _next_placeholder(kind, mapping)
            mapping[placeholder] = value
            reverse[value] = placeholder
        pieces.append(text[cursor:start])
        pieces.append(placeholder)
        cursor = end
    pieces.append(text[cursor:])
    return "".join(pieces), True


def restore_text(text: str, mapping: dict[str, str]) -> str:
    """把助手回复里的占位符还原成原文；没有映射时原样返回。"""
    if not text or not mapping:
        return text

    def _sub(match: re.Match) -> str:
        return mapping.get(match.group(0), match.group(0))

    return _PLACEHOLDER_RE.sub(_sub, text)


def _text(msg) -> str:
    content = getattr(msg, "content", "")
    if isinstance(content, list):
        return "".join(p.get("text", "") for p in content if isinstance(p, dict))
    return content or ""


def _last_ai(state):
    for msg in reversed(state.get("messages") or []):
        if isinstance(msg, AIMessage):
            return msg
    return None


class SensitiveInfoMiddleware(AgentMiddleware):
    """模型侧只看到占位符；用户自己能拿回原文。"""

    name = "neushare_privacy"

    @hook_config(can_jump_to=["end"])
    def before_model(self, state, runtime):  # noqa: ARG002 - 签名由框架固定
        messages = state.get("messages") or []

        if settings.secret_block_enabled:
            # 只看最近几条：历史里已经存在的内容不必每轮重复拦截，
            # 否则用户一轮失手贴了 Key，整个会话就再也说不了话。
            for msg in messages[-3:]:
                if find_secret(_text(msg)):
                    return {
                        "jump_to": "end",
                        "messages": [AIMessage(content=SECRET_REPLY)],
                    }

        if not settings.pii_redact_enabled:
            return None

        mapping: dict[str, str] = dict(state.get("pii_map") or {})
        changed = False
        out = []
        for msg in messages:
            text = _text(msg)
            if not text:
                out.append(msg)
                continue
            new_text, hit = redact_text(text, mapping)
            if hit:
                changed = True
                out.append(msg.model_copy(update={"content": new_text}))
            else:
                out.append(msg)
        if not changed:
            return None
        return {"messages": out, "pii_map": mapping}

    def after_model(self, state, runtime):  # noqa: ARG002 - 签名由框架固定
        if not settings.pii_restore_enabled:
            return None
        mapping = state.get("pii_map") or {}
        if not mapping:
            return None
        last = _last_ai(state)
        if last is None:
            return None
        text = _text(last)
        restored = restore_text(text, mapping)
        if restored == text:
            return None
        return {"messages": [last.model_copy(update={"content": restored})]}
