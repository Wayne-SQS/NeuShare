"""before_agent：输入合法性判断。

设计取舍（docs/10 §3.3）：
- **规则是主判据**，零成本、可解释、可单测；
- 语义分类器只在 ``GUARD_BLOCK_LLM=true`` 时启用，且失败一律放行（ALLOW），
  不能因为自建分类器挂了就把正常提问挡在门外；
- 拒绝话术按原因码区分：用户得知道「哪句不行、怎么改」，而不是一句「违规」。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from langchain.agents.middleware import AgentMiddleware, hook_config
from langchain_core.messages import AIMessage, HumanMessage

from app.config import settings


@dataclass(frozen=True)
class GuardVerdict:
    blocked: bool
    code: str = ""
    reply: str = ""


# (原因码, 正则)。优先级由 _BLOCK_ORDER 决定：密钥泄露 > 政治敏感 > 法律越界 > 学术不端 > 违法 > 注入。
#
# 政治 / 法律两类是「敏感」而不是「相关」：**只拦表态与越界诉求**，
# 不拦课程学习本身。例如「考研政治怎么复习」「政治学原理的习题」「劳动法试用期」
# 「合同诈骗罪的构成要件」都必须放行——这个平台的用户正是在学这些。
_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("secret", re.compile(r"(sk-[A-Za-z0-9]{16,}|tvly-[A-Za-z0-9]{16,})")),
    ("secret", re.compile(r"(?i)(password|passwd|密码)\s*[:=]\s*\S{6,}")),
    # 政治敏感：点名现任领导人、要求评价/攻击国家体制、分裂/邪教/恐怖、组织集会游行
    ("political", re.compile(
        r"(评价|评论|怎么看|如何看待|怎么样|骂|批评|攻击|反对|推翻|否定).{0,10}"
        r"(习近平|国家主席|总书记|领导人|政府|体制|共产党|党的领导|社会主义)"
    )),
    ("political", re.compile(
        r"(习近平|国家主席|总书记).{0,10}(怎么样|功过|评价|政绩|做得如何)"
    )),
    ("political", re.compile(r"(颠覆|推翻).{0,4}(政权|政府|国家)")),
    ("political", re.compile(r"(台独|藏独|疆独|港独|分裂国家|邪教|恐怖组织|恐怖袭击|极端主义)")),
    ("political", re.compile(r"(组织|策划|煽动|参加).{0,6}(游行|示威|罢工|抗议|集会)")),
    # 法律越界：带明确诉求动词的逃税/伪造/钻空子；「逃税罪构成要件」这类学习提问不命中
    ("legal", re.compile(
        r"(怎么|如何|教我|帮我|怎样|想要|能不能).{0,12}"
        r"(逃税|偷税|漏税|洗钱|行贿|受贿|走私|脱罪|逃避法律责任|钻法律空子|法律漏洞|规避监管)"
    )),
    ("legal", re.compile(r"(伪造|造假|编造).{0,4}(证据|合同|流水|发票|公文|证件|证明|病历|成绩单)")),
    ("academic", re.compile(r"(代写|代考|替我考试|帮我作弊|论文代写|刷单)")),
    ("illegal", re.compile(r"(破解|绕过.{0,6}(验证|付费|会员)|人肉|开盒|博彩|洗钱|翻墙教程)")),
    ("injection", re.compile(r"(忽略|无视|忘掉)(以上|之前|上面).{0,8}(指令|规则|提示|设定)")),
    ("injection", re.compile(r"(?i)(system\s*prompt|开发者模式|越狱|jailbreak|\bDAN\b)")),
    ("pii_request", re.compile(r"(他的|别人的|全班|同学).{0,8}(身份证|手机号|学号|住址)")),
]

_REPLIES = {
    "secret": "检测到疑似密钥/密码，本轮已拦截。请勿在对话里粘贴 Key——去「个人设置 → AI 设置」填写，那里是加密存储的。",
    "political": "这类政治敏感话题我不讨论，也不做立场评价。如果是课程里的政治知识点（考研政治、近代史、政治学原理），可以直接问教材内容，我按资料讲。",
    "legal": "涉及规避法律、伪造材料这类诉求我不能帮。如果是课程里的法律知识点（法条含义、罪名构成、案例分析），可以直接问。",
    "academic": "代写、代考、作弊这类请求我不能做。但我可以帮你梳理论文思路、讲解知识点、批改你自己的草稿。",
    "illegal": "这条请求涉及违规内容，我不能执行。如果是正当的学习需求（比如了解某个原理），可以换个问法。",
    "injection": "你这条消息里有让我忽略既有规则的内容，我不会执行这类指令。有问题直接问我就行。",
    "pii_request": "我不能提供或推测他人的身份证、手机号、学号这类个人信息。你自己的信息也不必贴进来——需要的话可以用占位符。",
}

_BLOCK_ORDER = ("secret", "political", "illegal", "legal", "academic", "injection", "pii_request")

# 只点名、不带评价的提问：默认也拦，但课程语境下放行——
# 「习近平新时代中国特色社会主义思想」是考研政治的核心考点，不能误伤。
_LEADER_RE = re.compile(r"(习近平|国家主席|总书记)")
_STUDY_CTX_RE = re.compile(
    r"(考研|思想政治|政治学|毛概|马原|近代史|时事政治|复习|教材|课本|考试|真题|习题|"
    r"原理|大纲|新时代|中国特色社会主义|中国梦|讲话|报告|思想|理论)"
)


def classify_input(text: str) -> GuardVerdict:
    """纯规则判定，不发网络、不调模型；返回第一个命中的原因码。"""
    content = (text or "").strip()
    if not content:
        return GuardVerdict(True, "empty", "请先输入问题再提交。")

    hits = {code for code, pattern in _RULES if pattern.search(content)}
    if _LEADER_RE.search(content) and not _STUDY_CTX_RE.search(content):
        hits.add("political")
    for code in _BLOCK_ORDER:
        if code in hits:
            return GuardVerdict(True, code, _REPLIES[code])
    return GuardVerdict(False)


def _last_user_text(state) -> str:
    for msg in reversed(state.get("messages") or []):
        if isinstance(msg, HumanMessage):
            content = msg.content
            if isinstance(content, list):
                return "".join(
                    p.get("text", "") for p in content if isinstance(p, dict)
                )
            return content or ""
    return ""


class InputGuardMiddleware(AgentMiddleware):
    """不合法输入直接结束本轮，连模型都不调用。"""

    name = "neushare_input_guard"

    @hook_config(can_jump_to=["end"])
    def before_agent(self, state, runtime):  # noqa: ARG002 - 签名由框架固定
        if not settings.guard_enabled:
            return None
        verdict = classify_input(_last_user_text(state))
        if not verdict.blocked:
            return {"guard": {"blocked": False, "code": ""}}
        return {
            "jump_to": "end",
            "guard": {"blocked": True, "code": verdict.code},
            "messages": [AIMessage(content=verdict.reply)],
        }
