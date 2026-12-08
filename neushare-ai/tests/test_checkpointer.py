"""Checkpointer 后端：memory / sqlite 选择，以及「换实例后状态还在」。

第二个测试是 P3 的核心保证：两次 ``init_checkpointer``（模拟服务重启）读同一个
sqlite 文件，线程里的消息必须还在 —— 这也是 ``/ai/chat/resume`` 重启后能恢复的前提。
"""
from __future__ import annotations

import asyncio
import os

os.environ.setdefault("JWT_SECRET", "test-only-secret-not-a-real-key-32bytes")

from langchain_core.messages import HumanMessage  # noqa: E402

from app.agent import checkpointer as ckpt  # noqa: E402


def test_memory_backend_is_default():
    ckpt.reset_for_tests()
    assert type(ckpt.get_checkpointer()).__name__ == "InMemorySaver"


def test_sqlite_saver_keeps_thread_across_instances(tmp_path):
    from langchain.agents import create_agent

    from app.agent.graph import NeushareAgentState
    from app.agent.llm import get_llm

    path = str(tmp_path / "restart.sqlite")
    config = {"configurable": {"thread_id": "v2:u1:c1"}}

    def make_agent():
        return create_agent(
            model=get_llm(api_key="sk-test-0000000000000000"),
            tools=[],
            middleware=[],
            state_schema=NeushareAgentState,
            checkpointer=ckpt.get_checkpointer(),
        )

    async def scenario():
        ckpt.reset_for_tests()
        await ckpt.init_checkpointer(path)
        assert type(ckpt.get_checkpointer()).__name__ == "AsyncSqliteSaver"

        first = make_agent()
        await first.aupdate_state(config, {"messages": [HumanMessage(content="重启前的上下文")]})

        # 关连接 + 重新初始化 = 模拟进程重启
        await ckpt.close_checkpointer()
        ckpt.reset_for_tests()
        await ckpt.init_checkpointer(path)

        second = make_agent()
        snapshot = await second.aget_state(config)
        return [m.content for m in snapshot.values["messages"]]

    try:
        assert asyncio.run(scenario()) == ["重启前的上下文"]
    finally:
        ckpt.reset_for_tests()
