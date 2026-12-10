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

from app.agent import checkpointer as ckpt
from app.agent import mcp_tools
from app.agent.guardrails import SYSTEM_PROMPT, format_tool_result, web_search
from app.agent.llm import get_llm
from app.agent.routing import route_hint
from app.agent.tools import retrieve_notes, search_resources
from app.agent.study_tools import generate_quiz, make_study_plan, build_outline
from app.agent.middleware import ask_user_tool, build_middleware

# 说明：saver 在 FastAPI lifespan 里初始化（AsyncSqliteSaver 必须建在事件循环内），
# 因此这里不在模块导入时固化实例，统一走 ckpt.get_checkpointer()。


def get_checkpointer():
    return ckpt.get_checkpointer()


def thread_id_for(user_id: int | str, conversation_id: int | str) -> str:
    """会话级线程键：同一用户同一会话 = 同一条 checkpoint 线程。

    ``v2:`` 前缀是换 SqliteSaver 时加的：旧 saver 的序列化不兼容，旧键自然过期；
    旧会话的文本历史由 history.seed_thread 从 MySQL 回填，用户不会「换个话题就失忆」。

    新建会话拿到新的 conversation_id → 新的 thread_id → 上下文从零开始；
    删除会话时用同一个键清掉线程数据，避免内存里留下孤儿历史。
    """
    return f"v2:u{user_id}:c{conversation_id}"


def drop_thread(user_id: int | str, conversation_id: int | str) -> None:
    """删除会话时清掉对应 checkpoint 线程（不支持时静默跳过）。"""
    try:
        ckpt.get_checkpointer().delete_thread(thread_id_for(user_id, conversation_id))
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
    # 脱敏映射（占位符 -> 原文）：只在图内使用，不写日志、不进 SSE
    pii_map: dict
    # 本轮输入合法性判定结果（before_agent 写入，stats 透出原因码）
    guard: dict
    # 当前挂起的 interrupt（恢复后清空）
    interrupt: dict | None
    # 本轮路由结论（RouterMiddleware 写入，跨轮保留以便「再来一道」沿用上一分支）
    route: dict
    # 本轮快捷指令 / 当前浏览资料，供路由判定（stream.py 每轮写入）
    command: str
    resource_id: int | None


def build_prompt(state) -> list:
    """动态 system prompt：有历史摘要就追加，没有就是基础提示词。

    摘要来自 NeushareAgentState.summary，由 stream.py 的 _compact_thread 写入。
    长期记忆来自 NeushareAgentState.memory，由 stream.py 每轮从 MySQL 召回。
    两者都放在 system prompt 而不是消息历史里，避免它们随轮次膨胀。

    返回消息列表而不是裸字符串：单测直接调它；运行时由 neushare_prompt 取第一条。
    """
    summary = ""
    memory = ""
    route = None
    if isinstance(state, dict):
        summary = state.get("summary") or ""
        memory = state.get("memory") or ""
        route = state.get("route")
    base = SYSTEM_PROMPT
    if memory:
        base += "\n\n[关于该用户的长期记忆，仅供参考，不要主动复述]\n" + memory
    if summary:
        base += f"\n\n[此前对话摘要]\n{summary}"
    # 路由分支约束放最后：越靠后越接近本轮，模型更容易遵守
    hint = route_hint(route)
    if hint:
        base += "\n\n[本轮分支约束]\n" + hint
    return [SystemMessage(content=base)]


@dynamic_prompt
def neushare_prompt(request: ModelRequest) -> SystemMessage:
    """create_agent 的动态提示词入口。

    1.x 的 create_agent(system_prompt=...) 只接受 str，读不到每轮的 summary；
    dynamic_prompt 中间件能拿到 request.state（即 NeushareAgentState），
    正好承接原来 callable prompt 的职责。
    """
    return build_prompt(request.state or {})[0]


def make_web_search_tool(api_key: str = ""):
    """按用户 Key 现做一个 web_search 工具。

    工具是在建图时绑定的闭包，所以「不同用户不同 Tavily Key」只能靠
    每个 (thinking, effort, key) 组合各自建图 —— 这也是 agent 缓存键要带 Key 指纹的原因。
    """

    @tool("web_search")
    def web_search_tool(query: str) -> str:
        """联网检索公开网页。涉及时效性问题（最新/今年/官网/招生简章/考试时间/政策/版本更新）时使用。
        返回 mode=tavily|unavailable|mock；不可用时必须如实告知用户，绝不编造网页结果。"""
        return format_tool_result(web_search(query, api_key=api_key or None))

    return web_search_tool


# 按 (thinking, effort, 平台/用户 Key 指纹) 缓存 agent：思考开关是每轮请求的参数，
# 复用同一个图实例会锁死首次构建时的模型配置；BYOK 下 Key 也不同，必须按指纹分开。
_agents: dict[tuple, object] = {}
_AGENT_CACHE_MAX = 8


def get_agent(
    thinking: bool = False,
    reasoning_effort: str | None = None,
    api_key: str = "",
    tavily_key: str = "",
):
    from app.services.byok import fingerprint  # 延迟导入，避免 config 初始化顺序耦合

    # MCP 工具集也算缓存键的一部分：新装/下线服务后必须重建图，
    # 否则模型看到的是旧的工具表。
    key = (
        bool(thinking),
        reasoning_effort or "",
        fingerprint(api_key),
        fingerprint(tavily_key),
        mcp_tools.fingerprint(),
    )
    agent = _agents.get(key)
    if agent is None:
        if len(_agents) >= _AGENT_CACHE_MAX:
            _agents.clear()
        agent = create_agent(
            model=get_llm(thinking, reasoning_effort, api_key or None),
            tools=[
                # 站内 / 联网检索
                retrieve_notes,
                search_resources,
                make_web_search_tool(tavily_key),
                # 辅助学习：出题、计划、大纲（内容由 study.py 的确定性规则生成）
                generate_quiz,
                make_study_plan,
                build_outline,
                # 向用户提问（HITL 中断点）
                ask_user_tool,
                # 外部 MCP 工具（论文检索 / 网页正文等；lifespan 预加载，失败即空表）
                *mcp_tools.get_tools(),
            ],
            middleware=build_middleware(
                thinking, reasoning_effort, api_key, neushare_prompt
            ),
            state_schema=NeushareAgentState,
            checkpointer=ckpt.get_checkpointer(),
        )
        _agents[key] = agent
    return agent
