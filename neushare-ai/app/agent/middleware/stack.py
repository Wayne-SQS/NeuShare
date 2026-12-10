"""中间件栈的组装顺序（唯一出口，改顺序只改这里）。

洋葱模型：列表越靠前越早看到输入、越晚看到输出。顺序理由见 docs/10 §2。
"""
from __future__ import annotations

from langchain.agents.middleware import (
    ClearToolUsesEdit,
    ContextEditingMiddleware,
    HumanInTheLoopMiddleware,
    ModelCallLimitMiddleware,
    ModelFallbackMiddleware,
    ToolCallLimitMiddleware,
    ToolRetryMiddleware,
)

from app.agent.middleware.ask_user import AskUserMiddleware
from app.agent.middleware.guard import InputGuardMiddleware
from app.agent.middleware.privacy import SensitiveInfoMiddleware
from app.agent.middleware.resilience import AnswerFallbackMiddleware, SafeModelRetryMiddleware
from app.agent.middleware.router import RouterMiddleware
from app.agent.llm import get_llm

# 需要人工确认的工具（当前没有写类工具，预留给未来的删除/管理员操作）
HITL_TOOLS: dict[str, bool] = {}


def build_middleware(thinking: bool, reasoning_effort: str | None, api_key: str, prompt_middleware):
    """按 docs/10 的顺序拼装；prompt_middleware 由 graph 传入，避免循环导入。"""
    from app.config import settings

    middleware: list = [
        # ① 不合法输入连模型都不碰
        InputGuardMiddleware(),
        # ② 模型侧只看得到占位符
        SensitiveInfoMiddleware(),
        # ③ 本轮路由：寒暄直接结束（jump_to=end），并按分支裁剪工具（动态修改）
        RouterMiddleware(),
        # ④ 审批 / 提问：都是 interrupt 点
        HumanInTheLoopMiddleware(interrupt_on=HITL_TOOLS, description_prefix="该操作需要用户确认"),
        AskUserMiddleware(),
    ]

    if settings.model_fallback_model:
        # ④ 先重试同一模型，仍失败再换备用模型
        middleware.append(
            ModelFallbackMiddleware(
                get_llm(thinking, reasoning_effort, api_key or None),
                get_llm(
                    thinking,
                    reasoning_effort,
                    api_key or None,
                    model=settings.model_fallback_model,
                ),
            )
        )
    middleware += [
        SafeModelRetryMiddleware(max_retries=settings.model_max_retries),
        # ⑤ 预算与上下文
        ModelCallLimitMiddleware(run_limit=settings.model_run_limit, thread_limit=40, exit_behavior="end"),
        ToolCallLimitMiddleware(tool_name="web_search", run_limit=3),
        ToolCallLimitMiddleware(
            tool_name="ask_user", run_limit=max(1, settings.interrupt_max_per_thread)
        ),
        ToolRetryMiddleware(max_retries=settings.tool_max_retries, tools=["web_search"]),
        ContextEditingMiddleware(
            edits=[
                ClearToolUsesEdit(
                    trigger=settings.ctx_edit_trigger_tokens,
                    keep=settings.ctx_edit_keep_tool_uses,
                )
            ]
        ),
        # ⑥ 原有动态提示词（摘要 / 长期记忆注入）
        prompt_middleware,
        # ⑦ 最内层兜底
        AnswerFallbackMiddleware(),
    ]
    return middleware
