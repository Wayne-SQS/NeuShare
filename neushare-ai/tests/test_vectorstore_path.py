"""FAISS 路径兼容：中文目录必须能正常工作。

2026-12-10 项目从 `D:\\NeUshare` 迁到 `E:\\桌面\\个人-求职升学\\NeuShare` 后，
FAISS 的 C++ 文件 IO（fopen）打不开含非 ASCII 的**绝对**路径，报
``No such file or directory``（文件其实存在）。表现为向量检索整体 500。

修法：给 FAISS 传「相对于当前工作目录」的路径 —— fopen 收到的字符串是 ASCII，
实际定位交给进程 cwd。这个测试把该契约固定下来，避免以后又改回绝对路径。
"""
from __future__ import annotations

import os

os.environ.setdefault("JWT_SECRET", "test-only-secret-not-a-real-key-32bytes")

import pytest  # noqa: E402

from app.ingestion import vectorstore as vs  # noqa: E402


def test_non_ascii_absolute_path_falls_back_to_relative(tmp_path, monkeypatch):
    """含中文的绝对路径 → 换成相对路径（相对段必须是 ASCII）。"""
    chinese_dir = tmp_path / "中文目录" / "vectorstore"
    chinese_dir.mkdir(parents=True)
    monkeypatch.setattr(vs.settings, "vectorstore_dir", str(chinese_dir))
    monkeypatch.chdir(chinese_dir.parent)
    monkeypatch.setattr(vs, "_ascii_path_warned", False)

    got = vs._faiss_dir()

    if os.name == "nt":
        assert got.isascii(), f"仍是中文路径，FAISS 会打不开: {got}"
        assert not os.path.isabs(got), "应退化成相对路径"
        # 相对路径拼上 cwd 后必须指回原目录
        from pathlib import Path

        assert (Path.cwd() / got).resolve() == chinese_dir.resolve()
    else:
        assert got == str(chinese_dir.resolve())


def test_ascii_absolute_path_is_kept(tmp_path, monkeypatch):
    """纯 ASCII 路径（Docker 里的 /app/vectorstore、临时目录）保持绝对路径。"""
    ascii_dir = tmp_path / "vectorstore"
    ascii_dir.mkdir()
    monkeypatch.setattr(vs.settings, "vectorstore_dir", str(ascii_dir))

    got = vs._faiss_dir()

    assert got == str(ascii_dir.resolve())


def test_path_outside_cwd_warns_but_still_returns_something(tmp_path, monkeypatch):
    """cwd 不在该路径之下（拿不到相对路径）时不能崩，退化成绝对路径并留日志。"""
    chinese_dir = tmp_path / "中文目录" / "vectorstore"
    chinese_dir.mkdir(parents=True)
    monkeypatch.setattr(vs.settings, "vectorstore_dir", str(chinese_dir))
    # cwd 换到别处（不是它的祖先）
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    got = vs._faiss_dir()

    assert got == str(chinese_dir.resolve())
