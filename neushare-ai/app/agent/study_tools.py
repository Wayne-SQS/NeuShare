"""把 study.py 的学习能力包装成 LangChain 工具，挂到 LangGraph 的 agent 上。

为什么工具只做这三层（取资料 → 调纯函数 → 包 JSON）：
  - LangChain 的 ``@tool`` 会把函数签名和文档字符串交给模型，模型据此决定什么时候调用；
  - 出题 / 计划 / 大纲的内容由 study.py 的确定性规则生成，不浪费一次模型调用，
    也不会因为模型自由发挥而编出站内根本没有的资料；
  - 工具返回的 JSON 里带 ``quiz`` / ``study_plan`` / ``outline`` 字段，
    stream.py 会把它们翻译成新的 SSE 事件，前端单独渲染成卡片。

一句话数据流：用户说「出题」→ 模型调 generate_quiz → 站内检索 → study.build_quiz
→ SSE ``quiz`` 事件 → 前端自测卡片 → 点「没会」→ 写进长期记忆 → 下一轮 prompt 带上。
"""
from __future__ import annotations

import json

from langchain_core.tools import tool

# 别名导入：工具函数本身叫 build_outline，直接同名导入会覆盖成「自己调自己」的递归
from app.agent.study import build_outline as make_outline
from app.agent.study import build_quiz, build_study_plan
from app.agent.tools import collect_note_dicts, collect_resource_dicts
from app.config import settings


def _topic(value) -> str:
    return ("" if value is None else str(value).strip())[:80]


@tool
def generate_quiz(topic: str, count: int = 4) -> str:
    """基于平台收录的学习笔记生成自测题（主动回忆 / 填空题），用于检验掌握程度。

    用户说「出题、考考我、自测、小测、测一下」时调用。参数 topic 是知识点，count 是题数(1-6)。
    返回的 quiz.mode=empty 表示站内没有相关笔记：此时必须如实说明「平台暂未收录」，
    绝不能自己编题、编答案或编资料标题。题目由界面卡片单独展示，正文不要逐条复述。
    """
    notes = collect_note_dicts(topic, k=6)
    quiz = build_quiz(topic, notes, count=count, max_distance=settings.quiz_max_distance)
    return json.dumps({"quiz": quiz, "summary": quiz.get("notice", "")}, ensure_ascii=False)


@tool
def make_study_plan(topic: str, days: int = 7) -> str:
    """生成按天推进的学习计划，含阶段任务、间隔复习点与站内配套资料。

    用户说「学习计划、怎么复习、备考安排、N 天计划、规划一下」时调用。
    参数 topic 是目标，days 是天数(1-60)。计划里的资料只来自站内真实检索结果；
    没检索到就明说「暂无配套资料」，不要编造资源名或 ID。
    计划由界面卡片展示，正文只用一句话说明重点，不要重复整张表。
    """
    resources = collect_resource_dicts(topic, limit=3)
    plan = build_study_plan(topic, days=days, resources=resources)
    return json.dumps(plan, ensure_ascii=False)


@tool
def build_outline(topic: str) -> str:
    """把平台笔记里散落的知识点整理成结构化大纲（分来源分组，带引用编号）。

    用户说「梳理、大纲、知识框架、总结框架、思维导图」时调用。参数 topic 是知识点。
    outline.mode=empty 表示站内没有相关笔记，必须如实说明，不要凭印象补写知识点。
    大纲由界面卡片展示，正文不要重复条目。
    """
    notes = collect_note_dicts(topic, k=6)
    outline = make_outline(topic, notes)
    return json.dumps(outline, ensure_ascii=False)
