"""ORM mapping for ``user`` — the only table queried through SQLAlchemy.

Every other table is read/written with raw SQL in ``app/services/*``
(``text("SELECT ... FROM resource ...")``), which is what keeps this backend
byte-compatible with the retired Java/MyBatis mappers. ORM classes for those
tables used to live here but nothing ever imported them, so they were removed
during the 2026-12 cleanup; the authoritative schema is ``sql/init.sql``.

JSON columns (``tags`` / ``image_urls`` / ``files``) are mapped as ``Text`` when
they do appear as ORM attributes, so the raw JSON string round-trips verbatim —
the frontend ``JSON.parse()``s it itself.
"""
from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class User(Base):
    __tablename__ = "user"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(50), nullable=False)
    password: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[Optional[str]] = mapped_column(String(20), default="student")
    nickname: Mapped[Optional[str]] = mapped_column(String(50))
    avatar_url: Mapped[Optional[str]] = mapped_column(String(255))
    college: Mapped[Optional[str]] = mapped_column(String(50))
    grade: Mapped[Optional[int]] = mapped_column(Integer)
    resource_count: Mapped[int] = mapped_column(BigInteger, default=0)
    follower_count: Mapped[int] = mapped_column(BigInteger, default=0)
    following_count: Mapped[int] = mapped_column(BigInteger, default=0)
    total_likes_received: Mapped[int] = mapped_column(BigInteger, default=0)
    status: Mapped[int] = mapped_column(Integer, default=1)
    create_time: Mapped[Optional[datetime]] = mapped_column(DateTime, default=datetime.now)
    update_time: Mapped[Optional[datetime]] = mapped_column(DateTime, default=datetime.now)
