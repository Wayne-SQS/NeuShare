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
    # 快捷指令（对应前端 /联网 /站内 /压缩）：
    #   web      —— 本轮强制联网检索
    #   platform —— 本轮禁用联网，只用站内工具
    #   compact  —— 只做一次归纳压缩，不调模型回答
    command: Optional[Literal["web", "platform", "compact"]] = None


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
