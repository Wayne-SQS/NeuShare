"""断网重连（wrap_model_call）与整轮兜底（after_agent）。

流式铁律（docs/10 §3.5）：**已经往客户端发过 token 就不能重试**，否则用户会看到
两遍开头。所以重试前先看 ``_TOKENS_EMITTED`` —— 由 stream 层在发第一个 token 时置位。

官方 ``ModelRetryMiddleware`` 没有这个判断，这里自研一层；``ModelFallbackMiddleware``
仍然用官方的（它在重试之外，失败后才换模型）。
"""
from __future__ import annotations

import asyncio
import time
from contextvars import ContextVar

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage

# 本轮是否已经发出过正文 token：ContextVar 在同一个请求任务内可见
_TOKENS_EMITTED: ContextVar[bool] = ContextVar("neushare_tokens_emitted", default=False)

FALLBACK_TEXT = (
    "刚才这次请求没有成功（网络或模型服务异常），我没有拿到有效回答，"
    "所以不能凭空给你一个。请稍后重试一次；如果反复失败，可能是我这边的额度或网络问题。"
)

# 按类名判断，避免硬绑定 openai 的异常层级（换 provider 也不会失配）
_RETRYABLE_NAMES = {
    "APIConnectionError",
    "APITimeoutError",
    "RateLimitError",
    "InternalServerError",
    "TimeoutException",
    "TimeoutError",
    "ConnectError",
    "ConnectTimeout",
    "ReadTimeout",
    "WriteTimeout",
    "RemoteProtocolError",
    "ServiceUnavailableError",
    "OverloadedError",
    "APIError",
}


def mark_tokens_emitted() -> None:
    _TOKENS_EMITTED.set(True)


def reset_tokens_emitted() -> None:
    _TOKENS_EMITTED.set(False)


def tokens_emitted() -> bool:
    return _TOKENS_EMITTED.get()


def retryable(exc: BaseException) -> bool:
    """只重试「网络抖动 / 超时 / 429 / 5xx」，不重试 400/401/403（重试也不会好）。"""
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return True
    if type(exc).__name__ in _RETRYABLE_NAMES:
        status = getattr(exc, "status_code", None)
        if isinstance(status, int):
            return status == 429 or status >= 500
        return True
    status = getattr(exc, "status_code", None)
    return isinstance(status, int) and (status == 429 or status >= 500)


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


class SafeModelRetryMiddleware(AgentMiddleware):
    """指数退避 + jitter；已开始吐字或不可重试的错误直接抛出。"""

    name = "neushare_model_retry"

    def __init__(
        self,
        max_retries: int = 2,
        initial_delay: float = 1.0,
        backoff_factor: float = 2.0,
        max_delay: float = 20.0,
    ) -> None:
        super().__init__()
        self.max_retries = max(0, int(max_retries))
        self.initial_delay = max(0.0, float(initial_delay))
        self.backoff_factor = max(1.0, float(backoff_factor))
        self.max_delay = max(0.0, float(max_delay))
        self.attempts = 0

    def _delay(self, attempt: int) -> float:
        return min(self.max_delay, self.initial_delay * (self.backoff_factor ** attempt))

    def _should_retry(self, exc: BaseException, attempt: int) -> bool:
        return (
            attempt < self.max_retries
            and not tokens_emitted()
            and retryable(exc)
        )

    def wrap_model_call(self, request, handler):
        for attempt in range(self.max_retries + 1):
            try:
                self.attempts += 1
                return handler(request)
            except Exception as exc:  # noqa: BLE001 - 分类后再决定抛不抛
                if not self._should_retry(exc, attempt):
                    raise
                time.sleep(self._delay(attempt))

    async def awrap_model_call(self, request, handler):
        for attempt in range(self.max_retries + 1):
            try:
                self.attempts += 1
                return await handler(request)
            except Exception as exc:  # noqa: BLE001
                if not self._should_retry(exc, attempt):
                    raise
                await asyncio.sleep(self._delay(attempt))


class AnswerFallbackMiddleware(AgentMiddleware):
    """整轮结束仍没有正文时补一条诚实兜底，绝不留空白或假装成功。"""

    name = "neushare_answer_fallback"

    def after_agent(self, state, runtime):  # noqa: ARG002 - 签名由框架固定
        last = _last_ai(state)
        if last is not None and _text(last).strip():
            return None
        return {"messages": [AIMessage(content=FALLBACK_TEXT)]}
