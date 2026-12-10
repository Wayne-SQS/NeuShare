"""Embeddings + FAISS vector store (build / load / search / incremental update).

检索层约定（2026-12）：
  - ``similarity_search`` 保留旧签名，行为不变（供旧代码 / 外部脚本调用）；
  - ``search_scored`` 是新入口：返回 (Document, distance)，做过滤、去重、排序，
    让 tools.py 能给出引用编号与「相关度低」的判断；
  - ``store_doc_ids`` / ``save_current`` 供 builder.py 的增量索引记账使用。

Windows + 中文路径的坑（2026-12 定位）
--------------------------------------
FAISS 的 C++ 文件 IO 用 ``fopen`` 打开路径，**不接受含非 ASCII 字符的绝对路径**：
项目放在 ``E:\\桌面\\个人-求职升学\\...`` 时，``read_index`` / ``write_index`` 会直接报
``No such file or directory``（文件明明存在）。相对路径没这个问题 —— 传给 fopen 的
字符串本身是 ASCII，实际解析交给进程 cwd。所以 ``_faiss_dir()`` 会优先给相对路径。
短路径（8.3）不能指望：``fsutil 8dot3name`` 关掉后 ``GetShortPathNameW`` 原样返回。
"""
import logging
import os
from pathlib import Path

from app.config import settings

log = logging.getLogger("vectorstore")

_embeddings = None
_store = None
_ascii_path_warned = False


def _faiss_dir() -> str:
    """给 FAISS 用的目录字符串：中文绝对路径在 Windows 上会让 fopen 失败。

    - 非 Windows 或路径本来就是 ASCII → 原样用绝对路径（Docker 里是 /app/vectorstore）；
    - 否则退化成「相对当前工作目录」的写法（相对段是 ASCII 就能用）。
    """
    global _ascii_path_warned
    path = Path(settings.vectorstore_dir).resolve()
    text = str(path)
    if os.name != "nt" or text.isascii():
        return text
    try:
        rel = str(path.relative_to(Path.cwd().resolve()))
    except ValueError:
        log.warning(
            "向量库路径含中文且不在当前工作目录下，FAISS 可能无法读写: %s", text
        )
        return text
    if not rel.isascii():
        return text
    if not _ascii_path_warned:
        _ascii_path_warned = True
        log.info("向量库路径含中文，FAISS 改用相对路径读写: %s", rel)
    return rel


def _device() -> str:
    try:
        import torch
        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"


def get_embeddings():
    global _embeddings
    if _embeddings is not None:
        return _embeddings
    if settings.embedding_provider == "zhipu" and settings.zhipu_api_key:
        from langchain_openai import OpenAIEmbeddings
        _embeddings = OpenAIEmbeddings(
            model=settings.zhipu_embedding_model,
            api_key=settings.zhipu_api_key,
            base_url="https://open.bigmodel.cn/api/paas/v4/",
        )
    else:
        from langchain_community.embeddings import HuggingFaceEmbeddings
        _embeddings = HuggingFaceEmbeddings(
            model_name=settings.embedding_model_name,
            model_kwargs={"device": _device()},
            encode_kwargs={"normalize_embeddings": True},
        )
    return _embeddings


def build_vectorstore(docs):
    global _store
    from langchain_community.vectorstores import FAISS
    store = FAISS.from_documents(docs, get_embeddings())
    Path(settings.vectorstore_dir).mkdir(parents=True, exist_ok=True)
    # 用 _faiss_dir()：FAISS 自己 fopen 路径，中文绝对路径在 Windows 上会失败
    store.save_local(_faiss_dir())
    _store = store
    return store


def load_vectorstore():
    global _store
    if _store is not None:
        return _store
    from langchain_community.vectorstores import FAISS
    _store = FAISS.load_local(
        _faiss_dir(), get_embeddings(), allow_dangerous_deserialization=True
    )
    return _store


def store_doc_ids(store) -> list[str]:
    """按索引顺序列出 store 里的文档 id（FAISS 的公开属性）。

    全量重建后 builder 要用它写 manifest，后续才能按 id 删除单个资料的旧切片。
    取不到时返回空列表，调用方会退回全量重建，不会因此崩掉。
    """
    mapping = getattr(store, "index_to_docstore_id", None) or {}
    try:
        return [mapping[i] for i in sorted(mapping)]
    except Exception:  # noqa: BLE001
        return []


def save_current() -> None:
    """把内存中的 store 落盘（增量 add/delete 之后调用）。"""
    store = load_vectorstore()
    Path(settings.vectorstore_dir).mkdir(parents=True, exist_ok=True)
    store.save_local(_faiss_dir())


def _dedupe_key(doc) -> tuple:
    md = doc.metadata or {}
    return (
        md.get("source_type") or "",
        md.get("file_name") or md.get("title") or "",
        (doc.page_content or "")[:80],
    )


def search_scored(
    query: str,
    k: int = 4,
    source_type: str | None = None,
    resource_id: int | None = None,
) -> list[tuple]:
    """带距离的检索：返回 [(Document, distance)]，distance 越小越相关。

    - ``source_type``：note / resource 过滤；
    - ``resource_id``：**优先排序**而非硬过滤。笔记 metadata 常常不带 resource_id，
      若硬过滤会把结果清空；这里只把命中的片段排到最前面；
    - 相同来源 + 相同片段前缀只保留一条，避免切块重叠刷屏。
    """
    store = load_vectorstore()
    k = max(1, int(k or 4))
    fetch_k = max(k * 5, 20)
    try:
        pairs = list(store.similarity_search_with_score(query, k=fetch_k))
    except Exception:  # noqa: BLE001 —— 某些实现不支持带分数检索，退化成普通检索
        pairs = [(d, -1.0) for d in store.similarity_search(query, k=fetch_k)]

    if source_type:
        pairs = [p for p in pairs if (p[0].metadata or {}).get("source_type") == source_type]

    # 当前资料优先：命中 resource_id 的片段排前面，再按距离排序
    if resource_id:
        rid = str(resource_id)
        def sort_key(pair):
            doc, score = pair
            hit = str((doc.metadata or {}).get("resource_id") or "") == rid
            return (0 if hit else 1, score if score is not None and score >= 0 else 999.0)
        pairs = sorted(pairs, key=sort_key)
    else:
        pairs = sorted(pairs, key=lambda pair: pair[1] if pair[1] is not None else 999.0)

    result: list[tuple] = []
    seen: set[tuple] = set()
    for doc, score in pairs:
        key = _dedupe_key(doc)
        if key in seen:
            continue
        seen.add(key)
        result.append((doc, score))
        if len(result) >= k:
            break
    return result


def similarity_search(query: str, k: int = 4, source_type: str | None = None):
    """旧签名兼容层：只返回 Document 列表。"""
    return [doc for doc, _score in search_scored(query, k=k, source_type=source_type)]
