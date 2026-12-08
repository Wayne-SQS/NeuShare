"""DeepSeek LLM via OpenAI-compatible interface.

思考模式（2026-11 官方口径）：
  - 开关是 OpenAI 格式的 extra_body={"thinking": {"type": "enabled"|"disabled"}}；
  - 强度用 reasoning_effort="low"|"high"|"max"；
  - 思考模式不支持 temperature / presence_penalty / frequency_penalty（传了不报错但无效）；
  - 带 tools 时 reasoning_content 必须逐轮回传，否则 400——由 LangGraph 内部消息序列
    保证（历史会话只存 role/content，不掺 reasoning，不会把旧轮次的 CoT 带进来）。
"""
from langchain_openai import ChatOpenAI
from app.config import settings


def get_llm(
    thinking: bool = False,
    reasoning_effort: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
) -> ChatOpenAI:
    """api_key 为 None/空 时用平台 Key；传了就用用户自己的（BYOK）。
    model 用于备用模型（ModelFallbackMiddleware），默认用 settings 里的主模型。

    注意：agent 实例按 key 指纹缓存（见 graph.get_agent），这里不做全局缓存——
    否则两个用户会共用同一个模型实例，Key 互相串。
    """
    base_url = settings.deepseek_base_url.rstrip("/") + "/v1"
    effort = reasoning_effort or settings.deepseek_reasoning_effort
    extra_body = {"thinking": {"type": "enabled" if thinking else "disabled"}}
    kwargs: dict = {
        "model": model or settings.deepseek_model,
        "api_key": (api_key or settings.deepseek_api_key),
        "base_url": base_url,
        "streaming": True,
        # 流式也要 usage，否则拿不到 token 计数（OpenAI 兼容接口的 stream_options）
        "stream_usage": True,
        "extra_body": extra_body,
    }
    if thinking:
        kwargs["reasoning_effort"] = effort
    else:
        # 非思考模式才允许 temperature；思考模式传了也无效，干脆不传
        kwargs["temperature"] = 0.3
    return ChatOpenAI(**kwargs)
