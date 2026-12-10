"""课件解析（app/ingestion/documents.py）：PDF / DOCX / PPTX 抽文本。

真实站内资料基本都是这三类文件；这里保证：能抽的抽出来、抽不出的安静跳过，
绝不让一份坏文件把整次索引打断。
"""
from __future__ import annotations

import os

os.environ.setdefault("JWT_SECRET", "test-only-secret-not-a-real-key-32bytes")

from app.ingestion import documents  # noqa: E402


def test_docx_paragraphs_and_tables(tmp_path):
    import docx

    document = docx.Document()
    document.add_paragraph("死锁是指多个进程因争夺资源而互相等待的现象。")
    table = document.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = "FCFS"
    table.rows[0].cells[1].text = "先来先服务"
    path = tmp_path / "note.docx"
    document.save(str(path))

    text = documents.extract_text(path)

    assert "死锁" in text
    assert "FCFS | 先来先服务" in text


def test_pptx_slide_text_and_notes(tmp_path):
    from pptx import Presentation

    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = "进程调度"
    slide.placeholders[1].text = "时间片轮转 RR"
    slide.notes_slide.notes_text_frame.text = "记得讲时间片大小的选择"
    path = tmp_path / "deck.pptx"
    deck.save(str(path))

    text = documents.extract_text(path)

    assert "进程调度" in text and "时间片轮转" in text
    assert "备注" in text and "时间片大小" in text


def test_broken_files_return_empty_string(tmp_path):
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"broken")
    assert documents.extract_text(bad) == ""

    assert documents.extract_text(tmp_path / "missing.docx") == ""


def test_unknown_extension_is_not_a_document(tmp_path):
    path = tmp_path / "a.zip"
    path.write_bytes(b"PK")
    assert documents.extract_text(path) == ""
    assert documents.is_document("a.PDF") is True
    assert documents.is_document("a.txt") is False


def test_long_text_is_clipped(monkeypatch, tmp_path):
    path = tmp_path / "big.txt"
    path.write_text("x")
    monkeypatch.setitem(documents._PARSERS, ".txt", lambda p: "啊" * (documents.MAX_CHARS + 500))
    assert len(documents.extract_text(path)) == documents.MAX_CHARS


# ---------------- 扫描件 OCR（没有文字层的 PDF） ----------------

def _scanned_pdf(tmp_path, text: str):
    """造一份「只有图片、没有文字层」的 PDF，模拟手机拍的课件。"""
    pytest = __import__("pytest")
    pytest.importorskip("pymupdf")
    pytest.importorskip("rapidocr")
    import pymupdf
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (1000, 220), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 38)
    draw.text((30, 60), text, font=font, fill="black")
    png = tmp_path / "scan.png"
    image.save(png)

    pdf = tmp_path / "scan.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=1000, height=220)
    page.insert_image(pymupdf.Rect(0, 0, 1000, 220), filename=str(png))
    doc.save(str(pdf))
    doc.close()
    return pdf


def test_scanned_pdf_falls_back_to_ocr(tmp_path):
    pdf = _scanned_pdf(tmp_path, "死锁是指多个进程互相等待资源")
    assert documents._pdf_text(pdf) != ""  # 走 OCR 才有内容
    text = documents.extract_text(pdf)
    assert "死锁" in text and "进程" in text


def test_ocr_can_be_switched_off(tmp_path, monkeypatch):
    from app.config import settings

    pdf = _scanned_pdf(tmp_path, "扫描件内容")
    monkeypatch.setattr(settings, "ocr_enabled", False)
    assert documents._pdf_text(pdf).strip() == ""


def test_legacy_office_extensions_are_not_parsed(tmp_path):
    doc = tmp_path / "old.doc"
    doc.write_bytes(b"\xd0\xcf\x11\xe0")  # OLE 头，但内容不可解析
    assert documents.extract_text(doc) == ""
    assert documents.is_document("old.doc") is False
    assert documents.LEGACY_EXTS == {".doc", ".ppt"}
