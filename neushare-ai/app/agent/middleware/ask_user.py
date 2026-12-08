"""after_model：模型主动询问用户（interrupt → resume）。

为什么用工具触发而不是文本标记：
- 工具调用自带结构化参数（问题 + 选项），前端能直接渲染成按钮；
- 模型输出 ``<ASK_USER>`` 之类的标记容易误触发、也难校验。

恢复协议：``{answer: "用户输入"}``（docs/10 §3.1）。
"""
from __future__ import annotations

import json

from langchain.agents.middleware import AgentMiddleware, hook_config
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.types import interrupt

from app.config import settings


@tool("ask_user")
def ask_user(question: str, options: list[str] | None = None) -> str:
    """信息不足、需要用户拍板时调用：向用户提问并暂停本轮。
    question 用一句话说清要问什么；options 给 2-4 个可选项（可为空，表示自由输入）。
    不要用它确认已明确的信息，也不要连续追问。"""
    return json.dumps({"status": "asking"}, ensure_ascii=False)


def _last_ai(state):
    for msg in reversed(state.get("messages") or []):
        if isinstance(msg, AIMessage):
            return msg
    return None


def _normalize_resume(value) -> str:
    """兼容 {answer: ...} / "..." / None 三种恢复值，统一成字符串。"""
    if isinstance(value, dict):
        answer = value.get("answer", "")
    else:
        answer = value or ""
    return str(answer).strip()


def _drop_tool_call(message: AIMessage, call_id: str) -> AIMessage:
    """摘掉被中断的那次调用（保留给其它场景用；ask_user 必须保留配对，见下）。"""
    remaining = [c for c in (message.tool_calls or []) if c.get("id") != call_id]
    return message.model_copy(update={"tool_calls": remaining})


class AskUserMiddleware(AgentMiddleware):
    """把 ask_user 调用变成一次中断；resume 后带着答案继续让模型回答。

    关键约束（实测踩过）：OpenAI 兼容接口要求「带 tool_calls 的 AIMessage 后面
    必须紧跟对应的 ToolMessage」。所以这里**不能**把 tool_call 摘掉再补工具消息——
    那样会得到 400 Bad Request（孤立的 tool 消息）。正确做法是保留调用、补上配对的
    ToolMessage，然后直接 ``jump_to="model"`` 跳过工具节点（ask_user 没有真实实现，
    也不需要真的执行）。
    """

    name = "neushare_ask_user"

    @hook_config(can_jump_to=["model"])
    def after_model(self, state, runtime):  # noqa: ARG002 - 签名由框架固定
        if not settings.ask_user_enabled:
            return None
        last = _last_ai(state)
        if last is None or not last.tool_calls:
            return None

        call = next((c for c in last.tool_calls if c.get("name") == "ask_user"), None)
        if call is None:
            return None
        # 只处理「单独一次 ask_user 调用」：混着其它工具调用时直接放行，
        # 否则会留下未被响应的 tool_call（同样是 400）。
        if len(last.tool_calls) != 1:
            return None

        args = call.get("args") or {}
        answer = _normalize_resume(
            interrupt(
                {
                    "kind": "ask_user",
                    "question": str(args.get("question") or "").strip(),
                    "options": [str(o) for o in (args.get("options") or [])][:4],
                    "allow_free_text": not bool(args.get("options")),
                }
            )
        )
        if not answer:
            answer = "（用户没有回答）"

        return {
            "jump_to": "model",
            "interrupt": None,
            "messages": [
                ToolMessage(content=answer, tool_call_id=str(call.get("id") or ""))
            ],
        }
