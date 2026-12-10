"""站内检索增强 + 资料上下文注入的回归测试。

不碰真实 FAISS / MySQL / 网络：用假 Document 与 monkeypatch 把外部依赖挡掉。
跑法：pytest -q tests/test_retrieval.py
"""
from __future__ import annotations

import json
import os

os.environ.setdefault("JWT_SECRET", "test-only-secret-not-a-real-key-32bytes")

from langchain_core.documents import Document  # noqa: E402

from app.agent import tools  # noqa: E402
from app.agent import resource_context  # noqa: E402
from app.ingestion import vectorstore as vs  # noqa: E402


def _doc(text, **md) -> Document:
    return Document(page_content=text, metadata=md)


class _FakeStore:
    def __init__(self, pairs):
        self.pairs = pairs

    def similarity_search_with_score(self, query, k=4):
        return self.pairs[:k]

    def similarity_search(self, query, k=4):
        return [d for d, _ in self.pairs[:k]]


# ---------------- note 检索 ----------------

def test_collect_notes_numbers_refs_and_dedupes(monkeypatch):
    pairs = [
        (_doc("进程调度算法包括 FCFS。", source_type="note", file_name="os.md"), 0.3),
        (_doc("进程调度算法包括 FCFS。", source_type="note", file_name="os.md"), 0.31),  # 重复
        (_doc("矩阵的秩 rank(A) 是最高阶数。", source_type="note", file_name="la.md"), 0.5),
    ]
    monkeypatch.setattr(tools, "search_scored", lambda *a, **kw: pairs)
    notes = tools.collect_note_dicts("复习", k=4)
    assert len(notes) == 2
    assert [n["ref"] for n in notes] == [1, 2]
    assert all(n["relevance"] == "ok" for n in notes)


def test_collect_notes_passes_resource_id_as_soft_hint(monkeypatch):
    seen = {}

    def fake(*args, **kwargs):
        seen.update(kwargs)
        return []

    monkeypatch.setattr(tools, "search_scored", fake)
    tools.collect_note_dicts("重点", k=2, resource_id=42)
    assert seen["resource_id"] == 42
    assert seen["source_type"] == "note"


def test_retrieve_notes_empty_is_explicit_not_fabricated(monkeypatch):
    monkeypatch.setattr(tools, "search_scored", lambda *a, **kw: [])
    payload = json.loads(tools.retrieve_notes.invoke({"query": "没收录的课"}))
    assert payload["notes"] == []
    assert payload["coverage"] == "empty"
    assert "不要编造" in payload["hint"] or "不要用通用知识" in payload["hint"]


def test_retrieve_notes_marks_low_confidence(monkeypatch):
    monkeypatch.setattr(tools, "search_scored", lambda *a, **kw: [
        (_doc("可能不太相关的一段文字。", source_type="note", file_name="x.md"), 2.4)
    ])
    payload = json.loads(tools.retrieve_notes.invoke({"query": "x"}))
    assert payload["coverage"] == "low"
    assert payload["notes"][0]["relevance"] == "low"


# ---------------- vectorstore 层 ----------------

def test_search_scored_filters_dedupes_and_sorts(monkeypatch):
    store = _FakeStore([
        (_doc("A", source_type="resource", title="r1"), 0.9),
        (_doc("B", source_type="note", file_name="b.md"), 0.2),
        (_doc("B", source_type="note", file_name="b.md"), 0.21),  # 重复
        (_doc("C", source_type="note", file_name="c.md"), 0.5),
    ])
    monkeypatch.setattr(vs, "load_vectorstore", lambda: store)
    result = vs.search_scored("q", k=3, source_type="note")
    assert [d.page_content for d, _ in result] == ["B", "C"]
    assert result[0][1] < result[1][1]


def test_search_scored_resource_id_is_ranking_not_hard_filter(monkeypatch):
    store = _FakeStore([
        (_doc("普通", source_type="note", file_name="a.md"), 0.1),
        (_doc("命中", source_type="note", file_name="b.md", resource_id=42), 0.8),
        (_doc("无关", source_type="note", file_name="c.md", resource_id=7), 0.2),
    ])
    monkeypatch.setattr(vs, "load_vectorstore", lambda: store)
    result = vs.search_scored("q", k=3, source_type="note", resource_id=42)
    # 硬过滤会只剩 1 条；优先排序必须保留全部 3 条且命中项排第一
    assert len(result) == 3
    assert result[0][0].page_content == "命中"


def test_legacy_similarity_search_still_returns_documents(monkeypatch):
    monkeypatch.setattr(vs, "load_vectorstore", lambda: _FakeStore([
        (_doc("A", source_type="note", file_name="a.md"), 0.1),
    ]))
    docs = vs.similarity_search("q", k=1, source_type="note")
    assert len(docs) == 1 and isinstance(docs[0], Document)


def test_search_scored_falls_back_when_scores_unsupported(monkeypatch):
    class _NoScore:
        def similarity_search_with_score(self, *a, **kw):
            raise TypeError("unsupported")

        def similarity_search(self, query, k=4):
            return [_doc("降级结果", source_type="note", file_name="x.md")]

    monkeypatch.setattr(vs, "load_vectorstore", lambda: _NoScore())
    result = vs.search_scored("q", k=1, source_type="note")
    assert result[0][0].page_content == "降级结果"
    assert result[0][1] == -1.0


# ---------------- 资源检索 / 上下文 ----------------

def test_resource_search_falls_back_to_vectorstore(monkeypatch):
    def boom(*a, **kw):
        raise OSError("backend down")

    monkeypatch.setattr(tools.httpx, "get", boom)
    monkeypatch.setattr(tools, "search_scored", lambda *a, **kw: [
        (_doc("", source_type="resource", resource_id=9, title="备用资料"), 0.2)
    ])
    items = tools.collect_resource_dicts("线性代数", limit=3)
    assert len(items) == 1 and items[0]["resource_id"] == 9


def test_resource_context_includes_real_title_and_disclaims_injection():
    brief = {"title": "线代期末笔记", "category": "数学", "description": "行列式与秩"}
    text = resource_context.format_resource_context(42, brief)
    assert "线代期末笔记" in text and "#42" in text
    assert "不是用户原话" in text and "resource_id" in text


def test_resource_context_degrades_without_brief():
    text = resource_context.format_resource_context(42, {})
    assert "ID=42" in text and "详情暂时取不到" in text


def test_fetch_resource_brief_never_raises(monkeypatch):
    def boom(*a, **kw):
        raise OSError("no backend")

    monkeypatch.setattr("httpx.get", boom)
    assert resource_context.fetch_resource_brief(42, timeout=0.01) == {}
