"""跨会话长期记忆的存取层（MySQL 为唯一真相源）。

为什么不用 LangGraph 的 InMemoryStore：
  - InMemoryStore 是内存态，进程重启即丢，不满足「跨会话」；
  - 记忆必须能被用户在设置页编辑 / 删除，需要 SQL 的按行更新能力。

课程里的语义（namespace + key → value）在这里等价映射为：
  namespace ("neushare", "user", user_id) → 行上的 user_id
  key       "learning_preferences"        → 行上的 category
  value     {...}                         → 行上的 content

召回走 recall_text()：每轮把启用的记忆拼成一段文本，注入 system prompt。
"""
from __future__ import annotations

from sqlalchemy import or_

from app.config import settings
from app.db.models import AiUserMemory
from app.db.session import SessionLocal

CATEGORIES = ("goal", "preference", "progress", "fact")

CATEGORY_LABELS = {
    "goal": "学习目标",
    "preference": "偏好习惯",
    "progress": "学习进度",
    "fact": "基本信息",
}

# 每轮注入 system prompt 的记忆条数上限：太多会挤占上下文，太少记不住
RECALL_LIMIT = 8
# 单条记忆长度上限（DB 列也是 500）
MAX_CONTENT_LEN = 500


def _norm(content: str) -> str:
    return (content or "").strip()


def _fmt(dt) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S") if dt else ""


def list_memories(user_id, *, category=None, keyword=None, enabled_only=False, limit=200):
    """列出某用户的记忆（设置页用）。"""
    db = SessionLocal()
    try:
        q = db.query(AiUserMemory).filter(AiUserMemory.user_id == user_id)
        if category:
            q = q.filter(AiUserMemory.category == category)
        if enabled_only:
            q = q.filter(AiUserMemory.enabled == 1)
        if keyword:
            q = q.filter(or_(AiUserMemory.content.like(f"%{keyword}%")))
        rows = (
            q.order_by(AiUserMemory.updated_at.desc(), AiUserMemory.id.desc())
            .limit(limit)
            .all()
        )
        return [
            {
                "id": r.id,
                "category": r.category,
                "category_label": CATEGORY_LABELS.get(r.category, r.category),
                "content": r.content,
                "enabled": bool(r.enabled),
                "source_conversation_id": r.source_conversation_id,
                "created_at": _fmt(r.created_at),
                "updated_at": _fmt(r.updated_at),
            }
            for r in rows
        ]
    finally:
        db.close()


def recall_text(user_id, limit=None) -> str:
    """给 system prompt 用的记忆文本；没有启用中的记忆时返回空串。"""
    if not user_id:
        return ""
    if not settings.memory_enabled:
        return ""
    limit = limit or settings.memory_recall_limit
    rows = list_memories(user_id, enabled_only=True, limit=limit)
    if not rows:
        return ""
    return "\n".join(
        f"- [{CATEGORY_LABELS.get(r['category'], r['category'])}] {r['content']}"
        for r in rows
    )


def add_memory(user_id, category, content, *, source_conversation_id=None, enabled=1):
    """新增一条记忆；重复（同 user+category+content）直接返回已有 id。"""
    content = _norm(content)[:MAX_CONTENT_LEN]
    if not content:
        return None
    if category not in CATEGORIES:
        category = "fact"
    db = SessionLocal()
    try:
        row = (
            db.query(AiUserMemory)
            .filter(
                AiUserMemory.user_id == user_id,
                AiUserMemory.category == category,
                AiUserMemory.content == content,
            )
            .first()
        )
        if row:
            return row.id
        row = AiUserMemory(
            user_id=user_id,
            category=category,
            content=content,
            source_conversation_id=source_conversation_id,
            enabled=enabled,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row.id
    finally:
        db.close()


def update_memory(user_id, memory_id, *, content=None, category=None, enabled=None) -> bool:
    db = SessionLocal()
    try:
        row = (
            db.query(AiUserMemory)
            .filter(AiUserMemory.id == memory_id, AiUserMemory.user_id == user_id)
            .first()
        )
        if not row:
            return False
        if content is not None:
            content = _norm(content)[:MAX_CONTENT_LEN]
            if not content:
                return False
            row.content = content
        if category is not None and category in CATEGORIES:
            row.category = category
        if enabled is not None:
            row.enabled = 1 if enabled else 0
        db.commit()
        return True
    finally:
        db.close()


def delete_memory(user_id, memory_id) -> bool:
    db = SessionLocal()
    try:
        row = (
            db.query(AiUserMemory)
            .filter(AiUserMemory.id == memory_id, AiUserMemory.user_id == user_id)
            .first()
        )
        if not row:
            return False
        db.delete(row)
        db.commit()
        return True
    finally:
        db.close()


def clear_memories(user_id) -> int:
    db = SessionLocal()
    try:
        n = db.query(AiUserMemory).filter(AiUserMemory.user_id == user_id).delete()
        db.commit()
        return int(n or 0)
    finally:
        db.close()
