"""Checkpointer 后端选择：memory（开发/测试）或 sqlite（部署，跨重启保留）。

为什么需要这个模块
------------------
``InMemorySaver`` 只在进程内：服务一重启，未决的 interrupt 就没了，``/ai/chat/resume``
只能返回 409。换成 sqlite 后，线程（含挂起的中断）落到磁盘，重启后仍可恢复。

为什么用 AsyncSqliteSaver 而不是 SqliteSaver
--------------------------------------------
实测（LangGraph 1.2）：同步 ``SqliteSaver`` 的 async 方法会直接抛
「The SqliteSaver does not support async methods」。本服务的图全程走 ``astream``，
所以在 FastAPI lifespan 里用 ``AsyncSqliteSaver`` 初始化（aiosqlite 连接必须建在事件循环内），
再交给 ``get_agent`` 同步取用。

降级：sqlite 不可用（目录只读 / 依赖缺失）时退回 InMemorySaver —— 宁可丢持久化，
也不能让服务起不来。

线程键兼容
----------
换 saver 后旧键的序列化不兼容，``graph.thread_id_for`` 升 ``v2:`` 前缀；旧会话的文本历史
由 ``history.seed_thread`` 从 MySQL 回填，因此升级不会让用户「换个话题就失忆」。
"""
from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from typing import Any

from app.config import settings

log = logging.getLogger("checkpointer")

_SAVER: Any = None
_CONN: Any = None


def backend() -> str:
    return (settings.checkpoint_backend or "memory").strip().lower()


def get_checkpointer():
    """同步取当前 saver；还没初始化（测试/单次脚本）时给内存版兜底。"""
    global _SAVER
    if _SAVER is None:
        from langgraph.checkpoint.memory import InMemorySaver

        _SAVER = InMemorySaver()
    return _SAVER


async def init_checkpointer(path: str | None = None):
    """在事件循环内初始化 saver（FastAPI lifespan 第一件事）。"""
    global _SAVER, _CONN

    if backend() != "sqlite":
        from langgraph.checkpoint.memory import InMemorySaver

        _SAVER = InMemorySaver()
        log.info("checkpointer backend=memory（重启后未决中断会丢）")
        return _SAVER

    db_path = Path(path or settings.checkpoint_sqlite_path)
    try:
        import aiosqlite
        from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

        db_path.parent.mkdir(parents=True, exist_ok=True)
        _CONN = await aiosqlite.connect(str(db_path))
        _SAVER = AsyncSqliteSaver(_CONN)
        log.info("checkpointer backend=sqlite path=%s", db_path)
    except Exception as e:  # noqa: BLE001 - 持久化失败不能阻断服务
        log.warning("sqlite checkpointer unavailable (%s), falling back to memory", e)
        from langgraph.checkpoint.memory import InMemorySaver

        _SAVER = InMemorySaver()
    return _SAVER


async def close_checkpointer() -> None:
    """关闭 aiosqlite 连接（lifespan 退出时）。"""
    global _CONN
    if _CONN is not None:
        try:
            await _CONN.close()
        except Exception:  # noqa: BLE001
            pass
        _CONN = None


def reset_for_tests() -> None:
    """测试用：清掉单例，让下一次 get_checkpointer / init 重新构造。"""
    global _SAVER, _CONN
    _SAVER = None
    _CONN = None


def sqlite_sync_probe(path: str) -> bool:
    """诊断用：确认 sqlite 文件可创建（不用于运行）。"""
    try:
        db = Path(path)
        db.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db))
        conn.close()
        return True
    except Exception:  # noqa: BLE001
        return False
