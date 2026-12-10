"""条件跳转 + 动态修改（docs/10 §8）。

职责拆成两块，互不耦合：

1. **条件跳转**（``before_agent``）
   每轮入口先算一次路由，写进图状态 ``route``：
   - ``chat``（寒暄/致谢/问身份）直接 ``jump_to="end"``，连模型都不调用；
   - ``clarify``（「这个」「然后呢」）由 system prompt 约束先走 ``ask_user`` 中断；
   - 其余分支继续原 ReAct 循环。

2. **动态修改**（``wrap_model_call`` / ``build_prompt``）
   同一次运行内按分支改写模型请求：工具集裁剪成该分支的白名单、系统提示追加
   分支约束。agent 实例复用（``graph._agents`` 缓存），不需要重建图。

实现要点：
- 异步路径只认 ``awrap_model_call``（1.4 实测：只写 sync 版在 ``astream`` 下
  会被跳过，基类直接抛 NotImplementedError），所以两个版本都实现。
- ``before_agent`` 只写 sync 版：框架用 ``RunnableCallable`` 包一层，异步下会
  自动丢线程池执行（InputGuardMiddleware 同款，线上已验证）。
"""
from __future__ import annotations

from langchain.agents.middleware import AgentMiddleware, hook_config
from langchain_core.messages import AIMessage, HumanMessage

from app.agent.routing import BUILTIN_TOOL_NAMES, ROUTE_TOOLS, classify_route
from app.agent.routing import clean_question  # noqa: F401 - 供测试/调用方复用
from app.config import settings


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


def _tool_name(tool) -> str:
    """工具名兼容 BaseTool 与 OpenAI dict 两种形态。"""
    name = getattr(tool, "name", None)
    if name:
        return str(name)
    if isinstance(tool, dict):
        fn = tool.get("function")
        if isinstance(fn, dict) and fn.get("name"):
            return str(fn["name"])
        return str(tool.get("name") or "")
    return ""


class RouterMiddleware(AgentMiddleware):
    """本轮路由：决定跳不跳、以及模型能看到哪些工具。"""

    name = "neushare_router"

    @hook_config(can_jump_to=["end"])
    def before_agent(self, state, runtime):  # noqa: ARG002 - 签名由框架固定
        if not settings.routing_enabled:
            return None

        prev = ""
        route_state = state.get("route")
        if isinstance(route_state, dict):
            prev = str(route_state.get("route") or "")

        decision = classify_route(
            _last_user_text(state),
            command=state.get("command") or None,
            previous=prev,
            resource_id=state.get("resource_id"),
        )
        update: dict = {"route": decision.as_dict()}

        # 寒暄类：不花 token，直接结束本轮（真正的条件跳转，跳过 model 节点）
        if decision.route == "chat" and decision.reply:
            update["jump_to"] = "end"
            update["messages"] = [AIMessage(content=decision.reply)]
        return update

    async def abefore_agent(self, state, runtime):
        return self.before_agent(state, runtime)

    # ---- 动态修改：按分支裁剪模型可见的工具 ----

    def _narrow(self, request):
        route_state = (request.state or {}).get("route")
        route = str(route_state.get("route") or "") if isinstance(route_state, dict) else ""
        allowed = ROUTE_TOOLS.get(route)
        if not allowed:
            return request
        # 只裁剪站内自带工具；外部 MCP 工具（fetch / 论文检索…）保持可见，
        # 否则装了 MCP 也永远轮不到它。
        kept = [
            t for t in request.tools
            if _tool_name(t) in allowed or _tool_name(t) not in BUILTIN_TOOL_NAMES
        ]
        # 一个都没留下时不做替换：宁可多给工具，也不能把模型的手脚全砍掉
        if not kept or len(kept) == len(request.tools):
            return request
        return request.override(tools=kept)

    def wrap_model_call(self, request, handler):
        return handler(self._narrow(request))

    async def awrap_model_call(self, request, handler):
        return await handler(self._narrow(request))
