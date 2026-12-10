"""笔记加载：占位文件不得进索引；真实课件（PDF/DOCX/PPTX）必须能进。

2026-12 真实联调发现：后端为「没有附件」的资源自动生成的占位文件被索引进 FAISS 后，
出题会把「NeuShare 演示占位文件」挖成一道题。同时，站内课件几乎都是 PDF/PPT，
而索引只认纯文本 —— 真实资料等于没进 RAG。这里同时守住这两条。
"""
from __future__ import annotations

import os

os.environ.setdefault("JWT_SECRET", "test-only-secret-not-a-real-key-32bytes")

import pytest  # noqa: E402

from app.config import settings  # noqa: E402
from app.ingestion import loader  # noqa: E402

PLACEHOLDER = (
    "NeuShare 演示占位文件\n"
    "========================\n"
    "标题：操作系统-进程调度算法详解\n"
    "资源ID：4\n"
    "类型：document\n"
    "描述：详细讲解 FCFS、SJF 等调度算法。\n"
)


def _no_db(monkeypatch):
    """单测不连库：默认「没有资源映射」。"""
    monkeypatch.setattr(loader, "_resource_map", lambda: {})


def test_placeholder_notes_are_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "uploads_dir", str(tmp_path))
    _no_db(monkeypatch)
    (tmp_path / "real.md").write_text("进程调度算法包括 FCFS、SJF 和 RR。", encoding="utf-8")
    (tmp_path / "placeholder.md").write_text(PLACEHOLDER, encoding="utf-8")

    docs = loader.load_notes()

    assert [d.metadata["file_name"] for d in docs] == ["real.md"]


def test_is_placeholder_tolerates_leading_blank_lines():
    assert loader.is_placeholder("\n\n" + PLACEHOLDER)
    assert not loader.is_placeholder("NuShare 使用说明：这是一份真实笔记")
    assert not loader.is_placeholder("进程调度算法包括 FCFS。")


def test_empty_notes_are_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "uploads_dir", str(tmp_path))
    _no_db(monkeypatch)
    (tmp_path / "blank.md").write_text("   \n\t\n", encoding="utf-8")

    assert loader.load_notes() == []


def test_images_are_not_indexed(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "uploads_dir", str(tmp_path))
    _no_db(monkeypatch)
    (tmp_path / "cover.jpg").write_bytes(b"\xff\xd8\xff")

    assert loader.load_notes() == []


def test_docx_courseware_is_indexed(tmp_path, monkeypatch):
    import docx

    monkeypatch.setattr(settings, "uploads_dir", str(tmp_path))
    _no_db(monkeypatch)
    document = docx.Document()
    document.add_paragraph("死锁是指多个进程因争夺资源而互相等待的现象。")
    document.save(str(tmp_path / "course.docx"))

    docs = loader.load_notes()

    assert len(docs) == 1
    assert "死锁是指" in docs[0].page_content
    assert docs[0].metadata["file_name"] == "course.docx"


def test_pptx_courseware_is_indexed(tmp_path, monkeypatch):
    from pptx import Presentation

    monkeypatch.setattr(settings, "uploads_dir", str(tmp_path))
    _no_db(monkeypatch)
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = "进程调度"
    slide.placeholders[1].text = "FCFS 先来先服务，SJF 短作业优先。"
    deck.save(str(tmp_path / "slides.pptx"))

    docs = loader.load_notes()

    assert len(docs) == 1
    assert "FCFS" in docs[0].page_content


def test_broken_pdf_is_skipped_without_raising(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "uploads_dir", str(tmp_path))
    _no_db(monkeypatch)
    (tmp_path / "broken.pdf").write_bytes(b"not a real pdf")

    assert loader.load_notes() == []


def test_legacy_doc_is_skipped_without_crashing(tmp_path, monkeypatch):
    # .doc/.ppt 是二进制老格式：解析不了就跳过（并留日志），不能假装索引成功
    monkeypatch.setattr(settings, "uploads_dir", str(tmp_path))
    _no_db(monkeypatch)
    (tmp_path / "old.doc").write_bytes(b"\xd0\xcf\x11\xe0")

    assert loader.load_notes() == []


def test_linked_file_takes_resource_title(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "uploads_dir", str(tmp_path))
    (tmp_path / "3f9a.pdf").write_bytes(b"")  # 内容由 extract_document 打桩提供
    # 2026-12 起 loader 走 extract_document（返回 (正文, 格式)），不再是 extract_text
    monkeypatch.setattr(
        loader, "extract_document",
        lambda p, allow_remote=False: ("高等数学 第一章 函数与极限", "text"),
    )
    monkeypatch.setattr(
        loader, "_resource_map",
        lambda: {"3f9a.pdf": {"resource_id": 7, "title": "高等数学(上)期末复习笔记",
                              "status": 1, "allow_ai_parse": 1}},
    )

    docs = loader.load_notes()

    assert docs[0].metadata["title"] == "高等数学(上)期末复习笔记"
    assert docs[0].metadata["resource_id"] == 7


def test_file_of_unpublished_resource_is_not_indexed(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "uploads_dir", str(tmp_path))
    monkeypatch.setattr(
        loader, "extract_document",
        lambda p, allow_remote=False: ("待审核资料正文", "text"),
    )
    monkeypatch.setattr(
        loader, "_resource_map",
        lambda: {"draft.pdf": {"resource_id": 9, "title": "待审核课件", "status": 0}},
    )
    (tmp_path / "draft.pdf").write_bytes(b"")

    assert loader.load_notes() == []


def test_unlinked_file_is_skipped_when_resource_table_is_readable(tmp_path, monkeypatch):
    """上传失败 / 已删除资源留下的孤儿文件不能进知识库（用户根本看不到它）。"""
    monkeypatch.setattr(settings, "uploads_dir", str(tmp_path))
    monkeypatch.setattr(settings, "index_unlinked_notes", False)
    monkeypatch.setattr(
        loader, "_resource_map",
        lambda: {"kept.md": {"resource_id": 1, "title": "已发布资料", "status": 1}},
    )
    (tmp_path / "orphan.md").write_text("上传失败留下的文件", encoding="utf-8")

    assert loader.load_notes() == []


def test_unlinked_file_can_be_indexed_when_switched_on(tmp_path, monkeypatch):
    """开发 / 演示时可以用 INDEX_UNLINKED_NOTES=true 放宽。"""
    monkeypatch.setattr(settings, "uploads_dir", str(tmp_path))
    monkeypatch.setattr(settings, "index_unlinked_notes", True)
    monkeypatch.setattr(
        loader, "_resource_map",
        lambda: {"kept.md": {"resource_id": 1, "title": "已发布资料", "status": 1}},
    )
    (tmp_path / "demo.md").write_text("演示用笔记正文", encoding="utf-8")

    assert [d.metadata["file_name"] for d in loader.load_notes()] == ["demo.md"]


# ---------------------------------------------------------------- 发布者授权门


def test_unauthorized_body_is_not_indexed_at_all(tmp_path, monkeypatch):
    """发布者没勾「允许 AI 解析」→ 正文整份不进知识库，连解析都不做。"""
    monkeypatch.setattr(settings, "uploads_dir", str(tmp_path))
    parsed: list = []
    monkeypatch.setattr(
        loader, "extract_document",
        lambda p, allow_remote=False: (parsed.append(p), ("正文", "text"))[1],
    )
    monkeypatch.setattr(
        loader, "_resource_map",
        lambda: {"no-consent.pdf": {"resource_id": 3, "title": "别人的课件",
                                    "status": 1, "allow_ai_parse": 0}},
    )
    (tmp_path / "no-consent.pdf").write_bytes(b"%PDF-1.4")

    assert loader.load_notes() == []
    assert parsed == [], "未授权时连解析都不该发生"


def test_authorized_body_is_indexed_without_uploading(tmp_path, monkeypatch):
    """授权 = 允许入库；云端总闸关着时用本地解析入库，不出网。"""
    monkeypatch.setattr(settings, "uploads_dir", str(tmp_path))
    monkeypatch.setattr(settings, "mineru_allow_remote", False)
    seen = {}

    def fake_extract(p, allow_remote=False):
        seen["allow_remote"] = allow_remote
        return "授权后的正文", "text"

    monkeypatch.setattr(loader, "extract_document", fake_extract)
    monkeypatch.setattr(
        loader, "_resource_map",
        lambda: {"ok.pdf": {"resource_id": 4, "title": "我的笔记", "status": 1, "allow_ai_parse": 1}},
    )
    (tmp_path / "ok.pdf").write_bytes(b"%PDF-1.4")

    docs = loader.load_notes()

    assert [d.metadata["file_name"] for d in docs] == ["ok.pdf"]
    assert seen["allow_remote"] is False, "总闸关：授权了也不出网"


def test_authorized_body_uses_cloud_when_gate_open(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "uploads_dir", str(tmp_path))
    monkeypatch.setattr(settings, "mineru_allow_remote", True)
    seen = {}

    def fake_extract(p, allow_remote=False):
        seen["allow_remote"] = allow_remote
        return "# 章\n\n正文", "markdown"

    monkeypatch.setattr(loader, "extract_document", fake_extract)
    monkeypatch.setattr(
        loader, "_resource_map",
        lambda: {"ok.pdf": {"resource_id": 4, "title": "我的笔记", "status": 1, "allow_ai_parse": 1}},
    )
    (tmp_path / "ok.pdf").write_bytes(b"%PDF-1.4")

    docs = loader.load_notes()

    assert docs and docs[0].metadata["content_format"] == "markdown"
    assert seen["allow_remote"] is True


def test_missing_authorization_column_denies_by_default(tmp_path, monkeypatch):
    """老库没跑 V10 迁移（meta 里没有 allow_ai_parse）→ 一律按未授权处理。"""
    monkeypatch.setattr(settings, "uploads_dir", str(tmp_path))
    monkeypatch.setattr(
        loader, "_resource_map",
        lambda: {"old.pdf": {"resource_id": 5, "title": "存量资料", "status": 1}},
    )
    (tmp_path / "old.pdf").write_bytes(b"%PDF-1.4")

    assert loader.load_notes() == []


def test_resource_map_failure_propagates(tmp_path, monkeypatch):
    """读不到授权信息必须失败，不能「猜成都授权」。"""
    monkeypatch.setattr(settings, "uploads_dir", str(tmp_path))
    (tmp_path / "x.pdf").write_bytes(b"%PDF-1.4")

    def boom():
        raise RuntimeError("db down")

    monkeypatch.setattr(loader, "_resource_map", boom)

    with pytest.raises(RuntimeError):
        loader.load_notes()
