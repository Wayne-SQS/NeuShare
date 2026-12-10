"""MinerU 云端解析：授权闸门、缓存、降级、Markdown 切块。

全程**不联网、不装 CLI**：CLI 探测与子进程调用都被 monkeypatch 掉。
这条测试的存在理由是「版权红线不能靠自觉」——所以第一条用例就是
「没授权时连子进程都不许启动」。
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

os.environ.setdefault("JWT_SECRET", "test-only-secret-not-a-real-key-32bytes")

import pytest
from langchain_core.documents import Document

from app.config import settings
from app.ingestion import documents, loader, mineru_client, splitter


@pytest.fixture()
def enabled(tmp_path, monkeypatch):
    """假装 CLI 已装、token 已配、缓存目录可用，让 available() 通过。"""
    exe = tmp_path / "mineru-open-api.exe"
    exe.write_bytes(b"stub")
    monkeypatch.setattr(mineru_client, "mineru_cli_path", lambda: str(exe))
    monkeypatch.setattr(settings, "mineru_token", "sk-test-token")
    monkeypatch.setattr(settings, "parse_cache_dir", str(tmp_path / "cache"))
    return exe


def _pdf(tmp_path: Path, name: str = "note.pdf", payload: bytes = b"%PDF-1.4 stub"):
    p = tmp_path / name
    p.write_bytes(payload)
    return p


# ---------------------------------------------------------------- 授权闸门


def test_no_consent_never_calls_cli(tmp_path, enabled, monkeypatch):
    """allow_remote=False 时，连子进程都不许启动（版权红线）。"""
    called: list = []
    monkeypatch.setattr(mineru_client, "_run_cli", lambda *a, **k: called.append(a))

    assert mineru_client.parse_to_markdown(_pdf(tmp_path), allow_remote=False) is None
    assert called == []


def test_without_token_degrades(tmp_path, enabled, monkeypatch):
    monkeypatch.setattr(settings, "mineru_token", "")
    assert mineru_client.available() is False
    assert mineru_client.parse_to_markdown(_pdf(tmp_path), allow_remote=True) is None


def test_authorization_comes_from_publisher_flag(monkeypatch):
    """入库与否只看发布者的 allow_ai_parse，与「是否上传云端」是两件事。"""
    authorized = {"status": 1, "allow_ai_parse": 1}
    denied = {"status": 1, "allow_ai_parse": 0}

    monkeypatch.setattr(settings, "mineru_allow_remote", False)
    assert loader._ai_parse_authorized(authorized) is True  # 授权与总闸无关
    assert loader._ai_parse_authorized(denied) is False
    assert loader._may_use_mineru(authorized) is False  # 总闸关 → 不出网，但仍然入库

    monkeypatch.setattr(settings, "mineru_allow_remote", True)
    assert loader._may_use_mineru(authorized) is True
    assert loader._may_use_mineru(denied) is False


def test_unpublished_or_missing_flag_is_not_authorized():
    assert loader._ai_parse_authorized({"status": 0, "allow_ai_parse": 1}) is False
    assert loader._ai_parse_authorized({}) is False
    assert loader._ai_parse_authorized({"status": 1}) is False  # 字段缺失 = 未授权


# ---------------------------------------------------------------- 成功 + 缓存


def test_success_caches_and_reuses(tmp_path, enabled, monkeypatch):
    calls: list = []

    def fake_run(args, timeout):
        calls.append(args)
        out_dir = Path(args[args.index("-o") + 1])
        (out_dir / "note.md").write_text("# 标题\n\n正文内容。", encoding="utf-8")
        # 顺带写个图片资产：只有 .md 才算正文
        (out_dir / "img.jpg").write_bytes(b"jpeg")
        return subprocess.CompletedProcess(args=args, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(mineru_client, "_run_cli", fake_run)
    p = _pdf(tmp_path)

    first = mineru_client.parse_to_markdown(p, allow_remote=True)
    assert first is not None and first.startswith("# 标题")
    assert len(calls) == 1
    assert "--pages" in calls[0]  # 显式限定页数，别把整本传上去

    second = mineru_client.parse_to_markdown(p, allow_remote=True)
    assert second == first
    assert len(calls) == 1, "第二次必须命中缓存，不能重复上传"


def test_cache_filename_carries_parser_dimension(tmp_path, enabled):
    path = mineru_client.cache_path("abc123")
    assert path.name == "abc123.mineru-api.md"


# ---------------------------------------------------------------- 降级路径


def test_cli_receives_absolute_path(tmp_path, enabled, monkeypatch):
    """子进程 cwd 是临时目录，传相对路径会解析失败并静默回落 —— 必须传绝对路径。"""
    seen: list = []

    def fake_run(args, timeout):
        seen.append(args)
        out_dir = Path(args[args.index("-o") + 1])
        (out_dir / "note.md").write_text("# 标题", encoding="utf-8")
        return subprocess.CompletedProcess(args=args, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(mineru_client, "_run_cli", fake_run)
    _pdf(tmp_path, "note.pdf")  # 文件必须真实存在，否则连不上游
    monkeypatch.chdir(tmp_path)  # 故意制造「相对路径」的上下文

    assert mineru_client.parse_to_markdown("note.pdf", allow_remote=True) is not None
    assert Path(seen[0][1]).is_absolute()


def test_ocr_flag_only_for_scanned_pdf(tmp_path, enabled, monkeypatch):
    """有文字层不开 OCR（开了会把公式重识别成纯文本）；扫描件才开。"""
    import pymupdf

    seen: list = []

    def fake_run(args, timeout):
        seen.append(args)
        out_dir = Path(args[args.index("-o") + 1])
        (out_dir / "x.md").write_text("# 内容", encoding="utf-8")
        return subprocess.CompletedProcess(args=args, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(mineru_client, "_run_cli", fake_run)
    monkeypatch.setattr(settings, "mineru_ocr", True)

    text_pdf = tmp_path / "text.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 100), "real text layer here, no ocr needed")
    doc.save(str(text_pdf))
    doc.close()
    mineru_client.parse_to_markdown(text_pdf, allow_remote=True)
    assert "--ocr" not in seen[-1]

    scan_pdf = tmp_path / "scan.pdf"
    doc = pymupdf.open()
    doc.new_page().draw_rect(pymupdf.Rect(50, 50, 200, 200))  # 只有图形，没有文字层
    doc.save(str(scan_pdf))
    doc.close()
    mineru_client.parse_to_markdown(scan_pdf, allow_remote=True)
    assert "--ocr" in seen[-1]


def test_nonzero_exit_degrades(tmp_path, enabled, monkeypatch):
    monkeypatch.setattr(
        mineru_client,
        "_run_cli",
        lambda args, timeout: subprocess.CompletedProcess(
            args=args, returncode=2, stdout="", stderr="quota exceeded"
        ),
    )
    assert mineru_client.parse_to_markdown(_pdf(tmp_path), allow_remote=True) is None


def test_missing_markdown_degrades(tmp_path, enabled, monkeypatch):
    def fake_run(args, timeout):
        out_dir = Path(args[args.index("-o") + 1])
        (out_dir / "img.jpg").write_bytes(b"x")
        return subprocess.CompletedProcess(args=args, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(mineru_client, "_run_cli", fake_run)
    assert mineru_client.parse_to_markdown(_pdf(tmp_path), allow_remote=True) is None


def test_timeout_returns_none(enabled, monkeypatch):
    def boom(*a, **k):
        raise subprocess.TimeoutExpired(cmd="mineru-open-api", timeout=1)

    monkeypatch.setattr(mineru_client.subprocess, "run", boom)
    assert mineru_client._run_cli(["extract"], timeout=1) is None


def test_non_pdf_never_uploaded(tmp_path, enabled, monkeypatch):
    called: list = []
    monkeypatch.setattr(mineru_client, "_run_cli", lambda *a, **k: called.append(a))
    docx = tmp_path / "note.docx"
    docx.write_bytes(b"PK\x03\x04")
    assert mineru_client.parse_to_markdown(docx, allow_remote=True) is None
    assert called == []


# ---------------------------------------------------------------- 子进程环境


def test_subprocess_env_strips_proxy(monkeypatch):
    """国内 CDN 走代理会 TLS 握手失败 —— 子进程环境必须清掉代理变量。"""
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7897")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:7897")
    monkeypatch.setattr(settings, "mineru_token", "sk-test-token")

    env = mineru_client._subprocess_env()

    assert "HTTPS_PROXY" not in env and "HTTP_PROXY" not in env
    assert env["MINERU_TOKEN"] == "sk-test-token"
    assert "mineru.net" in env["NO_PROXY"]
    assert env["MINERU_TELEMETRY_DISABLED"] == "1"


# ---------------------------------------------------------------- 与 documents 的衔接


def test_extract_document_falls_back_without_consent(tmp_path):
    """没授权时走本地 pypdf，格式标 text。"""
    import pymupdf

    p = tmp_path / "plain.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 100), "hello world from local parser")
    doc.save(str(p))
    doc.close()

    text, fmt = documents.extract_document(p, allow_remote=False)
    assert fmt == "text"
    assert "hello world" in text


def test_extract_document_uses_markdown_when_consented(tmp_path, monkeypatch):
    p = tmp_path / "x.pdf"
    p.write_bytes(b"%PDF-1.4 stub")
    monkeypatch.setattr(mineru_client, "parse_to_markdown", lambda *a, **k: "# 章\n\n内容")

    text, fmt = documents.extract_document(p, allow_remote=True)
    assert fmt == "markdown"
    assert text.startswith("# 章")


def test_extract_text_keeps_old_signature(tmp_path):
    """旧签名只返回正文，不能因为加了格式就破坏既有调用方。"""
    import pymupdf

    p = tmp_path / "old.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 100), "legacy call still works")
    doc.save(str(p))
    doc.close()

    assert "legacy call still works" in documents.extract_text(p)


# ---------------------------------------------------------------- 切块


def test_markdown_format_splits_by_header():
    body = "# 顶层\n\n## 第一节\n\n" + "甲" * 60 + "\n\n## 第二节\n\n" + "乙" * 60
    doc = Document(
        page_content=body,
        metadata={
            "source_type": "note",
            "file_name": "lecture.pdf",  # 文件名不是 .md，靠 content_format 判定
            "content_format": "markdown",
        },
    )

    chunks = splitter.split_documents([doc])

    assert len(chunks) >= 2
    assert any(c.metadata.get("h2") == "第一节" for c in chunks)
    assert any("第二节" in c.page_content for c in chunks)


def test_plain_text_does_not_use_header_splitter():
    """content_format=text 时保持逐字切分，不能被当成 Markdown。"""
    doc = Document(
        page_content="## 这不是标题\n\n" + "丙" * 800,
        metadata={"source_type": "note", "file_name": "x.pdf", "content_format": "text"},
    )

    chunks = splitter.split_documents([doc])

    assert len(chunks) >= 2  # 800 字超过 chunk_size=500，说明走的是递归切分
    assert all("h2" not in c.metadata for c in chunks)
