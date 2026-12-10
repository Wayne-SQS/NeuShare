"""站内检索工具：学习笔记（FAISS）+ 平台资源（主后端 / FAISS 兜底）。

2026-12 的检索增强（保持旧契约不变，只做加法）：
  - 每条笔记带 ``ref`` 引用编号（1、2、3…），模型正文写 [1] 就能和界面的来源卡片对上；
  - 带 ``score`` / ``relevance``，相关度偏低或查不到时返回 ``coverage`` + ``hint``，
    让模型如实说明「站内没有相关笔记」，而不是拿通用知识冒充站内资料；
  - 结果按 (来源, 片段前缀) 去重，避免同一段笔记被切块后重复占满上下文；
  - 支持 ``resource_id`` 优先排序：用户正在看某份资料时，相关片段排在前面（**不是硬过滤**，
    因为笔记 metadata 不一定带 resource_id，硬过滤会把结果清空）。

study_tools.py 复用本文件的 ``collect_note_dicts`` / ``collect_resource_dicts``，
保证「问答、出题、计划、大纲」看到的是同一份资料，不会各查各的。
"""
from __future__ import annotations

import json
import httpx

from langchain_core.tools import tool

from app.config import settings
from app.ingestion.vectorstore import search_scored


def _text(value) -> str:
    return "" if value is None else str(value).strip()


def _clamp_k(value, default: int, low: int = 1, high: int = 10) -> int:
    try:
        return max(low, min(int(value or default), high))
    except (TypeError, ValueError):
        return default


def collect_note_dicts(query: str, k: int = 4, resource_id: int | None = None) -> list[dict]:
    """检索站内笔记，返回「字典列表」；这是所有学习工具共用的资料入口。

    返回项：ref / title / file_name / resource_id / snippet / score / relevance。
    """
    q = _text(query)
    if not q:
        return []
    k = _clamp_k(k, 4)
    # 多取一些候选再去重：切块后的笔记经常有重叠片段
    pairs = search_scored(q, k=k * 4, source_type="note", resource_id=resource_id)

    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for doc, score in pairs:
        md = doc.metadata or {}
        snippet = _text(doc.page_content)
        if not snippet:
            continue
        dedupe_key = (
            _text(md.get("file_name")) or _text(md.get("title")),
            snippet[:80],
        )
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        try:
            distance = round(float(score), 4)
        except (TypeError, ValueError):
            distance = -1.0
        out.append({
            "ref": len(out) + 1,
            "title": _text(md.get("title")) or _text(md.get("file_name")) or "学习笔记",
            "file_name": _text(md.get("file_name")),
            "resource_id": md.get("resource_id"),
            "snippet": snippet[:400],
            "score": distance,
            "relevance": (
                "unknown" if distance < 0
                else ("low" if distance > settings.retrieval_low_confidence_distance else "ok")
            ),
        })
        if len(out) >= k:
            break
    return out


@tool
def retrieve_notes(query: str, k: int = 4, resource_id: int | None = None) -> str:
    """从学习笔记知识库检索与问题最相关的片段，用于基于资料作答。

    参数：query=用户问题；k=返回条数(1-10)；resource_id=用户正在查看的资料 ID（可选，优先排序用）。
    返回 notes[].ref 是引用编号，正文引用站内内容时写 [1]、[2]，与界面来源卡片一一对应；
    coverage=empty 表示站内没有相关笔记，必须如实说明，不要编造资料，也不要用通用知识冒充站内内容。
    """
    notes = collect_note_dicts(query, k=k, resource_id=resource_id)
    if not notes:
        coverage = "empty"
        hint = "站内没有检索到相关笔记。请如实告知用户「平台暂未收录」，不要用通用知识冒充站内资料。"
    elif all(n["relevance"] == "low" for n in notes):
        coverage = "low"
        hint = "检索到的片段相关度偏低，引用时请标明不确定，并可建议用户换个关键词。"
    else:
        coverage = "ok"
        hint = "引用站内片段时写 [编号]，编号必须与 notes[].ref 对应。"
    return json.dumps(
        {
            "notes": notes,
            "coverage": coverage,
            "hint": hint,
            "summary": f"检索到 {len(notes)} 条相关笔记片段（coverage={coverage}）",
        },
        ensure_ascii=False,
    )


def collect_resource_dicts(keyword: str, limit: int = 5) -> list[dict]:
    """搜索平台资源：先打主后端实时搜索，失败再退回 FAISS 里的资源元数据。"""
    q = _text(keyword)
    if not q:
        return []
    limit = _clamp_k(limit, 5)
    resources: list[dict] = []
    try:
        # trust_env=False：绕开本机常驻代理（Clash 没起时会把本地请求打断）
        r = httpx.get(
            f"{settings.backend_url}/api/resource/search",
            params={"keyword": q, "pageSize": limit, "pageNum": 1},
            timeout=3.0,
            trust_env=False,
        )
        if r.status_code == 200:
            payload = (r.json() or {}).get("data")
            items = []
            if isinstance(payload, dict):
                items = payload.get("list") or payload.get("records") or []
            elif isinstance(payload, list):
                items = payload
            for it in items[:limit]:
                if not isinstance(it, dict):
                    continue
                resources.append({
                    "resource_id": it.get("id"),
                    "title": _text(it.get("title")),
                    "cover_url": _text(it.get("coverUrl") or it.get("cover_url")),
                    "category": _text(
                        it.get("categoryName") or it.get("category_name") or it.get("type")
                    ),
                    "source": _text(it.get("source")),
                })
    except Exception:  # noqa: BLE001 —— 主后端不可用时静默降级到向量库
        resources = []

    if not resources:
        pairs = search_scored(q, k=limit, source_type="resource")
        for doc, _score in pairs:
            md = doc.metadata or {}
            resources.append({
                "resource_id": md.get("resource_id"),
                "title": _text(md.get("title")),
                "cover_url": _text(md.get("cover_url")),
                "category": _text(md.get("category")),
                "source": _text(md.get("source")),
            })

    seen: set = set()
    uniq: list[dict] = []
    for item in resources:
        rid = item.get("resource_id")
        if rid and rid not in seen:
            seen.add(rid)
            uniq.append(item)
    return uniq


@tool
def search_resources(keyword: str, limit: int = 5) -> str:
    """在 NeuShare 平台搜索相关学习资源，用于推荐给用户。参数 keyword 为搜索关键词。"""
    uniq = collect_resource_dicts(keyword, limit=limit)
    return json.dumps(
        {"resources": uniq, "summary": f"找到 {len(uniq)} 个相关资源"},
        ensure_ascii=False,
    )
