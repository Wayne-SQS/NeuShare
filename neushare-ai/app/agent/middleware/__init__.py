"""智能体中间件（见 docs/10-智能体中间件设计.md）。

每个模块只负责一件事，组合顺序由 ``stack.build_middleware`` 统一决定：

    guard        before_agent      输入合法性
    privacy      before_model      敏感信息拦截 / PII 脱敏
    ask_user     after_model       interrupt 询问用户
    resilience   wrap_model_call   断网重试 + after_agent 兜底

官方中间件（HITL / PII 检测 / 重试 / 限流 / 上下文清理）在 stack 里按顺序拼装。
"""

from app.agent.middleware.guard import InputGuardMiddleware, classify_input
from app.agent.middleware.privacy import (
    SensitiveInfoMiddleware,
    find_pii,
    find_secret,
    redact_text,
    restore_text,
)
from app.agent.middleware.ask_user import AskUserMiddleware, ask_user as ask_user_tool
from app.agent.middleware.router import RouterMiddleware
from app.agent.middleware.resilience import (
    AnswerFallbackMiddleware,
    SafeModelRetryMiddleware,
    mark_tokens_emitted,
    reset_tokens_emitted,
)
from app.agent.middleware.stack import build_middleware

__all__ = [
    "InputGuardMiddleware",
    "classify_input",
    "SensitiveInfoMiddleware",
    "find_pii",
    "find_secret",
    "redact_text",
    "restore_text",
    "AskUserMiddleware",
    "ask_user_tool",
    "RouterMiddleware",
    "AnswerFallbackMiddleware",
    "SafeModelRetryMiddleware",
    "mark_tokens_emitted",
    "reset_tokens_emitted",
    "build_middleware",
]
