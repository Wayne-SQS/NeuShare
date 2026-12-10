"""四个智能体：通用·本平台 / 考研 / 竞赛科研 / 求职。

这一层只做一件事：**这一轮用谁、能用哪些工具**。
P0 阶段不接进图，只做判定 + 白名单计算，现有回答行为不变。

为什么是四个而不是八个：
  - 平台内的找资料、读资料、出题、上传发帖建议，本质都是「用站内数据回答」，一套工具就够；
  - 考研、竞赛科研、求职在外面各有数据源，需要各自的 MCP 白名单和禁止项；
  - 角色越多，工具越容易互相污染，四个是「场景差异明显、又不至于碎」的平衡点。

工具白名单是**智能体的属性**，不是全局的：
  - 通用：不给 MCP（只在站内找）；
  - 考研 / 竞赛科研 / 求职：给 fetch，竞赛科研额外给论文检索；
  - 论文服务器暴露 59 个工具，只放 4 个进来。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.agent.routing import BUILTIN_TOOL_NAMES


@dataclass(frozen=True)
class AgentProfile:
    id: str
    label: str                      # 前端角标 / 日志
    duty: str                       # 一句话职责，进 system prompt
    tools: tuple[str, ...] = ()     # 站内工具白名单
    mcp_servers: tuple[str, ...] = ()   # MCP 服务器白名单
    max_steps: int = 6
    contracts: tuple[str, ...] = ()     # 输出契约
    forbid: tuple[str, ...] = field(default_factory=tuple)


PROFILES: dict[str, AgentProfile] = {
    "general": AgentProfile(
        id="general", label="通用助手", max_steps=6,
        duty="处理平台相关的所有事：找资料、读资料、出题与学习计划、上传与发帖建议、平台规则。"
             "只使用站内数据，不要联网，查不到就说平台未收录。",
        tools=("retrieve_notes", "search_resources", "generate_quiz",
               "make_study_plan", "build_outline", "ask_user"),
        contracts=("命中数", "分类", "资料出处"),
        forbid=("联网搜索", "编造资源链接", "用通用知识替代站内笔记"),
    ),
    "kaoyan": AgentProfile(
        id="kaoyan", label="考研参谋", max_steps=8,
        duty="回答考研/保研相关：院校与分数线、初试复试、专业与方向、培养方案与选课、学分缺口。"
             "结论必须带来源（院校·年份·线型 / 培养方案·学期·学分）。",
        tools=("retrieve_notes", "search_resources", "ask_user"),
        mcp_servers=("fetch",),
        contracts=("院校·年份·线型 引用", "冲/稳/保 或 学期→课程", "差距量化"),
        forbid=("心算分数", "编造分数线", "编课名与学分", "说「肯定能上」"),
    ),
    "competition": AgentProfile(
        id="competition", label="竞赛科研教练", max_steps=8,
        duty="回答竞赛与科研：赛事报名窗口与官网、大创与竞赛认定、论文检索与阅读、进实验室准备。"
             "时间只信官网，查不到就留空。",
        tools=("retrieve_notes", "search_resources", "ask_user"),
        mcp_servers=("fetch", "papers"),
        contracts=("报名窗口", "官网链接", "是否已截止"),
        forbid=("编比赛日期", "编导师方向", "把往年节奏说成今年"),
    ),
    "career": AgentProfile(
        id="career", label="求职顾问", max_steps=8,
        duty="回答就业与校招：企业校招入口、对口岗位方向、简历与岗位匹配、秋招春招节奏。"
             "岗位与薪资只能来自可核实来源。",
        tools=("retrieve_notes", "search_resources", "ask_user"),
        mcp_servers=("fetch",),
        contracts=("校招入口", "对口方向", "匹配度说明"),
        forbid=("编岗位", "编薪资", "承诺内推"),
    ),
}

DEFAULT_PROFILE = "general"

# 关键词表：越具体越靠前（顺序即优先级）。模型判断只作兜底，不用它当主分类器。
_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("career", ("简历", "投递", "实习", "校招", "秋招", "春招", "offer", "面试",
                "岗位", "内推", "就业", "求职", "招聘", "hr", "笔试")),
    ("kaoyan", ("考研", "分数线", "复试", "报录比", "调剂", "408", "初试", "学硕",
                "专硕", "院线", "校线", "上岸", "推免", "保研", "夏令营", "预推免",
                "培养方案", "选课", "学分", "先修", "课程表", "排课", "毕业要求",
                "修什么课", "该修", "上什么课", "课程安排")),
    ("competition", ("竞赛", "比赛", "大创", "挑战杯", "软创赛", "蓝桥", "icpc", "acm",
                    "论文", "科研", "实验室", "进组", "文献", "arxiv", "专利", "软著",
                    "获奖", "国奖", "省奖")),
)


def classify(
    question: str,
    *,
    resource_id: int | None = None,
    previous: str = "",
    entry: str = "",
) -> str:
    """返回 profile id。纯规则、不联网、不调模型。

    - 上传 / 发帖的编辑态 → 通用（平台相关）
    - 带着 resource_id 提问 → 通用（读的是站内资料）
    - 其余按关键词，都不中且上一轮有智能体 → 沿用上一轮（「再来一道」「太难了」）
    """
    if entry in {"upload", "post_edit"}:
        return DEFAULT_PROFILE
    if resource_id:
        return DEFAULT_PROFILE

    q = (question or "").lower()
    for pid, words in _RULES:
        if any(w in q for w in words):
            return pid

    if previous in PROFILES:
        return previous
    return DEFAULT_PROFILE


def profile_for(pid: str) -> AgentProfile:
    return PROFILES.get(pid, PROFILES[DEFAULT_PROFILE])


def tool_allowlist(profile: AgentProfile, available_builtin: set[str] | None = None,
                   available_mcp: set[str] | None = None) -> list[str]:
    """角色卡 ∩ 实际可用工具，避免「写了没装」和「装了没写」。"""
    builtin = set(BUILTIN_TOOL_NAMES) if available_builtin is None else set(available_builtin)
    out = [t for t in profile.tools if t in builtin]
    if available_mcp:
        out.extend(s for s in profile.mcp_servers if s in available_mcp)
    return out
