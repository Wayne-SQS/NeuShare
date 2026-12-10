"""从真实课件里抽文本：PDF / DOCX / PPTX（2026-12 真实数据接入）。

站内资料的主体是课件和讲义，格式几乎都是 PDF / PPT / DOCX；在这之前，
索引只认 ``.md/.txt/.c/...`` 这些纯文本，于是「115 份资源」里能进 RAG 的只有
十几个演示用 .md —— 真实资料等于完全没进知识库。

2026-12 起 PDF 多了一条更好的路：``allow_remote=True``（= 上传者已授权）时先交给
``mineru_client`` 走云端 MinerU 解析成 **Markdown**，版面/公式/表格都能保留，
切块还能按标题层级切。未授权 / 不可用 / 失败都自动回落到下面的本地解析。

这里只做一件事：**把文件变成文本**。抽不出来就返回空串（由调用方跳过），
绝不抛异常打断整次索引；扫描版 PDF 没有文字层，需要先 OCR，这里如实返回空。
"""
from __future__ import annotations

import logging
from pathlib import Path

from app.config import settings

log = logging.getLogger("documents")

DOC_EXTS = {".pdf", ".docx", ".pptx"}
# 老二进制 Office 格式：没有纯 Python 解析器（python-docx/-pptx 只认 OOXML），
# 需要 LibreOffice 转存，镜像里没装，这里显式跳过并留日志，不假装读到了。
LEGACY_EXTS = {".doc", ".ppt"}

# 单文件上限：一份 500 页的扫描课件抽出来的文本可能几十 MB，
# 全塞进 FAISS 既慢又没用（幻灯片里大量是页码/页眉）。
MAX_PAGES = 200
MAX_CHARS = 200_000


def is_document(name: str) -> bool:
    return Path(name).suffix.lower() in DOC_EXTS


def _clip(text: str) -> str:
    text = (text or "").strip()
    return text[:MAX_CHARS] if len(text) > MAX_CHARS else text


# ---------------------------------------------------------------- PDF

def _pdf_text(path: Path) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    if getattr(reader, "is_encrypted", False):
        try:
            reader.decrypt("")  # 只尝试「空密码」的常见加密，别去爆破
        except Exception:  # noqa: BLE001
            log.warning("PDF 已加密且无法用空密码打开，跳过: %s", path.name)
            return ""
    parts: list[str] = []
    for page in reader.pages[:MAX_PAGES]:
        try:
            parts.append(page.extract_text() or "")
        except Exception as e:  # noqa: BLE001 —— 单页坏了不影响其它页
            log.debug("PDF 单页解析失败 %s: %s", path.name, e)
        if sum(len(p) for p in parts) > MAX_CHARS:
            break
    text = "\n".join(parts)
    if len(text.strip()) >= 20:
        return text
    # 扫描版 / 手机拍的 PDF 没有文字层，extract_text 返回空：光栅化后走 OCR
    ocr = _ocr_pdf(path)
    if ocr.strip():
        log.info("PDF 无文字层，已 OCR：%s（%s 字）", path.name, len(ocr))
        return ocr
    return text


# ---------------------------------------------------------------- OCR（扫描件）

_ocr_engine = None


def _get_ocr_engine():
    """懒加载：不装 OCR 依赖时，普通课件解析完全不受影响。"""
    global _ocr_engine
    if _ocr_engine is None:
        from rapidocr import RapidOCR

        _ocr_engine = RapidOCR()
    return _ocr_engine


def _ocr_pdf(path: Path) -> str:
    """把 PDF 每页渲染成位图再 OCR；页数与字数都有上限，别让一份扫描件拖死索引。"""
    if not settings.ocr_enabled:
        return ""
    try:
        import numpy as np
        import pymupdf

        engine = _get_ocr_engine()
    except Exception as e:  # noqa: BLE001 —— 没装 rapidocr / pymupdf 时安静降级
        log.warning("OCR 依赖不可用，扫描件跳过（%s）: %s", path.name, e)
        return ""

    parts: list[str] = []
    try:
        with pymupdf.open(str(path)) as doc:
            for index, page in enumerate(doc):
                if index >= settings.ocr_max_pages:
                    log.info("OCR 只处理前 %s 页: %s", settings.ocr_max_pages, path.name)
                    break
                try:
                    pix = page.get_pixmap(dpi=settings.ocr_dpi)
                    arr = np.frombuffer(pix.samples, dtype=np.uint8)
                    arr = arr.reshape(pix.height, pix.width, pix.n)
                    if pix.n == 1:  # 灰度转三通道
                        arr = np.repeat(arr, 3, axis=2)
                    elif pix.n == 4:  # 去掉 alpha
                        arr = arr[:, :, :3]
                    arr = arr[:, :, ::-1]  # RGB → BGR，RapidOCR 按 OpenCV 惯例取图
                    result = engine(arr)
                    texts = getattr(result, "txts", None) or ()
                    if texts:
                        parts.append("\n".join(t for t in texts if t))
                except Exception as e:  # noqa: BLE001 —— 单页 OCR 失败不影响整份
                    log.debug("OCR 单页失败 %s p%s: %s", path.name, index + 1, e)
                if sum(len(p) for p in parts) > MAX_CHARS:
                    break
    except Exception as e:  # noqa: BLE001
        log.warning("OCR 打开 PDF 失败 %s: %s", path.name, e)
        return ""
    return "\n".join(parts)


# ---------------------------------------------------------------- DOCX

def _docx_text(path: Path) -> str:
    import docx

    document = docx.Document(str(path))
    parts = [p.text for p in document.paragraphs if p.text and p.text.strip()]
    for table in document.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text and c.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n".join(parts)


# ---------------------------------------------------------------- PPTX

def _pptx_text(path: Path) -> str:
    from pptx import Presentation

    deck = Presentation(str(path))
    parts: list[str] = []
    for index, slide in enumerate(deck.slides, start=1):
        if index > MAX_PAGES:
            break
        # 不含文字的形状（图片、线条）直接跳过；表格单元格单独取
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False):
                text = (shape.text_frame.text or "").strip()
                if text:
                    parts.append(text)
            if getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    cells = [c.text.strip() for c in row.cells if c.text and c.text.strip()]
                    if cells:
                        parts.append(" | ".join(cells))
        notes = getattr(slide, "has_notes_slide", False) and slide.notes_slide
        if notes:
            note_text = (notes.notes_text_frame.text or "").strip() if notes.notes_text_frame else ""
            if note_text:
                parts.append("备注: " + note_text)
    return "\n".join(parts)


_PARSERS = {".pdf": _pdf_text, ".docx": _docx_text, ".pptx": _pptx_text}


def extract_document(path: str | Path, *, allow_remote: bool = False) -> tuple[str, str]:
    """把一份课件抽成正文，并告诉调用方它是哪种格式。

    返回 ``(正文, "markdown" | "text")``。格式很重要：MinerU 产出的是带标题层级的
    Markdown，切块时能走 ``MarkdownHeaderTextSplitter`` 按节切，而不是 500 字硬切。

    解析顺序（只有 PDF 有两条路）：
      1. ``allow_remote=True`` 且 MinerU 可用 → 云端解析成 Markdown；
      2. 否则 / 失败 → 本地 pypdf（无文字层再 OCR）。

    ``allow_remote`` 默认 False 是版权防线：没拿到上传者授权就绝不碰网络。
    云端失败时静默回落，调用方不需要 try/except。
    """
    p = Path(path)
    parser = _PARSERS.get(p.suffix.lower())
    if parser is None:
        return "", "text"

    if p.suffix.lower() == ".pdf" and allow_remote:
        # 延迟导入：documents 的纯解析单测不该被 config/子进程依赖拖累
        from app.ingestion import mineru_client

        markdown = mineru_client.parse_to_markdown(p, allow_remote=True)
        if markdown:
            return _clip(markdown), "markdown"

    try:
        return _clip(parser(p)), "text"
    except Exception as e:  # noqa: BLE001 —— 坏文件只跳过这一份
        log.warning("解析失败 %s: %s", p.name, e)
        return "", "text"


def extract_text(path: str | Path) -> str:
    """兼容旧签名：只要正文，不要格式。新代码请用 ``extract_document``。"""
    return extract_document(path)[0]
