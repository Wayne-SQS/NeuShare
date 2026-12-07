"""LangGraph agent: tool-calling RAG assistant (LangChain 1.x / LangGraph 1.x).

API 迁移（2026-11，全站统一到最新版，不做多版本适配）：
  - create_react_agent  → langchain.agents.create_agent（前者已弃用，V2.0 移除）
  - AgentState         从 langgraph.graph 搬到 langchain.agents
  - callable prompt    → dynamic_prompt 中间件（create_agent 的 system_prompt 只收 str，
                         动态摘要必须走中间件）
checkpointer / state_schema / astream / update_state 的调用方式在 1.x 保持不变。
"""
from langchain.agents import AgentState, create_agent
from langchain.agents.middleware import ModelRequest, dynamic_prompt
from langchain_core.messages import SystemMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver

from app.agent.guardrails import SYSTEM_PROMPT, format_tool_result, web_search
from app.agent.llm import get_llm
from app.agent.tools import retrieve_notes, search_resources

# 全局单例 checkpointer：一个存储后端，按 thread_id 隔离会话。
# 生产环境换 SqliteSaver / PostgresSaver 即可（接口一致），不必改调用方。
_CHECKPOINTER = InMemorySaver()


def get_checkpointer():
    return _CHECKPOINTER


def thread_id_for(user_id: int | str, conversation_id: int | str) -> str:
    """会话级线程键：同一用户同一会话 = 同一条 checkpoint 线程。

    新建会话拿到新的 conversation_id → 新的 thread_id → 上下文从零开始；
    删除会话时用同一个键清掉线程数据，避免内存里留下孤儿历史。
    """
    return f"u{user_id}:c{conversation_id}"


def drop_thread(user_id: int | str, conversation_id: int | str) -> None:
    """删除会话时清掉对应 checkpoint 线程（不支持时静默跳过）。"""
    try:
        _CHECKPOINTER.delete_thread(thread_id_for(user_id, conversation_id))
    except Exception:  # noqa: BLE001
        pass


class NeushareAgentState(AgentState):
    """在图状态里带上本轮运行时元信息。

    默认 AgentState 只有 messages / jump_to / structured_response，
    放不下 turn、thinking 这类业务字段；不传 state_schema 时这些信息只能靠函数参数旁路，
    图内部读不到。扩展后 stream 层可以用 stream_mode="values" 直接从图状态取值。

    注意：必须继承 AgentState（不能从零定义 TypedDict），create_agent 会校验
    默认 schema 的必需键是否存在。
    """

    turn: int
    thinking: bool
    reasoning_effort: str
    context_tokens_est: int
    # 归纳压缩后的历史摘要：删消息前必须先写进这里，不允许出现「删了但没有摘要」的路径
    summary: str
    # 跨会话长期记忆（用户偏好/目标/进度），由 stream.py 每轮从 MySQL 召回后写入
    memory: str


def build_prompt(state) -> list:
    """动态 system prompt：有历史摘要就追加，没有就是基础提示词。

    摘要来自 NeushareAgentState.summary，由 stream.py 的 _compact_thread 写入。
    长期记忆来自 NeushareAgentState.memory，由 stream.py 每轮从 MySQL 召回。
    两者都放在 system prompt 而不是消息历史里，避免它们随轮次膨胀。

    返回消息列表而不是裸字符串：单测直接调它；运行时由 neushare_prompt 取第一条。
    """
    summary = ""
    memory = ""
    if isinstance(state, dict):
        summary = state.get("summary") or ""
        memory = state.get("memory") or ""
    base = SYSTEM_PROMPT
    if memory:
        base += "\n\n[关于该用户的长期记忆，仅供参考，不要主动复述]\n" + memory
    if summary:
        base += f"\n\n[此前对话摘要]\n{summary}"
    return [SystemMessage(content=base)]


@dynamic_prompt
def neushare_prompt(request: ModelRequest) -> SystemMessage:
    """create_agent 的动态提示词入口。

    1.x 的 create_agent(system_prompt=...) 只接受 str，读不到每轮的 summary；
    dynamic_prompt 中间件能拿到 request.state（即 NeushareAgentState），
    正好承接原来 callable prompt 的职责。
    """
    return build_prompt(request.state or {})[0]


@tool("web_search")
def web_search_tool(query: str) -> str:
    """联网检索公开网页。涉及时效性问题（最新/今年/官网/招生简章/考试时间/政策/版本更新）时使用。
    返回 mode=tavily|unavailable|mock；不可用时必须如实告知用户，绝不编造网页结果。"""
    return format_tool_result(web_search(query))


# 按 (thinking, effort) 缓存 agent：思考开关是每轮请求的参数，
# 复用同一个图实例会锁死首次构建时的模型配置，所以这里最多缓存 4 个组合。
_agents: dict[tuple[bool, str], object] = {}
_AGENT_CACHE_MAX = 4


def get_agent(thinking: bool = False, reasoning_effort: str | None = None):
    key = (bool(thinking), reasoning_effort or "")
    agent = _agents.get(key)
    if agent is None:
        if len(_agents) >= _AGENT_CACHE_MAX:
            _agents.clear()
        agent = create_agent(
            model=get_llm(thinking, reasoning_effort),
            tools=[retrieve_notes, search_resources, web_search_tool],
            middleware=[neushare_prompt],
            state_schema=NeushareAgentState,
            checkpointer=_CHECKPOINTER,
        )
        _agents[key] = agent
    return agent
