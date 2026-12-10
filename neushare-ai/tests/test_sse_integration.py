"""真实打 FastAPI 路由的集成测试（此前只有纯函数 / 源码断言）。

不启动服务、不连 MySQL、不调模型：用 TestClient 直接进路由，把鉴权、DB、
BYOK、agent 流全部换成假的，只验证本次新增的 HTTP/SSE 契约是否真的能走通。
跑法：pytest -q tests/test_sse_integration.py
"""
from __future__ import annotations

import json
import os
from types import SimpleNamespace

os.environ.setdefault("JWT_SECRET", "test-only-secret-not-a-real-key-32bytes")
os.environ.setdefault("MOCK_MODE", "false")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import main as main_mod  # noqa: E402


class FakeDB:
    """够用的假会话：只承接 chat_stream 里的计数 / 写入 / 关闭。"""

    def query(self, *a, **kw):
        return self

    def filter(self, *a, **kw):
        return self

    def order_by(self, *a, **kw):
        return self

    def limit(self, *a, **kw):
        return self

    def count(self):
        return 0

    def all(self):
        return []

    def add(self, *a, **kw):
        pass

    def commit(self):
        pass

    def close(self):
        pass


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(main_mod, "_require_user", lambda *a, **kw: {"userId": 7, "role": "user"})
    monkeypatch.setattr(main_mod, "is_allowed", lambda *a, **kw: True)
    monkeypatch.setattr(main_mod, "SessionLocal", FakeDB)
    monkeypatch.setattr(
        main_mod, "_get_or_create_conversation",
        lambda *a, **kw: SimpleNamespace(id=42, title="新对话"),
    )
    monkeypatch.setattr(main_mod, "_recent_rows", lambda *a, **kw: [])
    monkeypatch.setattr(main_mod, "_save_assistant_message", lambda *a, **kw: None)
    monkeypatch.setattr(main_mod.memory_store, "recall_text", lambda *a, **kw: "")
    monkeypatch.setattr(main_mod.memory_extract, "schedule_extract", lambda *a, **kw: None)

    async def fake_keys(*a, **kw):
        return SimpleNamespace(deepseek="", tavily="")

    monkeypatch.setattr(main_mod, "resolve_user_keys", fake_keys)
    # 不用 with TestClient(...)：避免触发 lifespan 里的索引预热 / checkpointer 初始化
    return TestClient(main_mod.app)


def _events_from_sse(text: str) -> list[tuple[str, dict]]:
    out = []
    for block in text.strip().split("\n\n"):
        lines = block.split("\n")
        event = next((l[6:].strip() for l in lines if l.startswith("event:")), "")
        data = "\n".join(l[5:].strip() for l in lines if l.startswith("data:"))
        if event:
            try:
                out.append((event, json.loads(data)))
            except Exception:  # noqa: BLE001
                out.append((event, {}))
    return out


def test_chat_stream_emits_study_cards_in_order(client, monkeypatch):
    async def fake_stream(*a, **kw):
        yield ("token", "题目已生成，先自己想一想。")
        yield ("quiz", {"mode": "local", "count": 1, "topic": "进程调度",
                        "items": [{"id": 1, "question": "进程调度算法包括 ____。", "answer": "FCFS"}]})
        yield ("sources", [{"ref": 1, "title": "操作系统笔记"}])
        yield ("study_plan", {"days": 3, "topic": "考研 408", "schedule": []})
        yield ("outline", {"mode": "local", "topic": "复习", "sections": []})
        yield ("suggestions", ["再出几道题", "用 /梳理 整理知识框架"])
        yield ("stats", {"phase": "end", "turn": 1})
        yield ("done", {"interrupted": False})

    monkeypatch.setattr(main_mod.agent_stream, "stream_answer", fake_stream)
    resp = client.post("/ai/chat/stream", json={"question": "/出题 进程调度", "command": "quiz"})
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")

    events = _events_from_sse(resp.text)
    names = [e for e, _ in events]
    for expected in ("token", "quiz", "sources", "study_plan", "outline",
                     "suggestions", "stats", "done"):
        assert expected in names
    assert names.index("quiz") < names.index("suggestions") < names.index("done")

    by_name = dict(events)
    assert by_name["quiz"]["quiz"]["items"][0]["answer"] == "FCFS"
    assert by_name["sources"]["sources"][0]["ref"] == 1
    assert by_name["suggestions"]["suggestions"][0] == "再出几道题"
    assert by_name["done"]["conversation_id"] == 42


def test_study_feedback_writes_only_current_users_memory(client, monkeypatch):
    seen = {}

    def fake_add(user_id, category, content, **kw):
        seen.update(user_id=user_id, category=category, content=content)
        return 99

    monkeypatch.setattr(main_mod.memory_store, "add_memory", fake_add)
    monkeypatch.setattr(main_mod.settings, "memory_enabled", True)
    resp = client.post("/ai/study/feedback", json={
        "topic": "进程调度", "mastered": False, "item_id": 2,
        "user_id": 999,  # 客户端伪造，必须被忽略
    })
    assert resp.status_code == 200
    assert resp.json()["data"] == {"saved": True, "memory_id": 99}
    assert seen["user_id"] == 7 and seen["category"] == "progress"
    assert "未掌握" in seen["content"]


def test_study_feedback_respects_memory_switch(client, monkeypatch):
    monkeypatch.setattr(main_mod.settings, "memory_enabled", False)
    resp = client.post("/ai/study/feedback", json={"topic": "A", "mastered": True})
    assert resp.status_code == 200
    assert resp.json()["data"]["saved"] is False


def test_index_refresh_requires_admin(client, monkeypatch):
    called = []
    monkeypatch.setattr(main_mod.builder, "refresh_index", lambda: called.append(1) or {"mode": "incremental"})
    denied = client.post("/ai/index/refresh")
    assert denied.status_code == 403

    monkeypatch.setattr(main_mod, "_require_user", lambda *a, **kw: {"userId": 1, "role": "admin"})
    ok = client.post("/ai/index/refresh")
    assert ok.status_code == 200
    assert ok.json()["data"]["mode"] == "incremental"
    assert called == [1]
