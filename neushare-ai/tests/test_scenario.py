"""四个智能体的判定 + 白名单单测（P0：只判定，不接图）。

守住三件事：
  1. 典型问句分到对的智能体（分错 = 给错工具，比模型答错更难发现）；
  2. 白名单不越界：通用不该有 MCP，考研不该有论文检索；
  3. 只有四个，防止以后随手加。
"""
import os

os.environ.setdefault("JWT_SECRET", "test-secret")
os.environ.setdefault("DEEPSEEK_API_KEY", "sk-test")

from app.agent.profiles import (
    DEFAULT_PROFILE,
    PROFILES,
    classify,
    profile_for,
    tool_allowlist,
)
from app.agent.routing import BUILTIN_TOOL_NAMES


# ---------------- 结构 ----------------

def test_exactly_four_agents():
    assert set(PROFILES) == {"general", "kaoyan", "competition", "career"}


def test_default_is_general():
    assert DEFAULT_PROFILE == "general"
    assert profile_for("不存在的").id == "general"


def test_tools_are_real():
    for pid, p in PROFILES.items():
        unknown = set(p.tools) - set(BUILTIN_TOOL_NAMES)
        assert not unknown, f"{pid} 引用了不存在的站内工具：{unknown}"
        assert set(p.mcp_servers) <= {"fetch", "papers"}, f"{pid} MCP 越界"


def test_only_read_only_tools_for_now():
    """写操作要等 HITL 接完，现在所有智能体都只能用只读工具。"""
    for pid, p in PROFILES.items():
        assert set(p.tools) <= set(BUILTIN_TOOL_NAMES), pid


def test_mcp_split_by_agent():
    assert PROFILES["general"].mcp_servers == ()
    assert PROFILES["kaoyan"].mcp_servers == ("fetch",)
    assert PROFILES["career"].mcp_servers == ("fetch",)
    assert PROFILES["competition"].mcp_servers == ("fetch", "papers")


def test_step_budget_sane():
    for pid, p in PROFILES.items():
        assert 1 <= p.max_steps <= 10, pid
    # 通用最常用、要快；外部三家的上限一致
    assert PROFILES["general"].max_steps <= PROFILES["kaoyan"].max_steps


# ---------------- 判定 ----------------

def test_kaoyan_bucket():
    for q in ("408 这个分能上哪", "哈工大 26 复试线多少", "保研夏令营怎么准备",
              "大二下该修什么课", "培养方案里先修是什么", "学分还差多少", "国三能加多少保研分"):
        assert classify(q) == "kaoyan", q


def test_competition_bucket():
    for q in ("软创赛还能报名吗", "帮我找两篇 GNN 的论文", "怎么进实验室",
              "大创怎么立项", "软创赛国三是什么级别"):
        assert classify(q) == "competition", q


def test_career_bucket():
    for q in ("我这简历投小米够吗", "秋招什么时候开始", "有没有内推", "笔试考什么"):
        assert classify(q) == "career", q


def test_general_bucket():
    for q in ("怎么上传资料", "有没有计网的期末真题", "出四道题考我",
              "七年之痒是什么梗", "你好"):
        assert classify(q) == "general", q


def test_resource_context_goes_general():
    """正在读站内某份资料 → 通用（用站内数据答，不该去考研/求职那边）。"""
    assert classify("这份资料讲了什么", resource_id=42) == "general"


def test_entry_goes_general():
    assert classify("帮我看看分类", entry="upload") == "general"
    assert classify("润色一下", entry="post_edit") == "general"


def test_previous_inherits():
    assert classify("再来一道", previous="general") == "general"
    assert classify("太难了", previous="competition") == "competition"


def test_career_beats_kaoyan_on_priority():
    """「秋招笔试」同时命中两家，按表顺序归求职。"""
    assert classify("秋招笔试考什么") == "career"


# ---------------- 白名单计算 ----------------

def test_allowlist_intersects_reality():
    comp = PROFILES["competition"]
    assert tool_allowlist(comp, available_mcp={"fetch"}) == [
        "retrieve_notes", "search_resources", "ask_user", "fetch"
    ]
    assert tool_allowlist(comp, available_builtin={"retrieve_notes"}, available_mcp={"fetch", "papers"}) == [
        "retrieve_notes", "fetch", "papers"
    ]


def test_general_never_gets_mcp():
    got = tool_allowlist(PROFILES["general"], available_mcp={"fetch", "papers"})
    assert "fetch" not in got and "papers" not in got
