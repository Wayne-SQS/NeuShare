"""Stream the agent answer as (event_type, payload) tuples.

事件契约（SSE）：
  token      正文增量
  reasoning  思考模式下的 CoT 增量（DeepSeek thinking 的 reasoning_content）
  sources    站内笔记来源
  resources  站内资源推荐
  web_sources 联网网页来源
  notice     降级提示（unavailable / mock）
  stats      运行时状态：轮次、上下文条数/估算 token、本次真实 token 用量
  error      异常
  done       结束

会话模型（2026-11 重构）：
  每个 conversation 对应一条 LangGraph checkpoint 线程（thread_id = u{userId}:c{cid}）。
  agent 只接收本轮新消息，历史由 checkpointer 自动恢复；新建会话拿到新的 thread_id，
  上下文从零开始。上下文增长由 _trim_thread 按条数裁剪，而不是靠每次请求重建消息列表。
  没有 thread_id 时（单测 / 兼容调用）退回「调用方传历史」的旧模式。
"""
from __future__ import annotations

import asyncio
import json
import re

from langchain_core.messages import AIMessage, RemoveMessage, ToolMessage

from app.agent.study import build_suggestions
from app.agent.graph import get_agent
from app.agent.history import seed_thread
from app.agent.middleware.resilience import mark_tokens_emitted, reset_tokens_emitted

# 兼容模式（无 thread_id）的历史窗口
HISTORY_WINDOW = 8
# checkpoint 线程的上下文上限：超过就删最旧的，只保留最近 KEEP_AFTER_TRIM 条
MAX_STATE_MESSAGES = 16
KEEP_AFTER_TRIM = 8

_CN_RE = re.compile(r"[\u4e00-\u9fff]")

# 语义快捷指令对模型侧的约束：指令本身不进消息历史，只拼接在本轮用户消息里
COMMAND_HINTS = {
    "web": (
        "\n\n[本轮指令] 必须调用 web_search 联网检索后再回答；"
        "如果联网不可用，如实说明，不要用平台资料冒充联网结果。"
    ),
    "platform": (
        "\n\n[本轮指令] 只用 retrieve_notes / search_resources 检索平台资料作答，"
        "禁止调用 web_search。"
    ),
    "quiz": (
        "\n\n[本轮指令] 必须调用 generate_quiz，基于站内笔记出一套自测题；"
        "站内没有资料时如实说明，绝不自行编题。禁止调用 web_search。"
        "题目由界面卡片展示，正文只写一句引导。"
    ),
    "plan": (
        "\n\n[本轮指令] 必须调用 make_study_plan 生成按天推进的学习计划；"
        "用户给了天数（如「14 天」「两周」）就按该天数传 days 参数，没给就用 7。"
        "计划里只引用工具真实返回的站内资源，没有就明说暂无配套资料。"
        "正文只点明重点，不要复述整张计划。"
    ),
    "outline": (
        "\n\n[本轮指令] 必须调用 build_outline 把站内笔记整理成知识大纲；"
        "站内没有资料时如实说明，不凭印象补写知识点。禁止调用 web_search。"
    ),
    "explain": (
        "\n\n[本轮指令] 用费曼式分层讲解：先给一句直觉类比，再给准确定义，"
        "再给一个具体例子，最后列 1-2 个易错点。优先用 retrieve_notes 找站内依据；"
        "找不到就明确说明「以下是通用解释，平台暂未收录」，不要冒充站内资料。"
    ),
}


def estimate_tokens(text: str) -> int:
    """粗略 token 估算，只用于前端展示的「上下文规模」，不作为计费依据。

    中文按 1 字 ≈ 0.6 token，其他字符按 4 字符 ≈ 1 token；
    DeepSeek 实际分词与 OpenAI 不同，这里只要量级对即可。
    """
    if not text:
        return 0
    cn = len(_CN_RE.findall(text))
    other = len(text) - cn
    return int(cn * 0.6 + other / 4)


def _usage_from_message(msg: AIMessage) -> tuple[int, int]:
    """从流式消息里读 token 用量；不同版本字段位置不一致，逐层兜底。"""
    usage = getattr(msg, "usage_metadata", None) or {}
    if isinstance(usage, dict) and usage:
        return (
            int(usage.get("input_tokens") or 0),
            int(usage.get("output_tokens") or 0),
        )
    meta = getattr(msg, "response_metadata", None) or {}
    token_usage = meta.get("token_usage") or meta.get("usage") or {}
    if isinstance(token_usage, dict):
        return (
            int(token_usage.get("prompt_tokens") or 0),
            int(token_usage.get("completion_tokens") or 0),
        )
    return 0, 0


def _message_text(msg) -> str:
    content = getattr(msg, "content", "")
    if isinstance(content, list):
        return "".join(
            part.get("text", "") for part in content if isinstance(part, dict)
        )
    return content or ""


def _stats_payload(
    *,
    turn: int,
    context_messages: int,
    context_tokens_est: int,
    input_tokens: int,
    output_tokens: int,
    thinking: bool,
    reasoning_effort: str | None,
    phase: str,
) -> dict:
    return {
        "phase": phase,  # start | end
        "turn": turn,
        "context_messages": context_messages,
        "context_tokens_est": context_tokens_est,
        "history_window": HISTORY_WINDOW,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens,
        "thinking": thinking,
        "reasoning_effort": reasoning_effort or "",
    }


async def _thread_messages(agent, config) -> list:
    """读 checkpoint 线程里已有的消息（线程不存在时返回空列表）。

    用 ``aget_state``：部署用 AsyncSqliteSaver，同步 API 会抛错。
    """
    try:
        snap = await agent.aget_state(config)
        return list((snap.values or {}).get("messages") or [])
    except Exception:  # noqa: BLE001
        return []


# 归纳压缩的摘要口径：先归纳、后删除；六类信息一条都不许丢。
SUMMARY_PROMPT = """你是 NeuShare 校园学习助手的上下文压缩器。下面是一段即将从对话里移出的旧消息，
请把它们**归纳**成一段可继续使用的摘要（是归纳，不是简单复述）。

严格要求：
- 只保留消息里真实出现过的信息，不许补充、推测或编造资源标题、链接、分数线、考试时间。
- 必须保留这六类内容，一条都不许丢：
  1) 本次对话的任务目标（用户从头到尾想做成什么）；
  2) 已产出的关键信息：资源 #ID、文件/链接、具体数据，URL 与 ID 原样照抄；
  3) 用户后来提出的新要求或纠正（以最新口径为准）；
  4) 已确认的事实及来源，区分「站内资料」与「联网网页」；
  5) 调用过的工具与结论；
  6) 尚未解决的问题。
- 如果提供了「已有摘要」，把它和新增消息合并成一段，不要丢掉旧摘要里的信息。
- 输出 300-500 字，纯文本，不要加标题或前后缀。

已有摘要：
{existing_summary}

需要归纳的消息：
{messages}
"""


def _format_messages_for_summary(messages: list) -> str:
    lines = []
    for m in messages:
        text = _message_text(m)
        if text:
            role = getattr(m, "type", "unknown")
            lines.append(f"[{role}] {text[:1500]}")
    return "\n".join(lines)


async def _summarize(messages: list, existing_summary: str, api_key: str = "") -> str:
    """把旧消息交给模型归纳。失败时抛异常，由调用方决定不做删除。"""
    from app.agent.llm import get_llm  # 延迟导入，避免与 graph 的循环依赖

    if not messages:
        return existing_summary or ""
    llm = get_llm(thinking=False, reasoning_effort="low", api_key=api_key or None)
    prompt = SUMMARY_PROMPT.format(
        existing_summary=existing_summary or "（无）",
        messages=_format_messages_for_summary(messages),
    )
    res = await llm.ainvoke([{"role": "user", "content": prompt}])
    return _message_text(res).strip()[:1200]


async def _compact_thread(
    agent, config, existing_summary: str = "", force: bool = False, api_key: str = ""
) -> tuple[str, bool]:
    """超限时先归纳、再删除；**绝不硬截断**。

    force=True 时即使没超限也压缩（对应前端 /压缩 指令）。
    返回 (新摘要, 是否发生压缩)。摘要生成失败时保持原样：
    宁可上下文继续增长，也不删掉没有归纳过的消息。
    """
    msgs = await _thread_messages(agent, config)
    if len(msgs) <= KEEP_AFTER_TRIM:
        return existing_summary, False
    if not force and len(msgs) <= MAX_STATE_MESSAGES:
        return existing_summary, False

    old = msgs[:-KEEP_AFTER_TRIM]
    summary = await _summarize(old, existing_summary, api_key=api_key)
    removals = [
        RemoveMessage(id=m.id) for m in old if getattr(m, "id", None)
    ]
    if not removals:
        return existing_summary, False
    # 摘要与删除必须原子地一起写入：不允许出现「删了但摘要没写」的中间态
    await agent.aupdate_state(config, {"messages": removals, "summary": summary})
    return summary, True

def _interrupt_payload(raw) -> dict:
    """把 LangGraph 的 Interrupt 对象转成前端可渲染的 dict。"""
    item = raw[0] if isinstance(raw, (list, tuple)) and raw else raw
    value = getattr(item, "value", item)
    if isinstance(value, dict):
        return value
    return {"kind": "unknown", "payload": value}


def _last_ai_text(messages) -> str:
    for msg in reversed(messages or []):
        if isinstance(msg, AIMessage):
            text = _message_text(msg)
            if text.strip():
                return text
    return ""


def _last_user_text(messages) -> str:
    """恢复中断时从图状态里找本轮原始问题，用来生成追问建议。"""
    for msg in reversed(messages or []):
        if getattr(msg, "type", "") == "human":
            text = _message_text(msg)
            if text.strip():
                return text[:200]
    return ""


async def _graph_events(
    agent,
    graph_input,
    config,
    *,
    turn: int,
    thinking: bool,
    reasoning_effort: str | None,
    context_messages: int,
    context_tokens_est: int,
    summary: str = "",
    compacted: bool = False,
    question: str = "",
):
    """跑一次图，按事件契约吐 (event_type, payload)。

    stream_answer 与 stream_resume 共用这一段：两者只有「图输入」不同
    （新消息 dict vs ``Command(resume=...)``），事件处理必须完全一致。
    """
    collected = {
        "content": "",
        "sources": [],
        "resources": [],
        "web_sources": [],
        # 学习卡片：工具结果经 SSE 单独渲染，正文不重复
        "quiz": None,
        "study_plan": None,
        "outline": None,
        "interrupted": False,
    }
    seen_note, seen_res, seen_web = set(), set(), set()
    input_tokens = output_tokens = 0
    reasoning_chars = 0
    final_state: dict = {}
    interrupted: dict | None = None
    errored = False

    reset_tokens_emitted()

    try:
        # 三个流模式：
        #   messages —— 逐 token / 工具事件（打字机）
        #   values   —— 每一步的完整图状态（读 turn/summary/guard）
        #   updates  —— 中断事件（__interrupt__）只有这个模式能拿到
        async for mode, chunk in agent.astream(
            graph_input, config=config, stream_mode=["messages", "values", "updates"]
        ):
            if mode == "values":
                final_state = chunk or {}
                continue
            if mode == "updates":
                if isinstance(chunk, dict) and "__interrupt__" in chunk:
                    interrupted = _interrupt_payload(chunk.get("__interrupt__"))
                    collected["interrupted"] = True
                    yield ("interrupt", interrupted)
                continue
            # messages 模式是 (message, metadata) 二元组；防御非常规返回
            if not (isinstance(chunk, tuple) and len(chunk) == 2):
                continue
            msg, _meta = chunk
            if isinstance(msg, AIMessage):
                # 思考模式：CoT 在 additional_kwargs.reasoning_content，不是正文
                reasoning = (getattr(msg, "additional_kwargs", None) or {}).get(
                    "reasoning_content"
                )
                if reasoning:
                    reasoning_chars += len(reasoning)
                    yield ("reasoning", reasoning)

                content = msg.content
                if isinstance(content, list):
                    delta = "".join(
                        part.get("text", "") for part in content if isinstance(part, dict)
                    )
                else:
                    delta = content or ""
                if delta:
                    collected["content"] += delta
                    mark_tokens_emitted()
                    yield ("token", delta)

                # 流式下 usage 通常只在最后一个 chunk 出现，覆盖式读取即可
                in_tok, out_tok = _usage_from_message(msg)
                if in_tok or out_tok:
                    input_tokens, output_tokens = in_tok, out_tok
            elif isinstance(msg, ToolMessage):
                try:
                    data = json.loads(msg.content)
                except Exception:  # noqa: BLE001
                    data = {}
                if isinstance(data, dict):
                    # 辅助学习工具：题目 / 计划 / 大纲各走一种 SSE 事件，
                    # 前端渲染成独立卡片，模型正文不必复述内容。
                    for field, event in (
                        ("quiz", "quiz"),
                        ("study_plan", "study_plan"),
                        ("outline", "outline"),
                    ):
                        card = data.get(field)
                        if isinstance(card, dict):
                            collected[event] = card
                            yield (event, card)
                    if data.get("notes"):
                        for n in data["notes"]:
                            key = n.get("file_name") or n.get("title")
                            if key and key not in seen_note:
                                seen_note.add(key)
                                collected["sources"].append(n)
                        yield ("sources", list(collected["sources"]))
                    if data.get("resources"):
                        for r in data["resources"]:
                            rid = r.get("resource_id")
                            if rid and rid not in seen_res:
                                seen_res.add(rid)
                                collected["resources"].append(r)
                        yield ("resources", list(collected["resources"]))
                    # 联网来源：带 type=web 与完整 URL，与站内来源分渠道
                    if data.get("mode") in ("tavily", "unavailable", "mock"):
                        for w in data.get("results") or []:
                            url = w.get("url") or ""
                            if url and url not in seen_web:
                                seen_web.add(url)
                                collected["web_sources"].append({
                                    "type": "web", "title": w.get("title") or "",
                                    "url": url, "content": (w.get("content") or "")[:800],
                                })
                        if collected["web_sources"]:
                            yield ("web_sources", list(collected["web_sources"]))
                        if data.get("mode") in ("unavailable", "mock"):
                            yield ("notice", data.get("note") or "联网检索当前不可用")
    except Exception as e:  # noqa: BLE001
        errored = True
        yield ("error", str(e))

    # guard 拦截 / after_agent 兜底都不经过模型，messages 流里收不到正文；
    # 这里补发一次，否则前端就是一片空白（docs/10 §3.3 的已知坑）。
    if not errored and not interrupted and not collected["content"]:
        tail_text = _last_ai_text(final_state.get("messages"))
        if tail_text:
            guard = final_state.get("guard") or {}
            if guard.get("blocked"):
                yield ("notice", "本轮请求已被安全策略拦截")
            collected["content"] = tail_text
            mark_tokens_emitted()
            yield ("token", tail_text)

    # 优先从图状态（NeushareAgentState）读运行时字段；values 流缺失时退回本地值。
    state_msgs = final_state.get("messages") or []
    final_turn = int(final_state.get("turn") or turn)
    final_ctx_messages = len(state_msgs) if state_msgs else context_messages
    final_ctx_tokens = int(
        final_state.get("context_tokens_est") or context_tokens_est
    )
    final_thinking = bool(final_state.get("thinking", thinking))

    # 流结束时再推一次：带上真实 usage（流式拿不到时为 0，前端应显示「—」而不是 0）
    final_stats = _stats_payload(
        turn=final_turn,
        context_messages=final_ctx_messages,
        context_tokens_est=final_ctx_tokens,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        thinking=final_thinking,
        reasoning_effort=reasoning_effort,
        phase="end",
    )
    final_summary = final_state.get("summary") or summary or ""
    final_stats["reasoning_chars"] = reasoning_chars
    final_stats["has_usage"] = bool(input_tokens or output_tokens)
    # 压缩状态透出给前端：summary_chars=0 且 compacted=false 表示本轮没压缩
    final_stats["summary_chars"] = len(final_summary)
    final_stats["compacted"] = bool(compacted or final_summary)
    guard_state = final_state.get("guard") or {}
    final_stats["guard_blocked"] = bool(guard_state.get("blocked"))
    final_stats["guard_code"] = str(guard_state.get("code") or "")
    # 本轮路由（条件跳转的结果）：前端可据此显示「本轮走的是哪个分支」
    route_state = final_state.get("route") or {}
    if isinstance(route_state, dict):
        final_stats["route"] = str(route_state.get("route") or "")
        final_stats["route_label"] = str(route_state.get("label") or "")
        final_stats["route_reason"] = str(route_state.get("reason") or "")
    final_stats["retries"] = 0
    yield ("stats", final_stats)
    # 追问建议：纯规则生成，不额外调模型、不额外检索；前端做成可点击的 chips
    if not errored:
        quiz_card = collected.get("quiz") or {}
        suggestions = build_suggestions(
            question,
            collected["sources"],
            collected["resources"],
            # 出题为空（相关度太低 / 没资料）时别再推「再出几道」，那只会让用户再撞一次墙
            has_quiz=bool(quiz_card) and quiz_card.get("mode") != "empty",
        )
        if suggestions:
            yield ("suggestions", suggestions)
    yield ("done", collected)


async def stream_answer(
    question: str,
    history: list | None = None,
    resource_id: int | None = None,
    thinking: bool = False,
    reasoning_effort: str | None = None,
    turn: int = 1,
    thread_id: str | None = None,
    command: str | None = None,
    memory_text: str = "",
    api_key: str = "",
    tavily_key: str = "",
    seed_rows: list | None = None,
):
    user_content = question
    if resource_id:
        # 不再只报一个 ID：把主后端里的标题/分类/简介注入本轮，模型才知道在聊哪份资料。
        # 放线程池执行，2 秒超时不会阻塞事件循环；取不到详情时自动降级成 ID 提示。
        from app.agent.resource_context import fetch_resource_brief, format_resource_context
        brief = await asyncio.to_thread(fetch_resource_brief, resource_id)
        user_content += format_resource_context(resource_id, brief)
    # 语义指令只约束本轮，不写入会话历史（历史由 checkpointer 保存）
    if command in COMMAND_HINTS:
        user_content += COMMAND_HINTS[command]

    config = {"configurable": {"thread_id": thread_id}} if thread_id else None

    # 先建 agent 并读线程存量：压缩与上下文规模都在真正调用模型前完成
    agent = None
    state_messages: list = []
    summary = ""
    compacted = False
    if thread_id:
        try:
            agent = get_agent(thinking, reasoning_effort, api_key, tavily_key)
            snap = await agent.aget_state(config)
            values = (snap.values or {}) if snap else {}
            state_messages = list(values.get("messages") or [])
            # 线程为空（进程重启 / 换 worker）但 DB 有历史：把最近若干条回填进图状态，
            # 否则模型只看得到本轮问题，用户会觉得「它失忆了」。
            if not state_messages and seed_rows:
                state_messages = await seed_thread(agent, config, seed_rows, turn=turn)
            summary = values.get("summary") or ""
            # 先归纳再删除；压缩失败则保持原样（catch 后不删任何消息）。
            # /压缩 指令用 force=True：即使没超限也立刻压缩。
            summary, compacted = await _compact_thread(
                agent, config, summary, force=(command == "compact"), api_key=api_key
            )
            if compacted:
                state_messages = state_messages[-KEEP_AFTER_TRIM:]
        except Exception:  # noqa: BLE001
            # 压缩失败不影响本轮回答；也绝不回退成硬截断
            pass

    if thread_id:
        # checkpoint 模式：只送本轮新消息，历史由 checkpointer 恢复
        context_messages = len(state_messages) + 1
        context_tokens_est = (
            sum(estimate_tokens(_message_text(m)) for m in state_messages)
            + estimate_tokens(user_content)
        )
        payload_messages = [{"role": "user", "content": user_content}]
    else:
        # 兼容模式：调用方传历史（旧行为，单测用）
        history_msgs = [
            {"role": h.get("role"), "content": h.get("content", "")}
            for h in (history or [])[-HISTORY_WINDOW:]
        ]
        context_messages = len(history_msgs) + 1
        context_tokens_est = (
            sum(estimate_tokens(m["content"]) for m in history_msgs)
            + estimate_tokens(user_content)
        )
        payload_messages = history_msgs + [
            {"role": "user", "content": user_content}
        ]

    # /压缩 指令：只做一次归纳压缩，不调用模型回答。
    # 前端据此显示「已压缩」并结束本轮，不产生助手消息。
    if command == "compact":
        compact_stats = _stats_payload(
            turn=turn,
            context_messages=len(state_messages),
            context_tokens_est=sum(
                estimate_tokens(_message_text(m)) for m in state_messages
            ),
            input_tokens=0,
            output_tokens=0,
            thinking=thinking,
            reasoning_effort=reasoning_effort,
            phase="end",
        )
        if not thread_id:
            yield ("notice", "当前会话没有可压缩的上下文")
        compact_stats["summary_chars"] = len(summary)
        compact_stats["compacted"] = bool(compacted)
        compact_stats["has_usage"] = False
        yield ("stats", compact_stats)
        yield ("done", {"content": "", "sources": [], "resources": [],
                        "web_sources": [], "interrupted": False})
        return

    # 流开始先推一次上下文规模：此时 usage 还没回来，token 计数为 0
    yield (
        "stats",
        _stats_payload(
            turn=turn,
            context_messages=context_messages,
            context_tokens_est=context_tokens_est,
            input_tokens=0,
            output_tokens=0,
            thinking=thinking,
            reasoning_effort=reasoning_effort,
            phase="start",
        ),
    )

    if agent is None:
        agent = get_agent(thinking, reasoning_effort, api_key, tavily_key)
    payload = {
        "messages": payload_messages,
        "turn": turn,
        "thinking": thinking,
        "reasoning_effort": reasoning_effort or "",
        "context_tokens_est": context_tokens_est,
        "memory": memory_text or "",
        # 路由判据：快捷指令与当前浏览资料在 user_content 里会被标记切走，
        # 这里显式带上，RouterMiddleware 才能拿到干净的原话与指令。
        "command": command or "",
        "resource_id": resource_id,
    }

    async for event in _graph_events(
        agent,
        payload,
        config,
        turn=turn,
        thinking=thinking,
        reasoning_effort=reasoning_effort,
        context_messages=context_messages,
        context_tokens_est=context_tokens_est,
        summary=summary,
        compacted=compacted,
        question=question,
    ):
        yield event


async def has_pending_interrupt(agent, config) -> bool:
    """线程里是否有挂起的 interrupt（恢复接口据此返回 409）。

    必须用 ``aget_state``：部署用的是 AsyncSqliteSaver，同步 ``get_state`` 会抛
    「does not support sync methods」，被 except 吞掉后就会误判成「没有中断」——
    这正是重启后 resume 一直 409 的原因。
    """
    try:
        snap = await agent.aget_state(config)
    except Exception:  # noqa: BLE001
        return False
    for task in getattr(snap, "tasks", ()) or ():
        if getattr(task, "interrupts", None):
            return True
    return False


async def stream_resume(
    thread_id: str,
    resume,
    *,
    thinking: bool = False,
    reasoning_effort: str | None = None,
    api_key: str = "",
    tavily_key: str = "",
    turn: int = 1,
):
    """恢复一次挂起的中断：图输入换成 ``Command(resume=...)``，事件契约不变。"""
    from langgraph.types import Command

    agent = get_agent(thinking, reasoning_effort, api_key, tavily_key)
    config = {"configurable": {"thread_id": thread_id}}
    snap = await agent.aget_state(config)
    values = (snap.values or {}) if snap else {}
    state_messages = list(values.get("messages") or [])
    summary = values.get("summary") or ""
    context_messages = len(state_messages)
    context_tokens_est = sum(estimate_tokens(_message_text(m)) for m in state_messages)

    yield (
        "stats",
        _stats_payload(
            turn=turn,
            context_messages=context_messages,
            context_tokens_est=context_tokens_est,
            input_tokens=0,
            output_tokens=0,
            thinking=thinking,
            reasoning_effort=reasoning_effort,
            phase="start",
        ),
    )

    async for event in _graph_events(
        agent,
        Command(resume=resume),
        config,
        turn=turn,
        thinking=thinking,
        reasoning_effort=reasoning_effort,
        context_messages=context_messages,
        context_tokens_est=context_tokens_est,
        summary=summary,
        question=_last_user_text(state_messages),
    ):
        yield event
