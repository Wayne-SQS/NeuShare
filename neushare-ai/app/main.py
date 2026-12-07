"""NeuShare AI Service — FastAPI entrypoint."""
import json
import logging
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Optional

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from app.config import settings
from app.auth.jwt import extract_user
from app.db.models import AiConversation, AiMessage
from app.db.session import SessionLocal
from app.middleware.ratelimit import is_allowed
from app.ingestion import builder
from app.agent import stream as agent_stream
from app.agent.graph import drop_thread, thread_id_for
from app.memory import extract as memory_extract
from app.memory import store as memory_store
from app.schemas import ChatRequest, ConversationCreate, MemoryCreate, MemoryUpdate

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("main")


def _fmt(dt: Optional[datetime]) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S") if dt else ""


@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("starting neushare-ai on port %s", settings.ai_service_port)
    try:
        result = builder.ensure_index()
        if result:
            log.info("index built on startup: notes=%d resources=%d chunks=%d", *result)
        # warmup embeddings + vectorstore so first request is fast
        from app.ingestion.vectorstore import load_vectorstore
        load_vectorstore()
        log.info("vectorstore warmed up")
    except Exception as e:  # noqa: BLE001
        log.exception("startup index warmup failed: %s", e)
    yield
    log.info("neushare-ai shutting down")


app = FastAPI(title="NeuShare AI Service", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    # 从 env 读（默认仍是本地 3000），部署到域名时不必改代码
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _require_user(authorization: Optional[str]) -> dict:
    user = extract_user(authorization)
    if not user:
        raise HTTPException(status_code=401, detail="未登录或登录已过期")
    return user


def _own_conversation(db, cid: int, user_id: int) -> AiConversation:
    conv = db.get(AiConversation, cid)
    if not conv or conv.user_id != user_id:
        raise HTTPException(status_code=404, detail="会话不存在")
    return conv


@app.get("/ai/health")
def health():
    """自检：联网状态、降级模式、索引状态；不返回任何密钥值。"""
    from app.agent.guardrails import health_payload
    return {"code": 0, "data": health_payload(builder.index_exists())}


# ---------------- conversations ----------------

@app.get("/ai/conversations")
def list_conversations(authorization: Optional[str] = Header(None)):
    user = _require_user(authorization)
    db = SessionLocal()
    try:
        rows = (
            db.query(AiConversation)
            .filter(AiConversation.user_id == user["userId"])
            .order_by(AiConversation.updated_at.desc())
            .limit(100)
            .all()
        )
        return {
            "code": 0,
            "data": [
                {"id": c.id, "title": c.title, "updated_at": _fmt(c.updated_at)}
                for c in rows
            ],
        }
    finally:
        db.close()


@app.post("/ai/conversations")
def create_conversation(body: ConversationCreate, authorization: Optional[str] = Header(None)):
    user = _require_user(authorization)
    db = SessionLocal()
    try:
        conv = AiConversation(user_id=user["userId"], title=body.title or "新对话")
        db.add(conv)
        db.commit()
        db.refresh(conv)
        return {"code": 0, "data": {"id": conv.id, "title": conv.title}}
    finally:
        db.close()


@app.get("/ai/conversations/{cid}/messages")
def list_messages(cid: int, authorization: Optional[str] = Header(None)):
    user = _require_user(authorization)
    db = SessionLocal()
    try:
        _own_conversation(db, cid, user["userId"])
        rows = (
            db.query(AiMessage)
            .filter(AiMessage.conversation_id == cid)
            .order_by(AiMessage.id.asc())
            .all()
        )
        return {
            "code": 0,
            "data": [
                {
                    "id": m.id,
                    "conversation_id": m.conversation_id,
                    "role": m.role,
                    "content": m.content,
                    "sources": m.sources,
                    "resources": m.resources,
                    "created_at": _fmt(m.created_at),
                }
                for m in rows
            ],
        }
    finally:
        db.close()


@app.delete("/ai/conversations/{cid}")
def delete_conversation(cid: int, authorization: Optional[str] = Header(None)):
    user = _require_user(authorization)
    db = SessionLocal()
    try:
        conv = _own_conversation(db, cid, user["userId"])
        # 级联删除：ai_message 没有外键约束，不显式删就会留下孤儿消息，
        # 越积越多还会让回收的 id 与旧消息撞上。
        db.query(AiMessage).filter(AiMessage.conversation_id == cid).delete(
            synchronize_session=False
        )
        db.delete(conv)
        db.commit()
        # 同步清掉 checkpoint 线程：会话删了，图状态也不该留
        drop_thread(user["userId"], cid)
        return {"code": 0, "data": True}
    finally:
        db.close()


# ---------------- chat ----------------

def _get_or_create_conversation(db, user_id: int, conversation_id: Optional[int], question: str) -> AiConversation:
    if conversation_id:
        conv = _own_conversation(db, conversation_id, user_id)
        if not conv.title or conv.title == "新对话":
            conv.title = question[:30] or "新对话"
            db.commit()
        return conv
    title = question[:30] or "新对话"
    conv = AiConversation(user_id=user_id, title=title)
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return conv


@app.post("/ai/chat")
async def chat(body: ChatRequest, authorization: Optional[str] = Header(None)):
    """Non-streaming chat for testing / fallback."""
    user = _require_user(authorization)
    if not is_allowed(user["userId"]):
        return JSONResponse({"code": 429, "message": "提问过于频繁，请稍后再试", "data": None}, 429)

    db = SessionLocal()
    try:
        conv = _get_or_create_conversation(db, user["userId"], body.conversation_id, body.question)
        cid = conv.id
        # 本轮序号：DB 里该会话已有的 user 消息数 + 1（历史内容由 checkpointer 恢复）
        turn = (
            db.query(AiMessage)
            .filter(AiMessage.conversation_id == cid, AiMessage.role == "user")
            .count()
            + 1
        )
        thread_id = thread_id_for(user["userId"], cid)
        # 跨会话长期记忆：每轮召回该用户的稳定偏好，注入 system prompt
        memory_text = memory_store.recall_text(user["userId"])
        db.add(AiMessage(conversation_id=cid, role="user", content=body.question))
        db.commit()
    finally:
        db.close()

    full, sources, resources, web_sources, notice, stats = "", [], [], [], "", {}
    async for etype, payload in agent_stream.stream_answer(
        body.question,
        None,
        body.resource_id,
        thinking=body.thinking,
        reasoning_effort=body.reasoning_effort,
        turn=turn,
        thread_id=thread_id,
        command=body.command,
        memory_text=memory_text,
    ):
        if etype == "token":
            full += payload
        elif etype == "sources":
            sources = payload
        elif etype == "resources":
            resources = payload
        elif etype == "web_sources":
            web_sources = payload
        elif etype == "notice":
            notice = payload
        elif etype == "stats":
            stats = payload
        elif etype == "error":
            return JSONResponse({"code": 500, "message": payload, "data": None}, 500)

    db = SessionLocal()
    try:
        db.add(
            AiMessage(
                conversation_id=cid,
                role="assistant",
                content=full,
                sources=json.dumps(sources, ensure_ascii=False) if sources else None,
                resources=json.dumps(resources, ensure_ascii=False) if resources else None,
            )
        )
        db.commit()
    finally:
        db.close()
    # 回答已落库，后台提取本轮值得长期记住的信息（不阻塞响应）
    memory_extract.schedule_extract(user["userId"], cid, body.question, full)
    return {"code": 0, "data": {"conversation_id": cid, "content": full,
                                "sources": sources, "resources": resources,
                                "web_sources": web_sources, "notice": notice,
                                "stats": stats}}


@app.post("/ai/chat/stream")
async def chat_stream(body: ChatRequest, authorization: Optional[str] = Header(None)):
    user = _require_user(authorization)
    if not is_allowed(user["userId"]):
        return JSONResponse({"code": 429, "message": "提问过于频繁，请稍后再试", "data": None}, 429)

    db = SessionLocal()
    try:
        conv = _get_or_create_conversation(db, user["userId"], body.conversation_id, body.question)
        cid = conv.id
        # 本轮序号 + 会话线程键：历史由 checkpointer 按 thread_id 恢复
        turn = (
            db.query(AiMessage)
            .filter(AiMessage.conversation_id == cid, AiMessage.role == "user")
            .count()
            + 1
        )
        thread_id = thread_id_for(user["userId"], cid)
        # 跨会话长期记忆：每轮召回该用户的稳定偏好，注入 system prompt
        memory_text = memory_store.recall_text(user["userId"])
        db.add(AiMessage(conversation_id=cid, role="user", content=body.question))
        db.commit()
    finally:
        db.close()

    async def event_gen():
        full, sources, resources = "", [], []
        try:
            async for etype, payload in agent_stream.stream_answer(
                body.question,
                None,
                body.resource_id,
                thinking=body.thinking,
                reasoning_effort=body.reasoning_effort,
                turn=turn,
                thread_id=thread_id,
                command=body.command,
                memory_text=memory_text,
            ):
                if etype == "token":
                    full += payload
                    yield f"event: token\ndata: {json.dumps({'delta': payload}, ensure_ascii=False)}\n\n"
                elif etype == "reasoning":
                    yield f"event: reasoning\ndata: {json.dumps({'delta': payload}, ensure_ascii=False)}\n\n"
                elif etype == "stats":
                    yield f"event: stats\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                elif etype == "sources":
                    sources = payload
                    yield f"event: sources\ndata: {json.dumps({'sources': payload}, ensure_ascii=False)}\n\n"
                elif etype == "resources":
                    resources = payload
                    yield f"event: resources\ndata: {json.dumps({'resources': payload}, ensure_ascii=False)}\n\n"
                elif etype == "web_sources":
                    yield f"event: web_sources\ndata: {json.dumps({'sources': payload}, ensure_ascii=False)}\n\n"
                elif etype == "notice":
                    yield f"event: notice\ndata: {json.dumps({'message': payload}, ensure_ascii=False)}\n\n"
                elif etype == "error":
                    yield f"event: error\ndata: {json.dumps({'message': payload}, ensure_ascii=False)}\n\n"
                elif etype == "done":
                    yield f"event: done\ndata: {json.dumps({'conversation_id': cid}, ensure_ascii=False)}\n\n"
        finally:
            db2 = SessionLocal()
            try:
                db2.add(
                    AiMessage(
                        conversation_id=cid,
                        role="assistant",
                        content=full,
                        sources=json.dumps(sources, ensure_ascii=False) if sources else None,
                        resources=json.dumps(resources, ensure_ascii=False) if resources else None,
                    )
                )
                db2.commit()
            except Exception as e:  # noqa: BLE001
                log.exception("save assistant message failed: %s", e)
            finally:
                db2.close()
            # 整轮结束：后台提取长期记忆（answer 为空时 schedule_extract 内部会跳过）
            memory_extract.schedule_extract(user["userId"], cid, body.question, full)

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


# ---------------- memory（跨会话长期记忆）----------------

@app.get("/ai/memory")
def list_memory(
    category: Optional[str] = None,
    keyword: Optional[str] = None,
    authorization: Optional[str] = Header(None),
):
    """列出当前用户的所有记忆，供设置页展示/编辑。"""
    user = _require_user(authorization)
    rows = memory_store.list_memories(
        user["userId"], category=category or None, keyword=keyword or None
    )
    return {"code": 0, "data": rows}


@app.post("/ai/memory")
def create_memory(body: MemoryCreate, authorization: Optional[str] = Header(None)):
    """手动新增一条记忆（用户在设置页自己写）。"""
    user = _require_user(authorization)
    mid = memory_store.add_memory(user["userId"], body.category, body.content)
    if not mid:
        return JSONResponse({"code": 400, "message": "内容不能为空", "data": None}, 400)
    return {"code": 0, "data": {"id": mid}}


@app.patch("/ai/memory/{memory_id}")
def patch_memory(
    memory_id: int, body: MemoryUpdate, authorization: Optional[str] = Header(None)
):
    """修改内容 / 分类 / 启用状态。"""
    user = _require_user(authorization)
    ok = memory_store.update_memory(
        user["userId"],
        memory_id,
        content=body.content,
        category=body.category,
        enabled=body.enabled,
    )
    if not ok:
        raise HTTPException(status_code=404, detail="记忆不存在或内容为空")
    return {"code": 0, "data": None}


@app.delete("/ai/memory/{memory_id}")
def remove_memory(memory_id: int, authorization: Optional[str] = Header(None)):
    user = _require_user(authorization)
    if not memory_store.delete_memory(user["userId"], memory_id):
        raise HTTPException(status_code=404, detail="记忆不存在")
    return {"code": 0, "data": None}


@app.delete("/ai/memory")
def clear_memory(authorization: Optional[str] = Header(None)):
    """一键清空当前用户的全部记忆。"""
    user = _require_user(authorization)
    n = memory_store.clear_memories(user["userId"])
    return {"code": 0, "data": {"deleted": n}}


# ---------------- admin ----------------

@app.post("/ai/index/rebuild")
def rebuild_index(authorization: Optional[str] = Header(None)):
    user = _require_user(authorization)
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="无访问权限")
    try:
        notes, resources, chunks = builder.build_index()
        return {"code": 0, "data": {"notes": notes, "resources": resources, "chunks": chunks}}
    except Exception as e:  # noqa: BLE001
        log.exception("rebuild failed")
        return JSONResponse({"code": 500, "message": str(e), "data": None}, 500)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=settings.ai_service_port, reload=False)
