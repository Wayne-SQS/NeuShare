"""学习工具 → LangGraph → SSE 事件 → 前端契约 的接线测试。

不依赖 API key / 数据库 / 外网：工具用假资料，图用 fake agent 只回放消息流。
跑法：pytest -q tests/test_study_wiring.py
"""
from __future__ import annotations

import asyncio
import json
import os

os.environ.setdefault("JWT_SECRET", "test-only-secret-not-a-real-key-32bytes")
os.environ.setdefault("MOCK_MODE", "false")

from langchain_core.messages import AIMessage, ToolMessage  # noqa: E402

from app.agent import stream as stream_mod  # noqa: E402
from app.agent import study_tools  # noqa: E402
from app.main import _sse_line  # noqa: E402
from app.schemas import ChatRequest, StudyFeedback  # noqa: E402

FAKE_NOTES = [
    {"ref": 1, "title": "os.md", "file_name": "os.md",
     "snippet": "进程调度算法包括 FCFS、SJF 和 RR。时间片轮转 RR 使用一个固定时间片。"},
    {"ref": 2, "title": "la.md", "file_name": "la.md",
     "snippet": "伴随矩阵是代数余子式矩阵的转置。矩阵的秩 rank(A) 是非零子式的最高阶数。"},
]
FAKE_RESOURCES = [{"resource_id": 42, "title": "操作系统复习提纲"}]


class _FakeAgent:
    """只回放消息流，不建图、不调模型。"""

    def __init__(self, chunks):
        self.chunks = chunks

    async def astream(self, _input, *, config=None, stream_mode=None):
        for chunk in self.chunks:
            yield chunk


def _tool_message(payload: dict) -> tuple:
    return ("messages", (ToolMessage(content=json.dumps(payload, ensure_ascii=False),
                                     tool_call_id="call-1"), {}))


def _run(coro):
    return asyncio.run(coro)


# ---------------- LangChain 工具 ----------------

def test_quiz_tool_returns_structured_payload(monkeypatch):
    monkeypatch.setattr(study_tools, "collect_note_dicts", lambda *a, **kw: FAKE_NOTES)
    out = json.loads(study_tools.generate_quiz.invoke({"topic": "进程调度", "count": 2}))
    assert out["quiz"]["mode"] in ("local", "recall")
    assert out["quiz"]["count"] == 2
    assert all("question" in i and "answer" in i for i in out["quiz"]["items"])


def test_quiz_tool_never_invents_questions_without_notes(monkeypatch):
    monkeypatch.setattr(study_tools, "collect_note_dicts", lambda *a, **kw: [])
    out = json.loads(study_tools.generate_quiz.invoke({"topic": "不存在的课"}))
    assert out["quiz"]["mode"] == "empty"
    assert out["quiz"]["items"] == []


def test_plan_tool_only_uses_real_resources(monkeypatch):
    monkeypatch.setattr(study_tools, "collect_resource_dicts", lambda *a, **kw: FAKE_RESOURCES)
    out = json.loads(study_tools.make_study_plan.invoke({"topic": "考研 408", "days": 5}))
    plan = out["study_plan"]
    assert len(plan["schedule"]) == 5
    assert [r["resource_id"] for r in plan["resources"]] == [42]


def test_outline_tool_returns_sections(monkeypatch):
    monkeypatch.setattr(study_tools, "collect_note_dicts", lambda *a, **kw: FAKE_NOTES)
    out = json.loads(study_tools.build_outline.invoke({"topic": "复习"}))
    assert out["outline"]["mode"] == "local"
    assert out["outline"]["sections"]


def test_graph_registers_all_study_tools():
    src = open(
        os.path.join(os.path.dirname(__file__), "..", "app", "agent", "graph.py"),
        encoding="utf-8",
    ).read()
    seg = src[src.find("tools=["):src.find("middleware=build_middleware")]
    for name in ("retrieve_notes", "search_resources", "generate_quiz",
                 "make_study_plan", "build_outline", "ask_user_tool"):
        assert name in seg, f"{name} 没有注册到 agent 工具列表"


def test_empty_quiz_does_not_suggest_more_questions():
    """出题为空时不能再推「再出几道」——那只会让用户再撞一次同样的墙。"""
    chunks = [
        ("values", {"messages": [], "turn": 1, "thinking": False}),
        ("messages", (AIMessage(content="平台暂未收录相关笔记，这次不出题。"), {})),
        _tool_message({"quiz": {"mode": "empty", "count": 0, "items": []}}),
    ]
    agent = _FakeAgent(chunks)
    events = _run(_collect(stream_mod._graph_events(
        agent, {}, {}, turn=1, thinking=False, reasoning_effort=None,
        context_messages=1, context_tokens_est=20, question="/出题 进程调度",
    )))
    suggestions = [payload for kind, payload in events if kind == "suggestions"][0]
    joined = " ".join(suggestions)
    assert "用 /出题 测一下" in joined
    assert "再出几道" not in joined


# ---------------- SSE 事件契约 ----------------

def test_graph_events_emits_study_cards_and_suggestions():
    chunks = [
        ("values", {"messages": [], "turn": 2, "thinking": False}),
        ("messages", (AIMessage(content="题目已经生成，先自己想一想。"), {})),
        _tool_message({"quiz": {"mode": "local", "count": 1, "items": [{"id": 1}]}}),
        _tool_message({"study_plan": {"days": 3, "schedule": []}}),
        _tool_message({"outline": {"mode": "local", "sections": []}}),
        _tool_message({"notes": [{"ref": 1, "title": "os.md"}], "coverage": "ok"}),
    ]
    agent = _FakeAgent(chunks)
    events = _run(_collect(stream_mod._graph_events(
        agent, {}, {}, turn=2, thinking=False, reasoning_effort=None,
        context_messages=1, context_tokens_est=20, question="讲讲进程调度",
    )))
    types = [t for t, _ in events]
    assert "quiz" in types and "study_plan" in types and "outline" in types
    assert "sources" in types and "token" in types
    assert "stats" in types and "suggestions" in types and "done" in types
    assert types.index("suggestions") < types.index("done")
    assert events[-1][0] == "done"


async def _collect(agen):
    return [e async for e in agen]


def test_sse_line_serializes_new_events():
    line = _sse_line("quiz", {"mode": "empty"}, 7)
    assert line.startswith("event: quiz\n")
    assert json.loads(line.split("data: ", 1)[1].strip())["quiz"]["mode"] == "empty"
    for event in ("study_plan", "outline"):
        assert event in _sse_line(event, {"x": 1}, 7)
    assert "suggestions" in _sse_line("suggestions", ["再问一句"], 7)


def test_chat_request_accepts_study_commands():
    for cmd in ("web", "platform", "compact", "quiz", "plan", "outline", "explain"):
        assert ChatRequest(question="hi", command=cmd).command == cmd


def test_command_hints_name_the_matching_tool():
    hints = stream_mod.COMMAND_HINTS
    for cmd, tool in (("quiz", "generate_quiz"), ("plan", "make_study_plan"),
                      ("outline", "build_outline")):
        assert cmd in hints and tool in hints[cmd]
    assert "费曼" in hints["explain"]


def test_system_prompt_documents_citations_and_study_tools():
    from app.agent.guardrails import SYSTEM_PROMPT
    assert "[1]" in SYSTEM_PROMPT and "ref" in SYSTEM_PROMPT
    assert "coverage=empty" in SYSTEM_PROMPT
    for name in ("generate_quiz", "make_study_plan", "build_outline"):
        assert name in SYSTEM_PROMPT


def test_feedback_schema_has_no_user_id_or_category():
    body = StudyFeedback(topic="进程调度", mastered=False, item_id=2)
    assert body.mastered is False and body.item_id == 2
    assert "user_id" not in StudyFeedback.model_fields
    assert "category" not in StudyFeedback.model_fields


def test_main_exposes_feedback_and_refresh_endpoints():
    src = open(
        os.path.join(os.path.dirname(__file__), "..", "app", "main.py"),
        encoding="utf-8",
    ).read()
    assert '@app.post("/ai/study/feedback")' in src
    assert '@app.post("/ai/index/refresh")' in src
    assert 'format_progress_memory' in src
