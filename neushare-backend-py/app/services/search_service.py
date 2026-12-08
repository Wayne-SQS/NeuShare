"""V5/V6 结构化检索（从 master 的 Java 版移植到 Python 后端）。

设计前提：API 契约 100% 兼容。
  - 不传任何 V5 参数时，路由层继续走 resource_service.get_page，行为与 Java 版逐字段一致；
  - 只有带结构化筛选 / 关键词时才进本模块，因此不影响已有的 147/147 契约对拍。

字段口径与 master 的 ResourceVO / ResourceQuery 对齐：
  courseName / teacher / schoolYear / term / type / sortBy(relevance|hot|new)

全文检索降级链（对应 master ResourceServiceImpl 的 fulltext-enabled 开关）：
  ngram FULLTEXT 可用 -> MATCH ... AGAINST 并按相关度排序
  索引缺失 / 词太短 / 任何 SQL 异常 -> 退化为 LIKE，不报错、不伪造结果
"""
from __future__ import annotations

from typing import Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.services import resource_service as rs
from app.utils.paging import page_window

# ngram 默认 2 字切分，单字走全文索引没有意义
_MIN_FT_LEN = 2

# 只放行白名单字段，杜绝把用户输入拼进 SQL 标识符
_STRUCTURED = {
    "courseName": "r.course_name",
    "teacher": "r.teacher",
    "schoolYear": "r.school_year",
    "term": "r.term",
    "type": "r.type",
}


def has_structured(query: dict) -> bool:
    return any(query.get(k) not in (None, "") for k in _STRUCTURED) or bool(query.get("keyword"))


def _clean_keyword(keyword: Optional[str]) -> str:
    """布尔模式特殊字符会让 MATCH 语法报错，先剥掉再进全文索引。"""
    if not keyword:
        return ""
    return "".join(ch for ch in keyword.strip() if ch not in '+-@><()~*"&|')


def filter_summary(query: dict) -> Optional[str]:
    """写进 search_log 的筛选摘要，格式与 master 的 ResourceQuery.filterSummary 一致。"""
    parts = []
    if query.get("categoryId") not in (None, ""):
        parts.append(f"category={query['categoryId']}")
    for key in ("courseName", "teacher", "schoolYear", "term", "type"):
        if query.get(key) not in (None, ""):
            parts.append(f"{key}={query[key]}")
    return ",".join(parts) or None


async def _fulltext_available(db: AsyncSession) -> bool:
    """检查 ngram 全文索引是否已建立；查不到就走 LIKE，不让用户吃 500。"""
    try:
        row = (await db.execute(text(
            "SELECT COUNT(*) FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'resource' "
            "AND INDEX_NAME = 'ft_resource_search'"
        ))).scalar()
        return bool(row)
    except Exception:
        return False


async def log_search(db: AsyncSession, keyword: str, result_count: int,
                     filters: Optional[str], user_id: Optional[int]) -> None:
    """记录「用户搜了什么、搜到多少」。零命中高频词是补内容的依据。
    日志表缺失或写入失败都不影响搜索本身。"""
    try:
        await db.execute(text(
            "INSERT INTO search_log (user_id, keyword, result_count, filters) "
            "VALUES (:user_id, :keyword, :result_count, :filters)"
        ), {"user_id": user_id, "keyword": (keyword or "")[:100],
            "result_count": result_count, "filters": filters})
        await db.commit()
    except Exception:
        await db.rollback()


async def structured_page(db: AsyncSession, query: dict, page_num: int,
                          page_size: int, user_id: Optional[int] = None) -> tuple[list, int]:
    """带 V5 结构化条件的分页检索，返回 (records, total)。"""
    where = ["r.status = :status"]
    params: dict = {"status": query.get("status", 1)}
    if query.get("categoryId") not in (None, ""):
        where.append("r.category_id = :category_id")
        params["category_id"] = query["categoryId"]
    for key, col in _STRUCTURED.items():
        val = query.get(key)
        if val not in (None, ""):
            where.append(f"{col} = :{key}")
            params[key] = val

    keyword = (query.get("keyword") or "").strip()
    ft_kw = _clean_keyword(keyword)
    use_ft = False
    if keyword and len(ft_kw) >= _MIN_FT_LEN and settings.search_fulltext_enabled:
        use_ft = await _fulltext_available(db)
    if keyword and use_ft:
        where.append("MATCH(r.title, r.description, r.tags_text) AGAINST (:ft_kw IN NATURAL LANGUAGE MODE)")
        params["ft_kw"] = ft_kw
    elif keyword:
        where.append("(r.title LIKE CONCAT('%',:keyword,'%') OR r.description LIKE CONCAT('%',:keyword,'%') OR r.tags LIKE CONCAT('%',:keyword,'%'))")
        params["keyword"] = keyword

    sort_by = query.get("sortBy") or ("relevance" if keyword else "new")
    from_clause = rs._FROM
    window = page_window(page_num, page_size)

    def with_like(where_list, pms):
        """去掉全文条件、改走 LIKE 的条件与参数（全文不可用或零命中时兜底）。"""
        clause = ("(r.title LIKE CONCAT('%',:keyword,'%') OR r.description LIKE CONCAT('%',:keyword,'%') "
                  "OR r.tags LIKE CONCAT('%',:keyword,'%'))")
        pms = {k: v for k, v in pms.items() if k != "ft_kw"}
        pms["keyword"] = keyword
        return [w for w in where_list if "MATCH(" not in w] + [clause], pms

    async def fetch(cols_sql, order_sql, where_list, pms):
        where_str = " AND ".join(where_list)
        total_ = (await db.execute(text(f"SELECT COUNT(*) {from_clause} WHERE {where_str}"), pms)).scalar() or 0
        sql_ = f"SELECT {cols_sql} {from_clause} WHERE {where_str} ORDER BY {order_sql} LIMIT :size OFFSET :offset"
        rows_ = (await db.execute(text(sql_), {**pms, "size": window.size, "offset": window.offset})).mappings().all()
        return rows_, total_

    def order_for(with_ft: bool) -> str:
        if sort_by == "relevance" and with_ft:
            return "relevance DESC, r.create_time DESC, r.id ASC"
        if sort_by == "hot":
            # 检索路径的并列由 id 决定（实测同分 0 播放的 56/57/58 按 id 升序），
            # 与列表路径的 create_time 次序不同——两边 Java SQL 的执行计划本就不同。
            return "r.view_count DESC, r.like_count DESC, r.id ASC"
        return "r.create_time DESC, r.id ASC"

    cols = rs._SELECT_COLS
    if sort_by == "relevance" and use_ft:
        cols += ", MATCH(r.title, r.description, r.tags_text) AGAINST (:ft_kw IN NATURAL LANGUAGE MODE) AS relevance"
    used_like = False
    try:
        rows, total = await fetch(cols, order_for(use_ft), where, params)
    except Exception:
        # 全文索引存在但列/解析器异常时，退化为纯 LIKE，保证用户仍能搜到东西
        await db.rollback()
        used_like = True
        where, params = with_like(where, params)
        rows, total = await fetch(rs._SELECT_COLS, order_for(False), where, params)
    if use_ft and not used_like and total == 0 and keyword:
        # ngram 分词对部分短英文词漏召回（实测搜索 "Java" 命中 0，而 LIKE 能命中 11 条），
        # 零命中时退回 LIKE 再查一次，避免「库里明明有却搜不到」。
        await db.rollback()
        where, params = with_like(where, params)
        rows, total = await fetch(rs._SELECT_COLS, order_for(False), where, params)

    records = [rs.to_resource_vo(dict(r)) for r in rows]
    if keyword:
        await log_search(db, keyword, total, filter_summary(query), user_id)
    return records, total


async def filter_options(db: AsyncSession) -> dict:
    """只列已发布资源里真实出现过的课程与教师，绝不给空选项或编造候选。"""
    try:
        courses = (await db.execute(text(
            "SELECT DISTINCT course_name FROM resource "
            "WHERE status = 1 AND course_name IS NOT NULL AND course_name <> '' "
            "ORDER BY course_name"
        ))).scalars().all()
        teachers = (await db.execute(text(
            "SELECT DISTINCT teacher FROM resource "
            "WHERE status = 1 AND teacher IS NOT NULL AND teacher <> '' "
            "ORDER BY teacher"
        ))).scalars().all()
    except Exception:
        await db.rollback()
        return {"courses": [], "teachers": []}
    return {"courses": list(courses), "teachers": list(teachers)}


async def suggest(db: AsyncSession, keyword: str, limit: int = 10) -> list[str]:
    limit = max(1, min(int(limit or 10), 20))
    try:
        rows = (await db.execute(text(
            "SELECT DISTINCT title FROM resource "
            "WHERE status = 1 AND title LIKE CONCAT('%',:kw,'%') "
            "ORDER BY title LIMIT :lim"
        ), {"kw": keyword, "lim": limit})).scalars().all()
    except Exception:
        await db.rollback()
        return []
    return list(rows)
