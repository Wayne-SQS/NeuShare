"""外部 MCP 服务 → LangChain 工具（docs/10 §9.3）。

为什么单独一个模块：
- MCP 工具只能**异步**加载（``await client.get_tools()``），而 ``get_agent`` 是同步的；
  所以在 FastAPI lifespan 里预加载一次，``get_agent`` 只读缓存。
- 加载失败绝不能让服务起不来：任何异常都退化成「没有 MCP 工具」，
  主链路（站内检索 / 出题 / 计划）不受影响。
- 一个 MCP 服务可能暴露几十个工具（论文库有 59 个），全量绑给模型会显著抬高
  每次调用的 token 成本，也会让模型选错工具；用 ``allow`` 白名单只留需要的。

服务清单从环境变量 ``MCP_SERVERS`` 读（JSON），不写死在代码里：

    MCP_ENABLED=true
    MCP_SERVERS={"fetch":{"command":"D:\\\\...\\\\mcp-server-fetch.exe","args":[],
                          "transport":"stdio","allow":["fetch"]}}

字段：command=可执行文件；args=参数列表；transport=stdio|streamable_http；
      url=（http 传输时必填）；allow=工具白名单（缺省=全部）。
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from langchain_core.tools import BaseTool

from app.config import settings

log = logging.getLogger("mcp")

_TOOLS: list[BaseTool] = []
_FINGERPRINT = ""
_STATUS: dict[str, Any] = {"enabled": False, "servers": {}, "tools": []}


def servers_config() -> dict[str, dict]:
    """解析 ``MCP_SERVERS``；坏 JSON / 非法条目一律丢弃，不抛异常。

    单条非法只影响该条：宁可少一个服务，也不能因为一个手滑的逗号让整张表失效。
    """
    raw = (settings.mcp_servers or "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        log.warning("MCP_SERVERS 不是合法 JSON，已忽略")
        return {}
    if not isinstance(data, dict):
        return {}

    out: dict[str, dict] = {}
    for name, cfg in data.items():
        if not isinstance(cfg, dict):
            continue
        transport = str(cfg.get("transport") or "stdio").strip().lower()
        if transport not in ("stdio", "streamable_http", "sse"):
            log.warning("MCP 服务 %s 的 transport=%s 不支持，已跳过", name, transport)
            continue
        if transport == "stdio" and not cfg.get("command"):
            log.warning("MCP 服务 %s 缺少 command，已跳过", name)
            continue
        if transport in ("streamable_http", "sse") and not cfg.get("url"):
            log.warning("MCP 服务 %s 缺少 url，已跳过", name)
            continue
        allow = cfg.get("allow")
        out[str(name)] = {
            "transport": transport,
            "command": cfg.get("command"),
            "args": [str(a) for a in (cfg.get("args") or [])],
            "url": cfg.get("url"),
            "allow": {str(a) for a in allow} if isinstance(allow, list) else None,
        }
    return out


def _conn(cfg: dict) -> dict:
    """转成 MultiServerMCPClient 认的连接描述。"""
    if cfg["transport"] == "stdio":
        return {"command": cfg["command"], "args": cfg["args"], "transport": "stdio"}
    return {"url": cfg["url"], "transport": cfg["transport"]}


async def load(servers: dict[str, dict] | None = None, timeout: int | None = None) -> list[BaseTool]:
    """逐个服务加载工具；单个服务失败只记日志，不影响其它服务。

    名字冲突时加 ``<server>__`` 前缀：MCP 服务之间不共享命名空间，
    两个服务都叫 ``search`` 时直接合并会让模型看到重名工具。
    """
    from langchain_mcp_adapters.client import MultiServerMCPClient

    servers = servers if servers is not None else servers_config()
    timeout = timeout or settings.mcp_timeout_seconds
    tools: list[BaseTool] = []
    status = {"enabled": bool(settings.mcp_enabled), "servers": {}, "tools": []}
    seen: set[str] = set()

    for name, cfg in servers.items():
        client = MultiServerMCPClient({name: _conn(cfg)})
        try:
            loaded = await asyncio.wait_for(
                client.get_tools(server_name=name), timeout=timeout
            )
        except Exception as exc:  # noqa: BLE001 - 单个服务失败必须降级
            log.warning("MCP 服务 %s 加载失败：%s: %s", name, type(exc).__name__, exc)
            status["servers"][name] = {"ok": False, "error": type(exc).__name__}
            continue

        allow = cfg.get("allow")
        kept, names = [], []
        for tool in loaded:
            if allow is not None and tool.name not in allow:
                continue
            if tool.name in seen:
                tool = tool.model_copy(update={"name": f"{name}__{tool.name}"})
            seen.add(tool.name)
            kept.append(tool)
            names.append(tool.name)
        tools.extend(kept)
        status["servers"][name] = {"ok": True, "tools": names}

    status["tools"] = [t.name for t in tools]
    _STATUS.clear()
    _STATUS.update(status)
    return tools


async def init() -> list[BaseTool]:
    """lifespan 里调用：关掉就返回空表，打开但没配服务也返回空表。"""
    global _TOOLS, _FINGERPRINT
    if not settings.mcp_enabled:
        _TOOLS, _FINGERPRINT = [], ""
        _STATUS.update({"enabled": False, "servers": {}, "tools": []})
        return []
    servers = servers_config()
    if not servers:
        log.info("MCP_ENABLED=true 但 MCP_SERVERS 为空，跳过")
        _TOOLS, _FINGERPRINT = [], ""
        return []
    try:
        _TOOLS = await load(servers)
    except Exception as exc:  # noqa: BLE001 - 兜底，绝不让启动失败
        log.warning("MCP 初始化失败：%s: %s", type(exc).__name__, exc)
        _TOOLS = []
    _FINGERPRINT = ",".join(sorted(t.name for t in _TOOLS))
    return _TOOLS


def get_tools() -> list[BaseTool]:
    """当前已加载的 MCP 工具（未初始化时为空表，调用方无需判空）。"""
    return list(_TOOLS)


def fingerprint() -> str:
    """工具集指纹：agent 缓存键要带上，否则新加服务后还复用旧图。"""
    return _FINGERPRINT


def status() -> dict:
    """health 用：只报服务名/是否成功/工具名，不含 command / url / 密钥。"""
    return json.loads(json.dumps(_STATUS, ensure_ascii=False))


def reset_for_tests() -> None:
    global _TOOLS, _FINGERPRINT
    _TOOLS, _FINGERPRINT = [], ""
    _STATUS.clear()
    _STATUS.update({"enabled": False, "servers": {}, "tools": []})
