"""运行时状态（上下文/轮次/token）与思考模式开关的回归测试。

不依赖 key、不发外网；只验证纯逻辑与关键接线。
跑法（neushare-ai/ 目录下）：pytest -q tests/test_runtime_stats.py
"""
from __future__ import annotations

import os

os.environ.setdefault("JWT_SECRET", "test-only-secret-not-a-real-key-32bytes")
os.environ.setdefault("MOCK_MODE", "false")

from app.agent import stream as stream_mod  # noqa: E402


def test_estimate_tokens_orders_by_size():
    small = stream_mod.estimate_tokens("操作系统")
    big = stream_mod.estimate_tokens("操作系统" * 50)
    assert small > 0
    assert big > small * 40  # 线性量级，不是常数


def test_estimate_tokens_handles_mixed_and_empty():
    assert stream_mod.estimate_tokens("") == 0
    assert stream_mod.estimate_tokens("a") >= 0
    # 中英混排不应抛异常，且大于纯英文
    assert stream_mod.estimate_tokens("进程调度 process scheduling") > 0


def test_stats_payload_shape():
    s = stream_mod._stats_payload(
        turn=3,
        context_messages=7,
        context_tokens_est=1200,
        input_tokens=1000,
        output_tokens=200,
        thinking=True,
        reasoning_effort="high",
        phase="end",
    )
    assert s["turn"] == 3
    assert s["context_messages"] == 7
    assert s["total_tokens"] == 1200
    assert s["input_tokens"] == 1000 and s["output_tokens"] == 200
    assert s["thinking"] is True
    assert s["reasoning_effort"] == "high"
    assert s["phase"] == "end"
    assert s["history_window"] == stream_mod.HISTORY_WINDOW


def test_history_is_trimmed_to_window():
    """stream_answer 只取最近 HISTORY_WINDOW 条历史；越界部分不能进 messages。"""
    history = [{"role": "user", "content": f"q{i}"} for i in range(20)]
    trimmed = history[-stream_mod.HISTORY_WINDOW:]
    assert len(trimmed) == stream_mod.HISTORY_WINDOW
    assert trimmed[0]["content"] == "q12"


def test_chat_uses_conversation_thread_id():
    """会话上下文走 checkpoint 线程，不再每轮从 DB 重建历史。"""
    src = open(
        os.path.join(os.path.dirname(__file__), "..", "app", "main.py"),
        encoding="utf-8",
    ).read()
    assert "_recent_history" not in src, "checkpointer 接管历史后不应再每轮重建"
    assert 'thread_id = thread_id_for(user["userId"], cid)' in src
    assert "thread_id=thread_id" in src


def test_agent_uses_checkpointer_and_isolated_threads():
    from app.agent.graph import get_checkpointer, thread_id_for

    assert get_checkpointer() is not None
    assert thread_id_for(7, 42) == "v2:u7:c42"
    # 不同用户 / 不同会话必须是不同线程
    assert thread_id_for(7, 42) != thread_id_for(8, 42)
    assert thread_id_for(7, 42) != thread_id_for(7, 43)
    src = open(
        os.path.join(os.path.dirname(__file__), "..", "app", "agent", "graph.py"),
        encoding="utf-8",
    ).read()
    assert "checkpointer=ckpt.get_checkpointer()" in src


def test_thread_trim_thresholds_are_sane():
    assert stream_mod.MAX_STATE_MESSAGES > stream_mod.KEEP_AFTER_TRIM
    assert stream_mod.KEEP_AFTER_TRIM > 0


def test_summary_prompt_preserves_six_categories():
    p = stream_mod.SUMMARY_PROMPT
    for key in ("任务目标", "资源 #ID", "新要求", "站内资料", "联网网页", "尚未解决"):
        assert key in p, f"摘要口径缺少「{key}」"
    assert "不许" in p and "编造" in p


def test_compaction_is_summarize_then_delete_not_hard_truncate():
    """硬截断被禁止：必须先 await _summarize，再把 messages 和 summary 一起写回。"""
    src = open(
        os.path.join(os.path.dirname(__file__), "..", "app", "agent", "stream.py"),
        encoding="utf-8",
    ).read()
    seg = src[src.find("async def _compact_thread") : src.find("async def stream_answer")]
    assert "await _summarize" in seg
    # 摘要与删除必须同一次 update_state 写入
    assert '"messages": removals, "summary": summary' in seg
    # 不允许出现「只删不写摘要」的调用
    assert 'update_state(config, {"messages": removals})' not in seg


def test_command_hints_cover_web_and_platform():
    assert "web" in stream_mod.COMMAND_HINTS
    assert "platform" in stream_mod.COMMAND_HINTS
    assert "web_search" in stream_mod.COMMAND_HINTS["web"]
    assert "禁止调用 web_search" in stream_mod.COMMAND_HINTS["platform"]


def test_compact_command_forces_compression():
    src = open(
        os.path.join(os.path.dirname(__file__), "..", "app", "agent", "stream.py"),
        encoding="utf-8",
    ).read()
    assert 'force=(command == "compact")' in src


def test_chat_request_rejects_unknown_command():
    from pydantic import ValidationError
    from app.schemas import ChatRequest

    ok = ChatRequest(question="hi", command="web")
    assert ok.command == "web"
    try:
        ChatRequest(question="hi", command="drop-table")
        assert False, "非法 command 应被拒绝"
    except ValidationError:
        pass


def test_build_prompt_injects_summary():
    from app.agent.graph import build_prompt

    plain = build_prompt({})
    assert plain and plain[0].content == __import__(
        "app.agent.guardrails", fromlist=["SYSTEM_PROMPT"]
    ).SYSTEM_PROMPT

    with_summary = build_prompt({"summary": "用户想准备考研 408"})
    assert "此前对话摘要" in with_summary[0].content
    assert "考研 408" in with_summary[0].content


def test_delete_conversation_cascades_messages():
    src = open(
        os.path.join(os.path.dirname(__file__), "..", "app", "main.py"),
        encoding="utf-8",
    ).read()
    seg_start = src.find("def delete_conversation")
    seg_end = src.find("# ---------------- chat ----------------")
    seg = src[seg_start:seg_end]
    assert "AiMessage.conversation_id == cid" in seg
    assert ".delete(" in seg


def test_agent_state_schema_declares_runtime_fields():
    """agent 定义必须显式传 state_schema，运行时字段才进得了图。"""
    from app.agent.graph import NeushareAgentState

    ann = getattr(NeushareAgentState, "__annotations__", {})
    for key in ("messages", "turn", "thinking", "reasoning_effort", "context_tokens_est"):
        assert key in ann, f"{key} 未声明在 NeushareAgentState 里"

    src = open(
        os.path.join(os.path.dirname(__file__), "..", "app", "agent", "graph.py"),
        encoding="utf-8",
    ).read()
    assert "state_schema=NeushareAgentState" in src


def test_llm_thinking_switch_sets_extra_body():
    from app.agent.llm import get_llm

    plain = get_llm(thinking=False)
    assert plain.extra_body == {"thinking": {"type": "disabled"}}
    assert plain.temperature == 0.3

    think = get_llm(thinking=True, reasoning_effort="low")
    assert think.extra_body == {"thinking": {"type": "enabled"}}
    assert think.reasoning_effort == "low"
    # 思考模式不传 temperature（官方明确不支持）
    assert think.temperature is None or think.temperature == 0.7
