"""运行时路由（条件跳转 / 动态修改）的回归测试。

全部纯逻辑：不连模型、不发外网、不碰 MySQL。
跑法（neushare-ai/ 目录下）：pytest -q tests/test_routing.py
"""
from __future__ import annotations

import asyncio
import os

os.environ.setdefault("JWT_SECRET", "test-only-secret-not-a-real-key-32bytes")
os.environ.setdefault("MOCK_MODE", "false")

from langchain_core.messages import AIMessage, HumanMessage  # noqa: E402

from app.agent.routing import (  # noqa: E402
    ROUTE_LABELS,
    ROUTE_TOOLS,
    classify_route,
    clean_question,
    route_hint,
)


# ---------------- 规则分类 ----------------

def test_smalltalk_routes_to_chat_with_reply():
    for text, kind in [
        ("你好", "greeting"),
        ("hello~", "greeting"),
        ("在吗？", "greeting"),
        ("谢谢！", "thanks"),
        ("你是谁", "identity"),
        ("你能做什么？", "capability"),
    ]:
        d = classify_route(text)
        assert d.route == "chat", text
        assert d.reason == f"smalltalk:{kind}", (text, d.reason)
        assert d.reply, "闲聊分支必须有预置回复，否则 jump_to=end 后前端是空白"


def test_greeting_prefix_with_task_is_not_smalltalk():
    d = classify_route("你好，帮我出题")
    assert d.route == "study", d.route


def test_command_has_highest_priority():
    cases = {
        "web": "web",
        "platform": "platform",
        "quiz": "study",
        "plan": "study",
        "outline": "study",
        "explain": "study",
    }
    for command, route in cases.items():
        d = classify_route("随便问问", command=command)
        assert d.route == route, command
        assert d.reason == f"command:{command}"


def test_command_overrides_smalltalk():
    assert classify_route("你好", command="quiz").route == "study"


def test_keyword_routes():
    assert classify_route("帮我出几道题").route == "study"
    assert classify_route("梳理一下知识框架").route == "study"
    assert classify_route("2027 考研招生简章什么时候出").route == "web"
    assert classify_route("这个专业今年分数线多少").route == "web"
    assert classify_route("操作系统课件在哪").route == "platform"
    assert classify_route("找一份 408 真题").route == "platform"


def test_clarify_for_pronoun_and_short_input():
    for text in ["这个", "那个？", "然后呢", "怎么办", "?", "？？", "继续"]:
        d = classify_route(text)
        assert d.route == "clarify", text
        assert d.reason == "short_or_pronoun"


def test_default_when_nothing_matches():
    assert classify_route("进程调度和线程调度的区别").route == "default"
    assert classify_route("").route == "default"


def test_resource_context_falls_back_to_platform():
    d = classify_route("讲讲第三章", resource_id=42)
    assert d.route == "platform"
    assert d.reason == "resource_context"


def test_continue_message_inherits_previous_route():
    d = classify_route("再来一道", previous="study")
    assert d.route == "study"
    assert d.reason == "continue:study"

    # 上一轮不是可继承分支时不能乱继承
    assert classify_route("继续", previous="default").reason == "short_or_pronoun"
    # 没有上一轮时无从继承，落回常规问答
    assert classify_route("再来一道").route == "default"


def test_system_markers_are_stripped_before_classification():
    marked = "什么是死锁\n\n[资料上下文] 用户当前正在查看资源 ID=133（操作系统）"
    assert clean_question(marked) == "什么是死锁"
    assert classify_route(marked).route == "default"

    marked_cmd = "进程调度\n\n[本轮指令] 必须调用 web_search 联网检索后再回答"
    assert clean_question(marked_cmd) == "进程调度"


def test_every_route_has_label_and_tool_policy():
    for route in ("chat", "study", "web", "clarify", "platform", "default"):
        assert route in ROUTE_LABELS, route
        assert route in ROUTE_TOOLS, route
    # 站内分支绝不能看到联网工具
    assert "web_search" not in (ROUTE_TOOLS["platform"] or ())
    # 学习分支要能看到三张卡片工具
    for name in ("generate_quiz", "make_study_plan", "build_outline"):
        assert name in (ROUTE_TOOLS["study"] or ()), name


def test_route_hint_only_for_known_routes():
    assert "禁止调用 web_search" in route_hint({"route": "platform"})
    assert "ask_user" in route_hint({"route": "clarify"})
    assert route_hint({"route": "default"}) == ""
    assert route_hint(None) == ""
    assert route_hint("platform") == ""


# ---------------- 中间件：条件跳转 ----------------

def _state(text: str, **extra):
    return {"messages": [HumanMessage(content=text)], **extra}


def test_router_jumps_to_end_for_smalltalk():
    from app.agent.middleware.router import RouterMiddleware

    mw = RouterMiddleware()
    update = mw.before_agent(_state("你好"), None)

    assert update["route"]["route"] == "chat"
    assert update["jump_to"] == "end"
    assert isinstance(update["messages"][0], AIMessage)
    assert update["messages"][0].content


def test_router_does_not_jump_for_normal_question():
    from app.agent.middleware.router import RouterMiddleware

    update = RouterMiddleware().before_agent(_state("进程调度和线程调度的区别"), None)
    assert update == {
        "route": {"route": "default", "label": "常规问答", "reason": "fallback"}
    }


def test_router_uses_command_and_previous_route_from_state():
    from app.agent.middleware.router import RouterMiddleware

    mw = RouterMiddleware()
    d = mw.before_agent(
        _state("再来一道", route={"route": "study", "label": "学习辅助", "reason": "x"}),
        None,
    )
    assert d["route"]["route"] == "study"
    assert d["route"]["reason"] == "continue:study"

    d2 = mw.before_agent(_state("随便问问", command="web"), None)
    assert d2["route"]["route"] == "web"


def test_router_can_be_disabled(monkeypatch):
    from app.agent.middleware import router as router_mod

    monkeypatch.setattr(router_mod.settings, "routing_enabled", False)
    assert router_mod.RouterMiddleware().before_agent(_state("你好"), None) is None


def test_router_before_agent_declares_jump_target():
    from app.agent.middleware.router import RouterMiddleware

    assert getattr(RouterMiddleware.before_agent, "__can_jump_to__", None) == ["end"]


def test_router_async_before_agent_matches_sync():
    from app.agent.middleware.router import RouterMiddleware

    mw = RouterMiddleware()
    got = asyncio.run(mw.abefore_agent(_state("你好"), None))
    assert got["jump_to"] == "end"
    assert got["route"]["route"] == "chat"


# ---------------- 中间件：动态修改（工具裁剪） ----------------

class _FakeTool:
    def __init__(self, name: str):
        self.name = name


def _request(route: str, tools=("retrieve_notes", "search_resources", "web_search",
                                "generate_quiz", "ask_user")):
    from langchain.agents.middleware import ModelRequest

    return ModelRequest(
        model=None,
        messages=[],
        tools=[_FakeTool(n) for n in tools],
        state={"route": {"route": route}},
    )


def test_wrap_model_call_narrows_platform_tools():
    from app.agent.middleware.router import RouterMiddleware

    seen = {}

    def handler(req):
        seen["tools"] = [t.name for t in req.tools]
        return "ok"

    RouterMiddleware().wrap_model_call(_request("platform"), handler)
    assert seen["tools"] == ["retrieve_notes", "search_resources", "ask_user"]


def test_wrap_model_call_keeps_all_tools_for_default():
    from app.agent.middleware.router import RouterMiddleware

    seen = {}

    def handler(req):
        seen["tools"] = [t.name for t in req.tools]
        return "ok"

    RouterMiddleware().wrap_model_call(_request("default"), handler)
    assert "web_search" in seen["tools"]


def test_wrap_model_call_never_empties_tool_list():
    from app.agent.middleware.router import RouterMiddleware

    seen = {}

    def handler(req):
        seen["tools"] = [t.name for t in req.tools]
        return "ok"

    # 未知工具全被过滤时保持原样，不能把模型的手脚砍光
    RouterMiddleware().wrap_model_call(_request("platform", tools=("unknown_tool",)), handler)
    assert seen["tools"] == ["unknown_tool"]


def test_awrap_model_call_filters_tools_async():
    from app.agent.middleware.router import RouterMiddleware

    seen = {}

    async def handler(req):
        seen["tools"] = [t.name for t in req.tools]
        return "ok"

    asyncio.run(RouterMiddleware().awrap_model_call(_request("study"), handler))
    assert "web_search" not in seen["tools"]
    assert "generate_quiz" in seen["tools"]


def test_tool_name_supports_openai_dict_form():
    from app.agent.middleware.router import _tool_name

    assert _tool_name({"type": "function", "function": {"name": "web_search"}}) == "web_search"
    assert _tool_name(_FakeTool("retrieve_notes")) == "retrieve_notes"


# ---------------- 接线 ----------------

def test_stack_order_puts_router_after_guard():
    from app.agent.graph import neushare_prompt
    from app.agent.middleware import build_middleware

    stack = build_middleware(False, None, "sk-test-0000000000000000", neushare_prompt)
    names = [type(m).__name__ for m in stack]
    assert "RouterMiddleware" in names
    assert names.index("InputGuardMiddleware") < names.index("RouterMiddleware")
    assert names.index("RouterMiddleware") < names.index("HumanInTheLoopMiddleware")


def test_state_declares_route_fields():
    from app.agent.graph import NeushareAgentState

    ann = getattr(NeushareAgentState, "__annotations__", {})
    for key in ("route", "command", "resource_id"):
        assert key in ann, key


def test_build_prompt_injects_route_hint():
    from app.agent.graph import build_prompt

    text = build_prompt({"route": {"route": "platform", "reason": "keyword:platform"}})[0].content
    assert "[本轮分支约束]" in text
    assert "禁止调用 web_search" in text

    plain = build_prompt({})[0].content
    assert "[本轮分支约束]" not in plain
