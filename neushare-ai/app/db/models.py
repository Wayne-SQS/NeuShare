from sqlalchemy import Column, BigInteger, String, DateTime, SmallInteger, func
from sqlalchemy.dialects.mysql import JSON, MEDIUMTEXT
from app.db.session import Base


class AiConversation(Base):
    __tablename__ = "ai_conversation"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    user_id = Column(BigInteger, nullable=False, index=True)
    title = Column(String(200), nullable=False, default="新对话")
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class AiMessage(Base):
    __tablename__ = "ai_message"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    conversation_id = Column(BigInteger, nullable=False, index=True)
    role = Column(String(20), nullable=False)
    content = Column(MEDIUMTEXT, nullable=False)
    sources = Column(JSON, nullable=True)
    resources = Column(JSON, nullable=True)
    created_at = Column(DateTime, server_default=func.now())


class AiUserMemory(Base):
    """跨会话长期记忆：一条记录 = 一个用户的一个稳定事实。

    category 四类（与 master 的 long_memory 口径一致）：
      goal        —— 学习目标（考研 / 保研 / 找工作 / 某门课）
      preference  —— 习惯与偏好（先代码再原理 / 要简洁 / 不要废话）
      progress    —— 进度（已复习到第几章 / 已完成什么）
      fact        —— 其他稳定事实（专业、年级、目标院校）

    enabled=0 的记录保留但不参与召回，供用户在设置页临时停用。
    """
    __tablename__ = "ai_user_memory"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    user_id = Column(BigInteger, nullable=False, index=True)
    category = Column(String(20), nullable=False, default="preference")
    content = Column(String(500), nullable=False)
    # 这条记忆是从哪次会话提取出来的（手动添加时为 NULL）
    source_conversation_id = Column(BigInteger, nullable=True)
    enabled = Column(SmallInteger, nullable=False, default=1)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())
