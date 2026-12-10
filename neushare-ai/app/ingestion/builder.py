"""FAISS 索引：全量构建 / 启动自检 / **增量刷新**（2026-12 新增）。

以前只有 ``build_index()``（每次全量重建）：新资料审核通过后必须由管理员手动
``POST /ai/index/rebuild``，否则 RAG 检索不到。增量刷新解决了这个问题：

  - ``index_manifest.json`` 记录「每个来源文档 → 它切出来的 chunk 在 FAISS 里的 id + 内容签名」；
  - 刷新时重新读一遍笔记与已发布资源，只对「新增 / 内容变了 / 下架」的来源做
    ``delete(旧 id) + add_documents(新切片)``，其余切片原样保留；
  - 老索引没有 manifest、或增量过程中报错，都会安全回退到一次全量重建，
    宁可慢一点，也不能留下一个「索引与 manifest 对不上」的坏状态。

来源 key：``note:<文件名>`` / ``resource:<ID>``。签名用 sha256(切片文本 + 关键 metadata)，
内容没变就不重新向量化，省下 embedding 的开销。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path

from langchain_core.documents import Document

from app.config import settings
from app.ingestion import loader, resource_loader, splitter, vectorstore as vs_mod

log = logging.getLogger("builder")

MANIFEST_NAME = "index_manifest.json"
MANIFEST_VERSION = 1


def _manifest_path() -> Path:
    return Path(settings.vectorstore_dir, MANIFEST_NAME)


def _doc_key(doc: Document) -> str:
    md = doc.metadata or {}
    if md.get("source_type") == "resource" and md.get("resource_id"):
        return f"resource:{md['resource_id']}"
    if md.get("source_type") == "note" and md.get("file_name"):
        return f"note:{md['file_name']}"
    # 兜底：没有稳定 id 的文档用内容指纹当 key（内容一变就换 key，等于整组替换）
    digest = hashlib.sha256((doc.page_content or "").encode("utf-8")).hexdigest()[:16]
    return f"doc:{digest}"


def _signature(chunks: list[Document]) -> str:
    """把一组切片的内容与关键 metadata 压成一个指纹，变了才需要重新入库。"""
    h = hashlib.sha256()
    for c in chunks:
        md = c.metadata or {}
        h.update((c.page_content or "").encode("utf-8"))
        for key in ("title", "file_name", "resource_id", "category", "tags", "cover_url"):
            h.update(str(md.get(key) or "").encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()


def _read_manifest() -> dict | None:
    p = _manifest_path()
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 —— 坏文件按「没有 manifest」处理，触发全量重建
        log.warning("index manifest is unreadable, falling back to full rebuild")
        return None
    if not isinstance(data, dict) or not isinstance(data.get("entries"), dict):
        return None
    if data.get("version") != MANIFEST_VERSION:
        return None
    return data


def _write_manifest(manifest: dict) -> None:
    """原子写：先写 .tmp 再 replace，避免刷新中途崩溃留下半截 JSON。"""
    p = _manifest_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)


def _current_groups() -> tuple[list[Document], list[Document], dict[str, list[Document]]]:
    """读当前全量来源，按来源 key 分组切块（保证一个 key 对应一组 chunk）。"""
    notes = loader.load_notes()
    resources = resource_loader.load_resources()
    groups: dict[str, list[Document]] = {}
    for doc in notes + resources:
        groups.setdefault(_doc_key(doc), []).extend(splitter.split_documents([doc]))
    return notes, resources, groups


def build_index() -> tuple[int, int, int]:
    """全量重建索引，并同步写好 manifest（后面才能走增量）。

    返回 ``(笔记数, 资源数, 切片数)`` —— 旧契约不变，main.py / 启动自检都按这个解包。
    """
    notes, resources, groups = _current_groups()
    keys = sorted(groups)
    chunks = [c for key in keys for c in groups[key]]
    log.info("building index: notes=%d resources=%d chunks=%d", len(notes), len(resources), len(chunks))
    store = vs_mod.build_vectorstore(chunks)

    # 按分组顺序把 store 的文档 id 切回各组；拿不到完整 id 就不记账，
    # 下次 refresh 检测不到 manifest 会自动重建，绝不留一份对不上的假账本。
    ids = vs_mod.store_doc_ids(store)
    if len(ids) >= len(chunks):
        entries: dict[str, dict] = {}
        cursor = 0
        for key in keys:
            n = len(groups[key])
            entries[key] = {"signature": _signature(groups[key]), "ids": ids[cursor:cursor + n]}
            cursor += n
        _write_manifest({"version": MANIFEST_VERSION, "entries": entries})
    else:
        log.warning("cannot map FAISS ids to chunks; manifest not written")
        try:
            _manifest_path().unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass
    return len(notes), len(resources), len(chunks)


def index_exists() -> bool:
    return Path(settings.vectorstore_dir, "index.faiss").exists()


def ensure_index():
    """Build the index on startup if it does not exist yet."""
    if index_exists():
        return None
    log.info("vectorstore missing; building index on startup...")
    return build_index()


def refresh_index() -> dict:
    """增量刷新：只处理新增 / 变更 / 下架的来源；失败自动回退全量重建。

    返回统计 dict（mode / added / updated / removed / chunks_added / total_docs …），
    供 ``POST /ai/index/refresh`` 直接回给管理员。
    """
    if not index_exists():
        notes, resources, chunks = build_index()
        return {
            "mode": "rebuild_empty", "notes": notes, "resources": resources,
            "chunks": chunks, "added": 0, "updated": 0, "removed": 0,
            "chunks_added": chunks, "total_docs": 0,
        }

    manifest = _read_manifest()
    if manifest is None:
        # 老索引（升级前建的）没有账本，先重建一次把它记上
        notes, resources, chunks = build_index()
        return {
            "mode": "rebuild_no_manifest", "notes": notes, "resources": resources,
            "chunks": chunks, "added": 0, "updated": 0, "removed": 0,
            "chunks_added": chunks, "total_docs": 0,
        }

    # 读来源失败（MySQL 挂了 / uploads 不可读）时绝不能继续增量：
    # 空的「资源列表」会被误判成「全部下架」，从而删掉整批资源向量。
    # 宁可这一轮什么都不做，也不能让索引悄悄缺一块。
    try:
        _notes, _resources, groups = _current_groups()
    except Exception as exc:  # noqa: BLE001
        log.warning("读取来源失败，跳过本次增量刷新以免误删索引: %s", exc)
        return {
            "mode": "skipped", "reason": type(exc).__name__,
            "note": "数据库或上传目录不可用，索引未做任何改动",
            "added": 0, "updated": 0, "removed": 0,
            "chunks_added": 0, "total_docs": 0,
        }

    try:
        store = vs_mod.load_vectorstore()
        old: dict = manifest["entries"]

        to_delete: list[str] = []
        to_add: list[Document] = []
        # 每项：(key, 新签名, 在 to_add 里的起点, 切片数, 是否属于更新)
        ranges: list[tuple] = []
        for key, chunks in sorted(groups.items()):
            sig = _signature(chunks)
            prev = old.get(key)
            if prev and prev.get("signature") == sig and prev.get("ids"):
                continue  # 没变，一个向量都不用重算
            if prev and prev.get("ids"):
                to_delete.extend(prev["ids"])
            start = len(to_add)
            to_add.extend(chunks)
            ranges.append((key, sig, start, len(chunks), bool(prev)))

        removed_keys = set(old) - set(groups)
        for key in removed_keys:
            to_delete.extend(old[key].get("ids") or [])

        if to_delete:
            store.delete(to_delete)
        new_ids = list(store.add_documents(to_add)) if to_add else []
        if len(new_ids) < len(to_add):
            raise RuntimeError("FAISS.add_documents 返回的 id 数量不足")

        entries = {k: v for k, v in old.items() if k not in removed_keys}
        for key, sig, start, count, _is_update in ranges:
            entries[key] = {"signature": sig, "ids": new_ids[start:start + count]}
        vs_mod.save_current()
        _write_manifest({"version": MANIFEST_VERSION, "entries": entries})

        added = sum(1 for _k, _s, _st, _c, is_update in ranges if not is_update)
        updated = sum(1 for _k, _s, _st, _c, is_update in ranges if is_update)
        log.info("index refreshed: +%d ~%d -%d chunks=%d", added, updated, len(removed_keys), len(to_add))
        return {
            "mode": "incremental",
            "added": added,
            "updated": updated,
            "removed": len(removed_keys),
            "chunks_added": len(to_add),
            "total_docs": len(groups),
        }
    except Exception as exc:  # noqa: BLE001 —— 账本 / 索引可能已不一致，全量重建最安全
        log.exception("incremental refresh failed, falling back to full rebuild: %s", exc)
        notes, resources, chunks = build_index()
        return {
            "mode": "rebuild_fallback", "reason": type(exc).__name__,
            "notes": notes, "resources": resources, "chunks": chunks,
            "added": 0, "updated": 0, "removed": 0,
            "chunks_added": chunks, "total_docs": 0,
        }
