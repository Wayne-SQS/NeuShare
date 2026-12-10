"""FAISS 增量索引（app/ingestion/builder.py）的回归测试。

用假 store + 临时目录，完全不碰真实向量库 / MySQL / embedding 模型。
跑法：pytest -q tests/test_index_refresh.py
"""
from __future__ import annotations

import json
import os

os.environ.setdefault("JWT_SECRET", "test-only-secret-not-a-real-key-32bytes")

import pytest  # noqa: E402
from langchain_core.documents import Document  # noqa: E402

from app.config import settings  # noqa: E402
from app.ingestion import builder  # noqa: E402


def _note(name: str, text: str) -> Document:
    return Document(page_content=text, metadata={"source_type": "note", "file_name": name})


def _resource(rid: int, text: str) -> Document:
    return Document(
        page_content=text,
        metadata={"source_type": "resource", "resource_id": rid, "title": f"R{rid}"},
    )


class FakeStore:
    """只记录 add / delete，index_to_docstore_id 供 store_doc_ids 读取。"""

    def __init__(self, docs=None):
        self.added: list = []
        self.deleted: list = []
        self._counter = 0
        self.index_to_docstore_id = {i: f"seed-{i}" for i in range(len(docs or []))}

    def add_documents(self, docs):
        self.added.extend(docs)
        ids = [f"new-{self._counter + i}" for i in range(len(docs))]
        self._counter += len(docs)
        return ids

    def delete(self, ids):
        self.deleted.extend(ids)


@pytest.fixture
def fake_env(tmp_path, monkeypatch):
    (tmp_path / "index.faiss").write_bytes(b"")
    monkeypatch.setattr(settings, "vectorstore_dir", str(tmp_path))
    # 一份文档 = 一个切片，让 manifest 的 id 归属一目了然
    monkeypatch.setattr(
        builder.splitter, "split_documents",
        lambda docs: [Document(page_content=d.page_content, metadata=dict(d.metadata)) for d in docs],
    )
    state = {"store": None}

    def build(docs):
        state["store"] = FakeStore(docs)
        return state["store"]

    monkeypatch.setattr(builder.vs_mod, "build_vectorstore", build)
    monkeypatch.setattr(builder.vs_mod, "load_vectorstore", lambda: state["store"])
    monkeypatch.setattr(builder.vs_mod, "save_current", lambda: None)
    return state


def _set_sources(monkeypatch, notes, resources):
    monkeypatch.setattr(builder.loader, "load_notes", lambda: list(notes))
    monkeypatch.setattr(builder.resource_loader, "load_resources", lambda: list(resources))


# ---------------- key / 签名 / manifest ----------------

def test_doc_keys_are_stable_and_source_specific():
    assert builder._doc_key(_note("a.md", "内容")) == "note:a.md"
    assert builder._doc_key(_resource(42, "内容")) == "resource:42"


def test_signature_changes_when_content_changes():
    a = _note("a.md", "旧内容")
    b = _note("a.md", "新内容")
    assert builder._signature([a]) == builder._signature([a])
    assert builder._signature([a]) != builder._signature([b])


def test_manifest_roundtrip_and_corrupt_file(fake_env):
    manifest = {"version": builder.MANIFEST_VERSION, "entries": {"note:a.md": {"ids": ["x"]}}}
    builder._write_manifest(manifest)
    assert builder._read_manifest() == manifest
    builder._manifest_path().write_text("{broken", encoding="utf-8")
    assert builder._read_manifest() is None


# ---------------- 全量构建 + 增量刷新 ----------------

def test_build_index_writes_manifest(fake_env, monkeypatch):
    _set_sources(monkeypatch, [_note("a.md", "笔记")], [_resource(42, "资源")])
    notes, resources, chunks = builder.build_index()
    assert (notes, resources, chunks) == (1, 1, 2)
    entries = builder._read_manifest()["entries"]
    assert set(entries) == {"note:a.md", "resource:42"}
    assert all(e["ids"] and e["signature"] for e in entries.values())


def test_refresh_with_no_changes_is_noop(fake_env, monkeypatch):
    _set_sources(monkeypatch, [_note("a.md", "笔记")], [_resource(42, "资源")])
    builder.build_index()
    out = builder.refresh_index()
    assert out["mode"] == "incremental"
    assert (out["added"], out["updated"], out["removed"], out["chunks_added"]) == (0, 0, 0, 0)
    assert fake_env["store"].added == [] and fake_env["store"].deleted == []


def test_refresh_only_reembeds_changed_resource(fake_env, monkeypatch):
    _set_sources(monkeypatch, [_note("a.md", "笔记")], [_resource(42, "旧版")])
    builder.build_index()
    old_ids = builder._read_manifest()["entries"]["resource:42"]["ids"]

    _set_sources(monkeypatch, [_note("a.md", "笔记")], [_resource(42, "新版内容")])
    out = builder.refresh_index()

    assert out["mode"] == "incremental"
    assert (out["added"], out["updated"], out["removed"], out["chunks_added"]) == (0, 1, 0, 1)
    assert old_ids[0] in fake_env["store"].deleted
    assert len(fake_env["store"].added) == 1
    assert builder._read_manifest()["entries"]["note:a.md"]["ids"] == ["seed-0"]


def test_refresh_handles_new_and_unpublished_resources(fake_env, monkeypatch):
    _set_sources(monkeypatch, [_note("a.md", "笔记")], [_resource(42, "旧资源")])
    builder.build_index()

    # 42 下架（不再 status=1），43 新审核通过
    _set_sources(monkeypatch, [_note("a.md", "笔记")], [_resource(43, "新资源")])
    out = builder.refresh_index()

    assert out["mode"] == "incremental"
    assert out["added"] == 1 and out["removed"] == 1 and out["updated"] == 0
    entries = builder._read_manifest()["entries"]
    assert "resource:42" not in entries and "resource:43" in entries


def test_refresh_without_manifest_rebuilds_once(fake_env, monkeypatch):
    _set_sources(monkeypatch, [_note("a.md", "笔记")], [])
    builder.build_index()
    builder._manifest_path().unlink()
    out = builder.refresh_index()
    assert out["mode"] == "rebuild_no_manifest"
    assert builder._read_manifest() is not None  # 重建后补上了账本


def test_refresh_falls_back_to_full_rebuild_on_store_error(fake_env, monkeypatch):
    _set_sources(monkeypatch, [_note("a.md", "笔记")], [_resource(42, "资源")])
    builder.build_index()

    class BrokenStore(FakeStore):
        def delete(self, ids):
            raise RuntimeError("faiss index corrupted")

    monkeypatch.setattr(builder.vs_mod, "load_vectorstore", lambda: BrokenStore([]))
    _set_sources(monkeypatch, [_note("a.md", "笔记")], [_resource(42, "改过了")])
    out = builder.refresh_index()
    assert out["mode"] == "rebuild_fallback"
    assert out["reason"] == "RuntimeError"
    # 回退重建后的账本必须是新的
    entries = json.loads(builder._manifest_path().read_text(encoding="utf-8"))["entries"]
    assert set(entries) == {"note:a.md", "resource:42"}


def test_refresh_skips_instead_of_deleting_when_sources_unavailable(fake_env, monkeypatch):
    """数据库连不上时，空的来源列表不能触发「全部下架」的批量删除。"""
    _set_sources(monkeypatch, [_note("a.md", "笔记")], [_resource(42, "资源")])
    builder.build_index()

    def boom():
        raise OSError("mysql down")

    monkeypatch.setattr(builder, "_current_groups", boom)
    out = builder.refresh_index()
    assert out["mode"] == "skipped"
    assert out["reason"] == "OSError"
    assert fake_env["store"].deleted == []
    assert fake_env["store"].added == []
    # 账本必须原封不动
    assert "resource:42" in builder._read_manifest()["entries"]


def test_rebuild_endpoint_and_refresh_endpoint_are_separate():
    src = open(
        os.path.join(os.path.dirname(__file__), "..", "app", "main.py"), encoding="utf-8"
    ).read()
    assert 'builder.build_index()' in src
    assert 'builder.refresh_index()' in src
