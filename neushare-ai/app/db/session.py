"""Sync SQLAlchemy engine for the AI service (MySQL, shared with the main backend).

Sessions are created directly via ``SessionLocal()`` in ``app/memory/*``; there is
no FastAPI ``Depends(get_db)`` style plumbing because the AI service uses sync
SQLAlchemy inside sync route handlers and background tasks.
"""
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base
from app.config import settings

engine = create_engine(
    settings.mysql_url,
    pool_pre_ping=True,
    pool_recycle=3600,
    future=True,
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
Base = declarative_base()
