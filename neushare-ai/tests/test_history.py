"""会话历史回填（checkpoint 线程为空时从 DB 恢复）的单测。

不连 MySQL：直接给 ``to_messages`` / ``seed_thread`` 喂元组，
用假 agent 记录 update_state 的入参。
"""
from __future__ import annotations

import os

os.environ.setdefault("JWT_SECRET", "test-only-secret-not-a-real-key-32bytes")

from langchain_core.messages import AIMessage, HumanMessage  # noqa: E402

from app.agent import history  # noqa: E402


def test_to_messages_maps_roles_and_skips_garbage():
    rows = [
        ("user", "第一个问题"),
        ("assistant", "第一个回答"),
        ("system", "不该回填的系统消息"),
        ("user", "   "),
        ("tool", "工具消息不回填"),
        (None, "无角色"),
        "not-a-tuple",
        ("user", "第二个问题"),
    ]
    msgs = history.to_messages(rows)
    assert [type(m) for m in msgs] == [HumanMessage, AIMessage, HumanMessage]
    assert msgs[0].content == "第一个问题"
    assert msgs[-1].content == "第二个问题"


def test_to_messages_keeps_only_tail():
    rows = [("user", f"q{i}") for i in range(40)]
    msgs = history.to_messages(rows)
    assert len(msgs) == history.SEED_LIMIT
    assert msgs[0].content == "q24"  # 后 16 条里的第一条


def test_to_messages_truncates_long_content():
    rows = [("user", "长" * 10000)]
    msgs = history.to_messages(rows)
    assert len(msgs) == 1
    assert len(msgs[0].content) == history.SEED_MSG_MAX_CHARS


class _FakeAgent:
    def __init__(self, fail=False):
        self.fail = fail
        self.calls = []

    async def aupdate_state(self, config, values):
        if self.fail:
            raise RuntimeError("no saver")
        self.calls.append((config, values))


def test_seed_thread_writes_messages_and_turn():
    import asyncio

    agent = _FakeAgent()
    out = asyncio.run(
        history.seed_thread(
            agent,
            {"configurable": {"thread_id": "v2:u1:c1"}},
            [("user", "hi"), ("assistant", "hello")],
            turn=5,
        )
    )
    assert len(out) == 2
    cfg, values = agent.calls[0]
    assert cfg["configurable"]["thread_id"] == "v2:u1:c1"
    assert values["turn"] == 5
    assert [m.content for m in values["messages"]] == ["hi", "hello"]


def test_seed_thread_noop_without_rows_or_on_error():
    import asyncio

    agent = _FakeAgent()
    assert asyncio.run(history.seed_thread(agent, {}, [], turn=1)) == []
    assert agent.calls == []

    broken = _FakeAgent(fail=True)
    assert asyncio.run(history.seed_thread(broken, {}, [("user", "hi")], turn=1)) == []
