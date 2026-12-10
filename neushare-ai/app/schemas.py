from typing import Literal, Optional
from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=4000)
    conversation_id: Optional[int] = None
    resource_id: Optional[int] = None
    # 思考模式开关：开 = DeepSeek thinking（返回 reasoning_content，更慢更准）
    thinking: bool = False
    # 思考强度：low / high / max；不传用服务端默认
    reasoning_effort: Optional[Literal["low", "high", "max"]] = None
    # 快捷指令（对应前端 /联网 /站内 /压缩 /出题 /计划 /梳理 /讲解）：
    #   web      —— 本轮强制联网检索
    #   platform —— 本轮禁用联网，只用站内工具
    #   compact  —— 只做一次归纳压缩，不调模型回答
    #   quiz / plan / outline / explain —— 辅助学习（见 app/agent/study.py）
    command: Optional[
        Literal["web", "platform", "compact", "quiz", "plan", "outline", "explain"]
    ] = None


class ConversationCreate(BaseModel):
    title: str = "新对话"


# ---------------- 中断恢复 ----------------

class ResumeRequest(BaseModel):
    """恢复一次挂起的中断。

    response 形状由中断类型决定（docs/10 §3.1）：
      ask_user    -> {"answer": "用户输入"}
      工具审批     -> {"decisions": [{"type": "approve"|"edit"|"reject", "message": "..."}]}
    """

    conversation_id: int
    response: dict | str | None = None


# ---------------- 跨会话长期记忆 ----------------

MemoryCategory = Literal["goal", "preference", "progress", "fact"]


class MemoryCreate(BaseModel):
    category: MemoryCategory = "preference"
    content: str = Field(..., min_length=1, max_length=500)


class MemoryUpdate(BaseModel):
    content: Optional[str] = Field(None, min_length=1, max_length=500)
    category: Optional[MemoryCategory] = None
    enabled: Optional[bool] = None


# ---------------- 自测反馈（学习闭环）----------------

class StudyFeedback(BaseModel):
    """用户在自测卡片上点「会了 / 没会」。

    只写当前用户自己的长期记忆（category=progress），不接受客户端指定 user_id，
    也不接受任意 category —— 避免变成一个能往别人记忆里塞内容的接口。
    """

    topic: str = Field(..., min_length=1, max_length=120)
    mastered: bool = Field(..., description="true=已掌握，false=未掌握、需按间隔复习")
    item_id: Optional[int] = Field(None, ge=1, le=1000)
    conversation_id: Optional[int] = None
