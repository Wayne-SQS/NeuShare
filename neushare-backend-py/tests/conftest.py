"""Shared pytest fixtures for the NeuShare Python backend test suite."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# app.core.config 在导入时就会校验 JWT_SECRET（<= 32 字节直接抛 RuntimeError）。
# CI 里没有 .env，所以先给单测一个确定性的假密钥；本地有 .env 时也不会被覆盖。
os.environ.setdefault("JWT_SECRET", "unit-test-secret-" + "x" * 48)


@pytest.fixture(scope="session")
def base_url() -> str:
    """Target backend; override with CONTRACT_BASE_URL when testing a deployment."""
    return os.environ.get("CONTRACT_BASE_URL", "http://127.0.0.1:8080")
