"""NeuShare AI Service — FastAPI entrypoint."""
import json
import logging
from contextlib import asynccontextmanager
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
from app.agent.graph import drop_thread, get_agent, thread_id_for
from app.memory import extract as memory_extract
from app.memory import store as memory_store
from app.schemas import (
    ChatRequest, ConversationCreate, MemoryCreate, MemoryUpdate, ResumeRequest, StudyFeedback,
)
from app.services.byok import resolve_user_keys
from app.utils import fmt_dt

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("starting neushare-ai on port %s", settings.ai_service_port)
    # checkpointer 必须先于任何请求初始化：AsyncSqliteSaver 的连接要建在事件循环内，
    # 否则无法在重启后恢复未决的 interrupt。
    from app.agent.checkpointer import close_checkpointer, init_checkpointer

    await init_checkpointer()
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

    # 外部 MCP 工具：必须异步预加载（get_agent 是同步的）。
    # 失败只降级成「没有 MCP 工具」，绝不影响服务启动。
    try:
        from app.agent import mcp_tools
        mcp_loaded = await mcp_tools.init()
        if mcp_loaded:
            log.info("MCP tools loaded: %s", [t.name for t in mcp_loaded])
        elif settings.mcp_enabled:
            log.warning("MCP_ENABLED=true 但没有加载到任何工具（检查 MCP_SERVERS）")
    except Exception as e:  # noqa: BLE001
        log.warning("MCP 初始化失败，本轮按无 MCP 工具启动: %s", e)

    yield
    await close_checkpointer()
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


def _recent_rows(db, cid: int, limit: int = 16) -> list[tuple[str, str]]:
    """该会话最近若干条 (role, content)，按旧→新返回。

    用途：checkpoint 线程为空（服务重启 / 换 worker）时回填图状态，
    让模型记得这段对话，而不是只看得到本轮问题。
    """
    rows = (
        db.query(AiMessage.role, AiMessage.content)
        .filter(AiMessage.conversation_id == cid)
        .order_by(AiMessage.id.desc())
        .limit(limit)
        .all()
    )
    return [(r[0], r[1]) for r in reversed(rows)]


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
                {"id": c.id, "title": c.title, "updated_at": fmt_dt(c.updated_at)}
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
                    "created_at": fmt_dt(m.created_at),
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


def _sse_line(event_type: str, payload, cid: int) -> str:
    """SSE 事件格式化（chat_stream 与 chat_resume 共用同一份契约）。"""
    if event_type == "token":
        return f"event: token\ndata: {json.dumps({'delta': payload}, ensure_ascii=False)}\n\n"
    if event_type == "reasoning":
        return f"event: reasoning\ndata: {json.dumps({'delta': payload}, ensure_ascii=False)}\n\n"
    if event_type == "stats":
        return f"event: stats\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
    if event_type == "sources":
        return f"event: sources\ndata: {json.dumps({'sources': payload}, ensure_ascii=False)}\n\n"
    if event_type == "resources":
        return f"event: resources\ndata: {json.dumps({'resources': payload}, ensure_ascii=False)}\n\n"
    if event_type == "web_sources":
        return f"event: web_sources\ndata: {json.dumps({'sources': payload}, ensure_ascii=False)}\n\n"
    if event_type in ("quiz", "study_plan", "outline"):
        # 学习卡片：事件名与 JSON 顶层字段同名，前端一行就能解析
        return (
            f"event: {event_type}\ndata: "
            f"{json.dumps({event_type: payload}, ensure_ascii=False)}\n\n"
        )
    if event_type == "suggestions":
        return (
            "event: suggestions\ndata: "
            f"{json.dumps({'suggestions': payload}, ensure_ascii=False)}\n\n"
        )
    if event_type == "notice":
        return f"event: notice\ndata: {json.dumps({'message': payload}, ensure_ascii=False)}\n\n"
    if event_type == "interrupt":
        return f"event: interrupt\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
    if event_type == "error":
        return f"event: error\ndata: {json.dumps({'message': payload}, ensure_ascii=False)}\n\n"
    if event_type == "done":
        pending = bool(payload.get("interrupted")) if isinstance(payload, dict) else False
        return (
            "event: done\ndata: "
            f"{json.dumps({'conversation_id': cid, 'pending': pending}, ensure_ascii=False)}\n\n"
        )
    return ""


def _save_assistant_message(cid: int, full: str, sources, resources) -> None:
    """落库本轮助手回复；中断未完成的一轮不落库（等 resume 的那一轮再存）。"""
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
    except Exception as e:  # noqa: BLE001
        log.exception("save assistant message failed: %s", e)
    finally:
        db.close()


def _sse_headers() -> dict:
    return {
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",
    }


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
        # 回填用历史：必须在写入本轮消息之前取，否则会把自己也算进历史
        seed_rows = _recent_rows(db, cid)
        db.add(AiMessage(conversation_id=cid, role="user", content=body.question))
        db.commit()
    finally:
        db.close()

    keys = await resolve_user_keys(user["userId"], authorization)

    full, sources, resources, web_sources, notice, stats = "", [], [], [], "", {}
    quiz, study_plan, outline, suggestions = None, None, None, []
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
        api_key=keys.deepseek,
        tavily_key=keys.tavily,
        seed_rows=seed_rows,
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
        elif etype == "quiz":
            quiz = payload
        elif etype == "study_plan":
            study_plan = payload
        elif etype == "outline":
            outline = payload
        elif etype == "suggestions":
            suggestions = payload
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
                                "stats": stats, "quiz": quiz,
                                "study_plan": study_plan, "outline": outline,
                                "suggestions": suggestions}}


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
        # 回填用历史：必须在写入本轮消息之前取
        seed_rows = _recent_rows(db, cid)
        db.add(AiMessage(conversation_id=cid, role="user", content=body.question))
        db.commit()
    finally:
        db.close()

    keys = await resolve_user_keys(user["userId"], authorization)

    async def event_gen():
        full, sources, resources = "", [], []
        pending = False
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
                api_key=keys.deepseek,
                tavily_key=keys.tavily,
                seed_rows=seed_rows,
            ):
                if etype == "token":
                    full += payload
                elif etype == "sources":
                    sources = payload
                elif etype == "resources":
                    resources = payload
                elif etype == "done":
                    pending = bool(payload.get("interrupted")) if isinstance(payload, dict) else False
                line = _sse_line(etype, payload, cid)
                if line:
                    yield line
        finally:
            if not pending:
                _save_assistant_message(cid, full, sources, resources)
                # 整轮结束：后台提取长期记忆（answer 为空时内部会跳过）
                memory_extract.schedule_extract(user["userId"], cid, body.question, full)

    return StreamingResponse(event_gen(), media_type="text/event-stream", headers=_sse_headers())


@app.post("/ai/chat/resume")
async def chat_resume(body: ResumeRequest, authorization: Optional[str] = Header(None)):
    """恢复一次挂起的中断（ask_user 提问 / 工具审批）。

    线程 id 只由「JWT 里的 userId + conversation_id」推导，不接受客户端传，
    否则就是一个越权读别人会话的入口。
    """
    user = _require_user(authorization)
    if not is_allowed(user["userId"]):
        return JSONResponse({"code": 429, "message": "提问过于频繁，请稍后再试", "data": None}, 429)

    db = SessionLocal()
    try:
        conv = _own_conversation(db, body.conversation_id, user["userId"])
        cid = conv.id
        turn = (
            db.query(AiMessage)
            .filter(AiMessage.conversation_id == cid, AiMessage.role == "user")
            .count()
        ) or 1
    finally:
        db.close()

    keys = await resolve_user_keys(user["userId"], authorization)
    thread_id = thread_id_for(user["userId"], cid)
    config = {"configurable": {"thread_id": thread_id}}

    # 探针 agent 只用来读挂起态：恢复时必须沿用本轮的 thinking / effort，
    # 否则等于在恢复途中换了模型配置。
    probe = get_agent(False, None, keys.deepseek, keys.tavily)
    if not await agent_stream.has_pending_interrupt(probe, config):
        return JSONResponse(
            {"code": 409, "message": "没有待处理的确认或提问", "data": None}, 409
        )
    try:
        snack = await probe.aget_state(config)
        values = (snack.values or {})
    except Exception:  # noqa: BLE001
        values = {}
    thinking = bool(values.get("thinking", False))
    effort = values.get("reasoning_effort") or None

    async def event_gen():
        full, sources, resources = "", [], []
        pending = False
        try:
            async for etype, payload in agent_stream.stream_resume(
                thread_id,
                body.response,
                thinking=thinking,
                reasoning_effort=effort,
                api_key=keys.deepseek,
                tavily_key=keys.tavily,
                turn=turn,
            ):
                if etype == "token":
                    full += payload
                elif etype == "sources":
                    sources = payload
                elif etype == "resources":
                    resources = payload
                elif etype == "done":
                    pending = bool(payload.get("interrupted")) if isinstance(payload, dict) else False
                line = _sse_line(etype, payload, cid)
                if line:
                    yield line
        finally:
            if not pending:
                _save_assistant_message(cid, full, sources, resources)

    return StreamingResponse(event_gen(), media_type="text/event-stream", headers=_sse_headers())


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


# ---------------- 学习自评（辅助学习闭环）----------------

@app.post("/ai/study/feedback")
def submit_study_feedback(body: StudyFeedback, authorization: Optional[str] = Header(None)):
    """把自测卡片的「会了 / 没会」写进当前用户的长期记忆。

    user_id 只从 JWT 取，category 固定为 progress；下一轮 system prompt 会自动召回，
    让模型优先照顾还没掌握的知识点。记忆功能关闭时不报错，只是不落库。
    """
    user = _require_user(authorization)
    if not settings.memory_enabled:
        return {"code": 0, "data": {"saved": False, "reason": "长期记忆功能已关闭"}}
    from app.agent.study import format_progress_memory

    content = format_progress_memory(body.topic, body.mastered, body.item_id)
    mid = memory_store.add_memory(
        user["userId"],
        "progress",
        content,
        source_conversation_id=body.conversation_id,
    )
    return {"code": 0, "data": {"saved": bool(mid), "memory_id": mid}}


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


@app.post("/ai/index/refresh")
def refresh_index(authorization: Optional[str] = Header(None)):
    """增量刷新 FAISS：只处理新增 / 变更 / 下架的资料，不再每次全量重建。

    老索引没有 manifest 时会自动做一次全量重建并记账；之后一律走增量。
    """
    user = _require_user(authorization)
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="无访问权限")
    try:
        return {"code": 0, "data": builder.refresh_index()}
    except Exception as e:  # noqa: BLE001
        log.exception("index refresh failed")
        return JSONResponse({"code": 500, "message": str(e), "data": None}, 500)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=settings.ai_service_port, reload=False)
