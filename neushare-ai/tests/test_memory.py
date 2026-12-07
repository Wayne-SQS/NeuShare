"""跨会话长期记忆的纯函数单测（不依赖 MySQL）。

DB 读写由 SQLAlchemy 保证，这里只锁住「容易被改坏」的纯逻辑：
解析模型输出、拼接 prompt、空输入防御。
"""
import os

os.environ.setdefault("JWT_SECRET", "test-secret")
os.environ.setdefault("DEEPSEEK_API_KEY", "sk-test")


def test_categories_cover_four_kinds():
    from app.memory import store

    assert store.CATEGORIES == ("goal", "preference", "progress", "fact")
    assert set(store.CATEGORY_LABELS) == set(store.CATEGORIES)


def test_recall_text_without_user_returns_empty():
    from app.memory import store

    assert store.recall_text(None) == ""
    assert store.recall_text(0) == ""


def test_parse_extracts_json_from_noise():
    from app.memory.extract import _parse

    raw = '好的，结果如下：\n[{"category":"preference","content":"用户喜欢先看代码再看原理"}]'
    items = _parse(raw)
    assert len(items) == 1
    assert items[0]["category"] == "preference"
    assert "先看代码" in items[0]["content"]


def test_parse_handles_markdown_code_block():
    from app.memory.extract import _parse

    raw = '```json\n[{"category":"goal","content":"用户想考东北大学计算机"}]\n```'
    items = _parse(raw)
    assert len(items) == 1
    assert items[0]["category"] == "goal"


def test_parse_drops_invalid_and_unknown_category():
    from app.memory.extract import _parse

    raw = '[{"category":"mood","content":"今天心情不好"},{"category":"goal","content":"考研"}]'
    items = _parse(raw)
    assert len(items) == 1
    assert items[0]["category"] == "goal"


def test_parse_strips_quoted_keys():
    """线上实测：模型偶尔输出 {"\\"category\\": ...}，key 里带引号。"""
    from app.memory.extract import _parse

    raw = '[{"\\"category\\"": "goal", "\\"content\\"": "用户想考 408"}]'
    items = _parse(raw)
    assert len(items) == 1
    assert items[0]["category"] == "goal"
    assert items[0]["content"] == "用户想考 408"


def test_parse_strips_whitespace_in_keys():
    from app.memory.extract import _parse

    raw = '[{" category ": "preference", " content ": "喜欢简洁"}]'
    items = _parse(raw)
    assert len(items) == 1
    assert items[0]["category"] == "preference"


def test_extract_prompt_renders_without_format_error():
    """回归：prompt 里的 JSON 示例含 {}，用 str.format 会抛 KeyError('"category"')。"""
    from app.memory.extract import EXTRACT_PROMPT

    rendered = EXTRACT_PROMPT.replace("{question}", "我准备考研").replace(
        "{answer}", "好的"
    )
    assert "我准备考研" in rendered
    assert "好的" in rendered
    assert '{"category"' in rendered  # JSON 示例原样保留
    # 确认没有残留未替换的占位符（JSON 示例不算）
    assert "{question}" not in rendered
    assert "{answer}" not in rendered


def test_parse_returns_empty_on_garbage():
    from app.memory.extract import _parse

    assert _parse("") == []
    assert _parse("抱歉我无法提取") == []
    assert _parse('[{"category":"goal"}]') == []


def test_parse_caps_at_five_items():
    from app.memory.extract import _parse

    raw = "[" + ",".join(
        '{"category":"fact","content":"事实%d"}' % i for i in range(9)
    ) + "]"
    assert len(_parse(raw)) == 5


def test_build_prompt_injects_memory_block():
    from app.agent.graph import build_prompt

    plain = build_prompt({})[0].content
    assert "长期记忆" not in plain

    with_mem = build_prompt({"memory": "- [偏好习惯] 用户喜欢先看代码"})[0].content
    assert "[关于该用户的长期记忆" in with_mem
    assert "用户喜欢先看代码" in with_mem
    assert "不要主动复述" in with_mem


def test_memory_and_summary_coexist():
    from app.agent.graph import build_prompt

    content = build_prompt(
        {"memory": "- [学习目标] 考研 408", "summary": "上一轮聊过数据结构"}
    )[0].content
    assert "[关于该用户的长期记忆" in content
    assert "[此前对话摘要]" in content
    # 记忆在摘要之前，摘要是最靠近本轮的内容
    assert content.index("长期记忆") < content.index("此前对话摘要")


def test_agent_state_declares_memory_field():
    from app.agent.graph import NeushareAgentState

    ann = getattr(NeushareAgentState, "__annotations__", {})
    assert "memory" in ann


def test_stream_answer_accepts_memory_text():
    import inspect

    from app.agent.stream import stream_answer

    params = inspect.signature(stream_answer).parameters
    assert "memory_text" in params
    assert params["memory_text"].default == ""
