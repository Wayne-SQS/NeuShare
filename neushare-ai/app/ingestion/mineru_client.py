"""MinerU 云端解析客户端（``mineru-open-api`` CLI，v0.5.x）。

为什么是「子进程 + 单二进制」而不是 pip 依赖
--------------------------------------------
本地跑 MinerU 要装布局/公式/OCR 模型，约 2~3 GB，会把本服务 2 GB 的镜像翻一倍；
官方 API 是一条 7.5 MB 的 Go 单二进制、零 Python 依赖，随镜像拷进去即可。
代价是文件要上传第三方，所以下面的第 1 条约束最重要。

三条硬约束（全部朝「宁可不用，也不能错」的方向）
------------------------------------------------
1. **版权**：只有调用方显式传 ``allow_remote=True``（= 上传者已授权）才会上传。
   默认 False；任何遗漏都退化成「不解析」，不可能悄悄把课件传到外网。
2. **缓存**：按 ``sha256(文件内容)`` 缓存 Markdown。VLM 约 10 s/页，
   一份 60 页课件要 10 分钟；缓存后 rebuild 不重复上传、不重复付费。
3. **降级**：无 CLI / 无 token / 超时 / 退出码非 0 / 没产出 .md → 一律返回 ``None``，
   由调用方回落本地 pypdf / OCR。解析失败绝不让整次索引挂掉。

踩过的坑：MinerU 的 CDN 与 API 都是国内域名，**走本机 Clash 代理会 TLS 握手失败**
（实测直连 200、走 127.0.0.1:7897 报 schannel handshake failed），
所以子进程环境里必须清掉 HTTP(S)_PROXY 并给 mineru 域名设 NO_PROXY。
"""
from __future__ import annotations

import hashlib
import logging
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from app.config import settings

log = logging.getLogger("mineru")

# 官方 Windows / Linux 安装器的默认落点；PATH 里找不到时按这个兜底
_DEFAULT_PATHS = (
    Path.home() / ".mineru" / "bin" / "mineru-open-api.exe",
    Path.home() / ".mineru" / "bin" / "mineru-open-api",
)

# 这些域名必须直连：走代理会 TLS 握手失败（见模块注释）
_NO_PROXY_HOSTS = (
    "mineru.net,cdn-mineru.openxlab.org.cn,openxlab.org.cn,localhost,127.0.0.1"
)


def mineru_cli_path() -> str | None:
    """定位 CLI：显式配置 > PATH > 官方安装器默认落点。"""
    configured = (settings.mineru_cli or "").strip()
    if configured:
        return configured if Path(configured).exists() else None
    found = shutil.which("mineru-open-api")
    if found:
        return found
    for candidate in _DEFAULT_PATHS:
        if candidate.exists():
            return str(candidate)
    return None


def available() -> bool:
    """CLI 与 token 都在才算可用；缺一个就整体降级成本地解析。"""
    return bool(mineru_cli_path()) and bool((settings.mineru_token or "").strip())


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def cache_path(file_sha: str) -> Path:
    """缓存文件名带 parser 维度：换了后端/模型不会串用旧结果。"""
    return Path(settings.parse_cache_dir) / f"{file_sha}.mineru-api.md"


def _subprocess_env() -> dict:
    """给子进程一份干净环境：注入 token、绕开代理、关掉遥测。"""
    blocked = {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"}
    env = {k: v for k, v in os.environ.items() if k.upper() not in blocked}
    env["MINERU_TOKEN"] = (settings.mineru_token or "").strip()
    env["NO_PROXY"] = _NO_PROXY_HOSTS
    env["no_proxy"] = _NO_PROXY_HOSTS
    env["MINERU_TELEMETRY_DISABLED"] = "1"
    return env


def _run_cli(args: list[str], timeout: int):
    """执行 CLI；超时/异常都返回 None（单测直接 monkeypatch 这个函数）。"""
    cli = mineru_cli_path()
    if not cli:
        return None
    try:
        return subprocess.run(
            [cli, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=_subprocess_env(),
            cwd=tempfile.gettempdir(),
        )
    except subprocess.TimeoutExpired:
        log.warning("MinerU 解析超时（%s s），降级本地解析", timeout)
        return None
    except Exception as exc:  # noqa: BLE001
        log.warning("MinerU 调用失败，降级本地解析: %s", exc)
        return None


def _page_count(path: Path) -> int:
    try:
        import pymupdf

        with pymupdf.open(str(path)) as doc:
            return int(doc.page_count)
    except Exception:  # noqa: BLE001 —— 读不出页数就交给默认页数上限
        return 0


def _has_text_layer(path: Path, probe_pages: int = 3) -> bool:
    """前几页里有真实文字层吗？决定要不要开 OCR。

    实测教训：对**有文字层**的 PDF 强制 ``--ocr``，字数会从 7995 掉到 3694 ——
    OCR 把公式重新识别成了纯文本，反而丢结构。所以 OCR 只该给扫描件用。

    判断不出来时返回 True（= 不开 OCR）：更便宜，而且真要是扫描件，
    MinerU 会返回空正文 → 上层回落本地 OCR，仍然有兜底。
    """
    try:
        import pymupdf

        with pymupdf.open(str(path)) as doc:
            for index, page in enumerate(doc):
                if index >= probe_pages:
                    break
                if len((page.get_text() or "").strip()) >= 20:
                    return True
        return False
    except Exception:  # noqa: BLE001
        return True


def _page_range(path: Path) -> str | None:
    """算 ``--pages 1-N``：不超过官方 200 页上限，也不超过配置的页数上限。"""
    limit = int(settings.mineru_max_pages)
    if limit <= 0:
        limit = 200
    limit = min(limit, 200)
    count = _page_count(path)
    end = min(count, limit) if count else limit
    return f"1-{end}" if end >= 1 else None


def _pick_markdown(root: Path) -> Path | None:
    """MinerU 会把 Markdown 和抽出的图片一起写进输出目录，只取 .md。

    多份时取体积最大的：那是正文，其余通常是元数据/中间文件。
    """
    candidates = [p for p in root.rglob("*.md") if p.is_file()]
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_size)


def _write_cache(dest: Path, text: str) -> None:
    """原子写缓存；失败只记日志，绝不因为写不了缓存而丢掉本次解析结果。"""
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, dest)
    except Exception as exc:  # noqa: BLE001
        log.warning("解析缓存写入失败（不影响本次结果）: %s", exc)


def parse_to_markdown(
    path: str | Path,
    *,
    allow_remote: bool = False,
    max_pages: int | None = None,
) -> str | None:
    """把一份 PDF 解析成 Markdown；不满足条件或失败都返回 ``None``。

    ``allow_remote`` 是版权闸门，**默认 False**：调用方必须拿到上传者的明确授权
    才传 True。这里不做任何「自动判断能不能传」的聪明事。
    """
    if not allow_remote:
        return None
    # 必须转绝对路径：子进程的 cwd 是临时目录，相对路径在那里根本不存在
    # （实测过：传 "..\uploads\x.pdf" 时 CLI 报 open ... no such file，静默回落本地）
    p = Path(path).resolve()
    if not p.is_file() or p.suffix.lower() != ".pdf":
        return None
    if not available():
        return None

    file_sha = _sha256_file(p)
    cached = cache_path(file_sha)
    if cached.exists():
        try:
            text = cached.read_text(encoding="utf-8")
            if text.strip():
                log.info("命中解析缓存：%s", p.name)
                return text
        except Exception:  # noqa: BLE001 —— 缓存坏了就当没有，重新解析
            log.warning("解析缓存不可读，重新解析: %s", cached.name)

    pages = f"1-{max_pages}" if max_pages else _page_range(p)
    with tempfile.TemporaryDirectory(prefix="mineru-") as tmp:
        args = [
            "extract",
            str(p),
            "--format",
            "md",
            "-o",
            tmp,
            "--timeout",
            str(settings.mineru_timeout_seconds),
            "--model",
            settings.mineru_model,
        ]
        if pages:
            args += ["--pages", pages]
        # OCR 只给扫描件：有文字层的 PDF 让 MinerU 直接读文字层，结构保留得更完整
        if settings.mineru_ocr and not _has_text_layer(p):
            args.append("--ocr")

        result = _run_cli(args, timeout=settings.mineru_timeout_seconds + 60)
        if result is None:
            return None
        if result.returncode != 0:
            log.warning(
                "MinerU 退出码 %s：%s",
                result.returncode,
                (result.stderr or result.stdout or "")[:400],
            )
            return None

        md_file = _pick_markdown(Path(tmp))
        if md_file is None:
            log.warning("MinerU 没有产出 Markdown：%s", p.name)
            return None
        try:
            text = md_file.read_text(encoding="utf-8", errors="replace")
        except Exception as exc:  # noqa: BLE001
            log.warning("读取 MinerU 结果失败：%s", exc)
            return None
        if not text.strip():
            return None

    _write_cache(cached, text)
    log.info("MinerU 解析完成：%s（%s 字）", p.name, len(text))
    return text
