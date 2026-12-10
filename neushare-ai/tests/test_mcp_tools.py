"""外部 MCP 工具接入的纯逻辑测试（不真的起服务进程）。

跑法（neushare-ai/ 目录下）：pytest -q tests/test_mcp_tools.py
"""
from __future__ import annotations

import asyncio
import os

os.environ.setdefault("JWT_SECRET", "test-only-secret-not-a-real-key-32bytes")
os.environ.setdefault("MOCK_MODE", "false")

from langchain_core.tools import tool  # noqa: E402

from app.agent import mcp_tools  # noqa: E402


def _tool(name: str):
    @tool(name)
    def _f(x: str = "") -> str:
        """demo"""
        return x

    return _f


# ---------------- 配置解析 ----------------

def test_servers_config_parses_valid_json(monkeypatch):
    monkeypatch.setattr(
        mcp_tools.settings,
        "mcp_servers",
        '{"fetch":{"command":"a.exe","args":["--x"],"allow":["fetch"]}}',
    )
    cfg = mcp_tools.servers_config()
    assert cfg["fetch"]["transport"] == "stdio"
    assert cfg["fetch"]["command"] == "a.exe"
    assert cfg["fetch"]["args"] == ["--x"]
    assert cfg["fetch"]["allow"] == {"fetch"}


def test_servers_config_drops_invalid_entries(monkeypatch):
    monkeypatch.setattr(
        mcp_tools.settings,
        "mcp_servers",
        '{"ok":{"command":"a.exe"},'
        '"no_cmd":{"args":[]},'
        '"bad_transport":{"command":"a.exe","transport":"carrier-pigeon"},'
        '"http_no_url":{"transport":"streamable_http"},'
        '"not_dict":"x"}',
    )
    cfg = mcp_tools.servers_config()
    assert list(cfg) == ["ok"]


def test_servers_config_tolerates_bad_json(monkeypatch):
    for raw in ("{oops", "[]", "", None):
        monkeypatch.setattr(mcp_tools.settings, "mcp_servers", raw or "")
        assert mcp_tools.servers_config() == {}


# ---------------- 加载：白名单 / 去重 / 失败降级 ----------------

class _FakeClient:
    TOOLS: dict[str, list] = {}

    def __init__(self, servers):
        self.servers = servers

    async def get_tools(self, server_name=None):
        return list(self.TOOLS.get(server_name, []))


def test_load_filters_allow_list(monkeypatch):
    from langchain_mcp_adapters import client as adapter_client

    _FakeClient.TOOLS = {"papers": [_tool("search_arxiv"), _tool("download_arxiv")]}
    monkeypatch.setattr(adapter_client, "MultiServerMCPClient", _FakeClient)

    servers = {"papers": {"transport": "stdio", "command": "x", "args": [], "allow": {"search_arxiv"}}}
    tools = asyncio.run(mcp_tools.load(servers, timeout=5))
    assert [t.name for t in tools] == ["search_arxiv"]


def test_load_prefixes_duplicate_names(monkeypatch):
    from langchain_mcp_adapters import client as adapter_client

    _FakeClient.TOOLS = {"a": [_tool("search")], "b": [_tool("search")]}
    monkeypatch.setattr(adapter_client, "MultiServerMCPClient", _FakeClient)

    servers = {
        "a": {"transport": "stdio", "command": "x", "args": [], "allow": None},
        "b": {"transport": "stdio", "command": "x", "args": [], "allow": None},
    }
    tools = asyncio.run(mcp_tools.load(servers, timeout=5))
    assert [t.name for t in tools] == ["search", "b__search"]


def test_load_degrades_when_one_server_fails(monkeypatch):
    from langchain_mcp_adapters import client as adapter_client

    class FlakyClient(_FakeClient):
        async def get_tools(self, server_name=None):
            if server_name == "broken":
                raise RuntimeError("boom")
            return list(self.TOOLS.get(server_name, []))

    _FakeClient.TOOLS = {"ok": [_tool("fetch")]}
    monkeypatch.setattr(adapter_client, "MultiServerMCPClient", FlakyClient)

    servers = {
        "broken": {"transport": "stdio", "command": "x", "args": [], "allow": None},
        "ok": {"transport": "stdio", "command": "x", "args": [], "allow": None},
    }
    tools = asyncio.run(mcp_tools.load(servers, timeout=5))
    assert [t.name for t in tools] == ["fetch"]
    assert mcp_tools.status()["servers"]["broken"]["ok"] is False


def test_init_respects_switch(monkeypatch):
    monkeypatch.setattr(mcp_tools.settings, "mcp_enabled", False)
    mcp_tools.reset_for_tests()
    assert asyncio.run(mcp_tools.init()) == []
    assert mcp_tools.get_tools() == []
    assert mcp_tools.status()["enabled"] is False


def test_init_without_servers_is_empty(monkeypatch):
    monkeypatch.setattr(mcp_tools.settings, "mcp_enabled", True)
    monkeypatch.setattr(mcp_tools.settings, "mcp_servers", "")
    mcp_tools.reset_for_tests()
    assert asyncio.run(mcp_tools.init()) == []


# ---------------- 接线：agent 绑定 / 路由不裁剪 MCP 工具 ----------------

def test_agent_binds_mcp_tools(monkeypatch):
    from app.agent import graph

    captured = {}

    def fake_create_agent(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(graph, "create_agent", fake_create_agent)
    monkeypatch.setattr(graph, "get_llm", lambda *a, **kw: object())
    monkeypatch.setattr(graph, "build_middleware", lambda *a, **kw: [])
    monkeypatch.setattr(graph.mcp_tools, "get_tools", lambda: ["MCP_TOOL"])
    monkeypatch.setattr(graph.mcp_tools, "fingerprint", lambda: "fp")
    graph._agents.clear()

    graph.get_agent()
    assert "MCP_TOOL" in captured["tools"]


def test_router_keeps_external_tools_when_narrowing():
    from langchain.agents.middleware import ModelRequest

    from app.agent.middleware.router import RouterMiddleware

    class T:
        def __init__(self, name):
            self.name = name

    req = ModelRequest(
        model=None,
        messages=[],
        tools=[T("web_search"), T("retrieve_notes"), T("fetch")],
        state={"route": {"route": "platform"}},
    )
    seen = {}

    def handler(request):
        seen["tools"] = [t.name for t in request.tools]
        return "ok"

    RouterMiddleware().wrap_model_call(req, handler)
    assert "web_search" not in seen["tools"]
    assert "fetch" in seen["tools"], "外部 MCP 工具不该被分支裁剪掉"


def test_health_reports_mcp_without_secrets(monkeypatch):
    from app.agent.guardrails import health_payload

    monkeypatch.setattr(
        mcp_tools,
        "_STATUS",
        {"enabled": True, "servers": {"fetch": {"ok": True, "tools": ["fetch"]}}, "tools": ["fetch"]},
    )
    payload = health_payload(True)["mcp"]
    assert payload["servers"]["fetch"]["ok"] is True
    text = str(payload)
    assert "command" not in text and "http" not in text
