"""把 DB 里的会话历史回填进空的 checkpoint 线程。

为什么需要这层
--------------
LangGraph 的 ``InMemorySaver`` 只在进程内：服务重启、换 worker 之后线程是空的，
而 ``ai_message`` 表里的历史还在。此时如果只送本轮新消息，模型就「失忆」了——
用户看到的是「刚才说过的它不记得」。

``seed_thread`` 在发现线程为空但 DB 有历史时，把最近 N 条转成 LangChain 消息
写回图状态，作为持久化 checkpointer（SqliteSaver / 自定义 MySQL Saver）上线前的
兼容层。上了持久化 saver 之后这层也不会冲突：线程非空时它什么都不做。

上限口径
--------
* ``SEED_LIMIT`` 与 ``stream.MAX_STATE_MESSAGES`` 对齐，避免刚回填就触发压缩；
* 单条截断 ``SEED_MSG_MAX_CHARS``：DB 里可能有整篇资料被贴进对话，原样回填会把
  上下文一次撑爆，也让本轮直接超模型窗口。
"""
from __future__ import annotations

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

# 与 agent.stream.MAX_STATE_MESSAGES 保持一致（16）：回填完不该立刻触发压缩
SEED_LIMIT = 16
# 单条消息回填上限：超过就截断，宁可少看一点也不能撑爆上下文
SEED_MSG_MAX_CHARS = 4000

_ROLE_MAP = {"user": HumanMessage, "assistant": AIMessage}


def to_messages(rows, limit: int = SEED_LIMIT) -> list[BaseMessage]:
    """把 [(role, content), ...] 转成 LangChain 消息；非法角色/空内容直接跳过。

    调用方按 id 升序（旧→新）传入即可，这里不再排序。
    """
    messages: list[BaseMessage] = []
    for item in list(rows or [])[-limit:]:
        try:
            role, content = item
        except (TypeError, ValueError):
            continue
        cls = _ROLE_MAP.get(str(role or "").strip().lower())
        text = str(content or "").strip()
        if cls is None or not text:
            continue
        messages.append(cls(content=text[:SEED_MSG_MAX_CHARS]))
    return messages


async def seed_thread(agent, config, rows, turn: int = 1) -> list[BaseMessage]:
    """线程为空时把历史写回图状态，返回实际写入的消息（失败/空则返回 []）。

    异步 API：部署用 AsyncSqliteSaver，同步 ``update_state`` 不可用。
    只写 ``messages`` 与 ``turn``：summary / memory 由本轮流程重新计算，
    不在这里猜。异常吞掉——回填失败只影响「记不记得」，不能让本轮回答挂掉。
    """
    messages = to_messages(rows)
    if not messages:
        return []
    try:
        await agent.aupdate_state(
            config, {"messages": messages, "turn": max(int(turn or 1), 1)}
        )
    except Exception:  # noqa: BLE001
        return []
    return messages
