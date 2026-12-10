"""Load uploads as indexable documents: 纯文本笔记 + 真实课件（PDF/DOCX/PPTX）。

上传目录里的文件就是站内资源实体：``resource.content_url`` 存的是落盘文件名
（``uuid.ext`` 或 ``slug.md``）。所以这里做四件事：

  1. 纯文本按 utf-8 读，PDF / DOCX / PPTX 走 ``documents.extract_document`` 抽正文；
  2. 用「文件名 → 资源」映射把 ``3f9a....pdf`` 还原成资源标题，检索引用时人能看懂；
  3. **只索引已过审（status=1）资源对应的文件** —— 待审 / 下架的资料不该被搜到；
  4. **只索引发布者授权过 AI 解析（``allow_ai_parse=1``）的文件正文** —— 未授权
     的资料正文整份不进知识库，智能体对它仍走原来的站内关键词检索。

第 4 条是版权底线：课件是否交给 AI 解析由发布者逐份决定，平台不替他决定；
未授权 ≠「换个便宜的方式解析」，而是「这份正文不参与语义检索」。

抽不出文本的（扫描件没有文字层、加密 PDF、坏文件）直接跳过，不打断整次索引。
"""
from __future__ import annotations

import logging
from pathlib import Path

from langchain_core.documents import Document
from sqlalchemy import text as sql_text

from app.config import settings
from app.ingestion.documents import DOC_EXTS, LEGACY_EXTS, extract_document

log = logging.getLogger("loader")

_WARNED_LEGACY: set[str] = set()

NOTE_EXTS = {".md", ".markdown", ".c", ".h", ".cpp", ".sql", ".txt", ".py"}

# 后端会给「没有附件」的资源自动生成一份占位文件，内容只有标题 / 资源 ID / 简介，
# 没有任何知识点。把它索引进去只会污染检索与出题（会挖出「____ 演示占位文件」这种题），
# 因此入库前直接跳过；这些元数据本来就已经由 resource_loader 建过索引了。
PLACEHOLDER_MARK = "NeuShare 演示占位文件"


def is_placeholder(text: str) -> bool:
    return text.lstrip().startswith(PLACEHOLDER_MARK)


def _resource_map() -> dict[str, dict]:
    """``content_url``（落盘文件名）→ 资源元数据。

    读库失败**直接抛出**，不再退化成空映射：授权门依赖这里的
    ``allow_ai_parse``，拿不到就必须让整次建索引失败（refresh 会转成
    ``mode=skipped``，rebuild 会显式报错），不能「读不到就当作都授权了」。
    """
    from app.db.session import SessionLocal

    db = SessionLocal()
    try:
        rows = db.execute(
            sql_text(
                "SELECT id, title, status, content_url, upload_user_id, allow_ai_parse FROM resource "
                "WHERE content_url IS NOT NULL AND content_url <> ''"
            )
        ).fetchall()
    finally:
        db.close()
    return {
        str(row[3]).strip(): {
            "resource_id": int(row[0]),
            "title": (row[1] or "").strip(),
            "status": int(row[2] or 0),
            "upload_user_id": int(row[4] or 0),
            "allow_ai_parse": int(row[5] or 0),
        }
        for row in rows
    }


def _ai_parse_authorized(meta: dict) -> bool:
    """发布者是否授权「解析这份资料的正文并入库」。

    注意这是**进不进知识库的总门**，不是「用什么解析」的选择题：

      - 授权（``allow_ai_parse=1`` 且已发布）→ 正文解析后进向量库；
      - 未授权 → 正文**整份不进知识库**，智能体对它仍走原来的站内关键词检索
        （主后端 ``/api/resource/search``），行为与接入 AI 解析之前一致。

    字段缺失（老库没跑 V10 迁移）一律按「未授权」处理 —— 宁可少索引，
    也不能把没人同意过的内容塞进知识库。
    """
    if not meta or meta.get("status") != 1:
        return False
    return int(meta.get("allow_ai_parse") or 0) == 1


def _may_use_mineru(meta: dict) -> bool:
    """授权之后，这份文件能不能再走 MinerU 云端（会出网）？

    云端只是「更好的解析」，不是「能不能入库」：关掉总闸
    ``MINERU_ALLOW_REMOTE`` 时，已授权的资料照样用本地 pypdf / OCR 入库。
    """
    return _ai_parse_authorized(meta) and settings.mineru_allow_remote


def _read_text(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8")
    except Exception:  # noqa: BLE001 —— 老文件可能是 GBK，别让一份编码问题毁掉整次索引
        try:
            return p.read_text(encoding="utf-8", errors="ignore")
        except Exception:  # noqa: BLE001
            return ""


def load_notes() -> list[Document]:
    docs: list[Document] = []
    up = Path(settings.uploads_dir)
    if not up.exists():
        return docs
    # 让异常往上抛：授权门依赖 resource.allow_ai_parse，读不到就不能猜。
    # refresh_index 会把异常转成 mode=skipped（不动索引），build_index 会显式失败。
    resources = _resource_map()
    skipped_unauthorized: list[str] = []

    for p in sorted(up.iterdir()):
        if not p.is_file():
            continue
        ext = p.suffix.lower()
        # 先取元数据：能不能入库、能不能走云端、标题叫什么，都靠它判断
        meta = resources.get(p.name) or {}

        if resources:
            # 有资源表时只认「挂在已发布资源上」的文件：
            # 上传失败的残留、已删除资源的文件都会留在盘上，索引它们等于把
            # 用户根本看不到的内容塞进知识库，引用卡片也没法跳转。
            if not meta and not settings.index_unlinked_notes:
                continue
            if meta and meta.get("status") != 1:
                # 未过审 / 已下架：文件可能还在盘上，但绝不能进检索
                continue
            # 发布者未授权 AI 解析 → 正文整份不进知识库（连解析都不做）。
            # 智能体对它仍走原来的站内关键词检索，行为与接入前一致。
            if meta and not _ai_parse_authorized(meta):
                skipped_unauthorized.append(p.name)
                continue

        content_format = "text"
        if ext in NOTE_EXTS:
            text = _read_text(p)
        elif ext in DOC_EXTS:
            # 授权之后才谈云端：PDF 走 MinerU（需总闸开），其余走本地解析。
            # extract_document 内部已保证云端失败自动回落 pypdf / OCR。
            text, content_format = extract_document(p, allow_remote=_may_use_mineru(meta))
        elif ext in LEGACY_EXTS:
            # .doc / .ppt 是二进制老格式，纯 Python 解析不了；
            # 与其假装读到空内容，不如明确提示转存（每份文件只提示一次）
            if p.name not in _WARNED_LEGACY:
                _WARNED_LEGACY.add(p.name)
                log.warning("老格式 Office 文件无法解析，请转存为 docx/pptx 后再上传: %s", p.name)
            continue
        else:
            continue  # 封面图、视频等不进文本索引

        if not text.strip() or is_placeholder(text):
            continue

        docs.append(
            Document(
                page_content=text,
                metadata={
                    "source_type": "note",
                    "file_name": p.name,
                    "file_path": str(p),
                    "title": meta.get("title") or p.stem,
                    "resource_id": meta.get("resource_id"),
                    # markdown = MinerU 云端解析（有标题层级，切块按节走）；
                    # text = 本地 pypdf / docx / pptx 抽的纯文本
                    "content_format": content_format,
                },
            )
        )

    if skipped_unauthorized:
        # 只记一条汇总：一份未授权文件一行日志会把索引日志淹掉
        log.info(
            "发布者未授权 AI 解析，跳过 %d 份资料正文：%s%s",
            len(skipped_unauthorized),
            ", ".join(skipped_unauthorized[:5]),
            " …" if len(skipped_unauthorized) > 5 else "",
        )
    return docs
