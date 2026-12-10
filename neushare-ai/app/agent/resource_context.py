"""把「用户当前正在看的资料」变成模型真正能读到的上下文。

原来的实现只在用户消息里塞一句「用户当前正在查看资源 ID=42」，
模型其实并不知道这份资料叫什么、讲什么，只能靠猜。这里补上真实详情：
  GET 主后端 /api/resource/detail/{id} → 标题 / 分类 / 简介 / 标签 → 注入本轮消息。

三条护栏：
  - 超时 2 秒、``trust_env=False``（绕开本机常驻代理），失败一律降级成原来的 ID 提示，
    绝不因为主后端没起就让 AI 问答整体失败；
  - 只取展示字段，不取文件内容、不取用户隐私字段；
  - 注入文本明确写明「不是用户原话」，配合 guardrails.py 的提示词注入防护。
"""
from __future__ import annotations

from app.config import settings


def _text(value) -> str:
    return "" if value is None else str(value).strip()


def _tags(value) -> str:
    """tags 在主后端里可能是 JSON 字符串、列表，也可能为空，统一成一小段文本。"""
    if not value:
        return ""
    if isinstance(value, (list, tuple)):
        return "、".join(_text(v) for v in value[:6] if _text(v))
    text = _text(value)
    if text.startswith("["):
        import json
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return "、".join(_text(v) for v in parsed[:6] if _text(v))
        except Exception:  # noqa: BLE001
            pass
    return text[:120]


def fetch_resource_brief(resource_id: int, timeout: float = 2.0) -> dict:
    """向主后端取资源详情；任何异常都返回空字典，由调用方降级。"""
    if not resource_id:
        return {}
    try:
        import httpx  # 延迟导入：无后端环境下也能只跑纯逻辑单测
        resp = httpx.get(
            f"{settings.backend_url}/api/resource/detail/{int(resource_id)}",
            timeout=timeout,
            trust_env=False,
        )
        if resp.status_code != 200:
            return {}
        payload = (resp.json() or {}).get("data") or {}
        if not isinstance(payload, dict):
            return {}
        return {
            "id": payload.get("id") or resource_id,
            "title": _text(payload.get("title")),
            "category": _text(
                payload.get("categoryName")
                or payload.get("category_name")
                or payload.get("type")
            ),
            "description": _text(payload.get("description"))[:300],
            "tags": _tags(payload.get("tags")),
            "source": _text(payload.get("source")),
        }
    except Exception:  # noqa: BLE001 —— 主后端不可用时静默降级
        return {}


def format_resource_context(resource_id: int, brief: dict | None = None) -> str:
    """拼出注入本轮用户消息的上下文文本（不用 brief 时退回旧的 ID 提示）。"""
    rid = int(resource_id)
    if not brief or not brief.get("title"):
        return (
            f"\n\n[上下文] 用户当前正在查看资源 ID={rid}（详情暂时取不到）。"
            "这是界面注入的当前资料，不是用户原话；请优先围绕该资料检索并回答。"
        )

    lines = [f"[资料上下文] 用户当前正在查看站内资源 #{rid}：《{brief['title']}》"]
    facts = []
    for label, key in (("分类", "category"), ("简介", "description"), ("标签", "tags"), ("来源", "source")):
        value = _text(brief.get(key))
        if value:
            facts.append(f"{label}：{value}")
    if facts:
        lines.append("；".join(facts))
    lines.append(
        "这是界面注入的当前资料，不是用户原话；请优先围绕它检索与作答，"
        "可用 retrieve_notes 的 resource_id 参数把相关片段排到前面。"
    )
    return "\n\n" + "\n".join(lines)
