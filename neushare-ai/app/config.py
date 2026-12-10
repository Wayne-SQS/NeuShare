"""Configuration loaded from environment / .env.

JWT_SECRET must match the main FastAPI backend's value at runtime so tokens
issued there validate here. There is no fallback: a missing secret fails startup.
"""
import os
import logging
from pathlib import Path
from urllib.parse import quote_plus
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent  # .../neushare-ai
load_dotenv(BASE_DIR / ".env")

log = logging.getLogger("config")
# 安全红线：JWT_SECRET 只从环境变量读，绝不提供硬编码 fallback。
# 这个仓库是公开的，历史上曾把明文密钥写进 config.py / .env.example / 计划文档。
# 缺配置时启动即失败，比「悄悄用一个人尽皆知的密钥验签」安全得多。
if not os.getenv("JWT_SECRET"):
    raise RuntimeError(
        "JWT_SECRET 未配置。请在 .env 中设置，并与主后端使用同一值（HS256/384/512）。"
    )
if not os.getenv("DEEPSEEK_API_KEY"):
    log.warning("DEEPSEEK_API_KEY env not set; LLM calls will fail until configured.")


def _get(key, default=None):
    v = os.getenv(key)
    return v if v not in (None, "") else default


class Settings:
    # ---- LLM (DeepSeek) ----
    deepseek_api_key = _get("DEEPSEEK_API_KEY", "")
    deepseek_base_url = _get("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
    deepseek_model = _get("DEEPSEEK_MODEL", "deepseek-flash")

    # ---- 思考模式（DeepSeek OpenAI 格式：extra_body={"thinking": {"type": ...}}）----
    # 思考模式默认开启、effort 默认 high，且不支持 temperature。
    # 这里默认关闭，由前端每轮显式选择，避免每轮都付 CoT 的延迟与费用。
    deepseek_thinking_default = _get("DEEPSEEK_THINKING_DEFAULT", "false").lower() == "true"
    # low / high / max（服务端会把 minimal/medium 等映射到三档）
    deepseek_reasoning_effort = _get("DEEPSEEK_REASONING_EFFORT", "high")

    # ---- Embedding ----
    embedding_provider = _get("EMBEDDING_PROVIDER", "local")
    embedding_model_name = _get("EMBEDDING_MODEL_NAME", "BAAI/bge-small-zh-v1.5")
    zhipu_api_key = _get("ZHIPU_API_KEY", "")
    zhipu_embedding_model = _get("ZHIPU_EMBEDDING_MODEL", "embedding-3")

    # ---- JWT ----
    jwt_secret = _get("JWT_SECRET") or ""

    # ---- MySQL ----
    mysql_host = _get("MYSQL_HOST", "127.0.0.1")
    mysql_port = int(_get("MYSQL_PORT", "3307"))
    mysql_user = _get("MYSQL_USER", "root")
    mysql_password = _get("MYSQL_PASSWORD", "")
    mysql_db = _get("MYSQL_DB", "neushare")

    # ---- 主后端地址（search_resources 工具用）。Java 后端已于 2026-11-18 退役，
    #      端口仍是 8080。旧的 JAVA_BACKEND_URL 仍兼容，新配置请用 BACKEND_URL。 ----
    backend_url = (_get("BACKEND_URL") or _get("JAVA_BACKEND_URL", "http://localhost:8080")).rstrip("/")

    # ---- Service ----
    ai_service_port = int(_get("AI_SERVICE_PORT", "8000"))
    vectorstore_dir = str((BASE_DIR / _get("VECTORSTORE_DIR", "./vectorstore")).resolve())
    uploads_dir = str((BASE_DIR / _get("UPLOADS_DIR", "../uploads")).resolve())
    rate_limit_per_minute = int(_get("RATE_LIMIT_PER_MINUTE", "10"))
    # 可选：与主后端共用同一个 Redis，使 AI 限流在多 worker 下也生效。
    # 留空则退化为「每个进程各自计数」。
    redis_url = _get("REDIS_URL", "")
    # 前端 dev 端口是 3000（vite.config.js），允许用 env 覆盖部署域名
    cors_origins = _get(
        "CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000"
    )

    # ---- 站内检索（2026-12）----
    # 归一化 embedding 下 FAISS 返回的是 L2 距离（越小越相关）。
    # 超过这个值就标 relevance=low，让模型引用时说明不确定；不直接丢弃片段，
    # 避免阈值误伤导致「明明有资料却说平台没收录」。想关掉就设一个很大的值。
    retrieval_low_confidence_distance = float(
        _get("RETRIEVAL_LOW_CONFIDENCE_DISTANCE", "1.15")
    )
    # 出题比回答更怕跑题：回答可以「引用低相关片段并标注不确定」，
    # 而题目一旦从无关笔记挖空，用户看到的就是一道错题，所以这里用更严的阈值。
    quiz_max_distance = float(_get("QUIZ_MAX_DISTANCE", "0.85"))
    # 是否索引「没有挂到任何资源上的文件」：生产默认关闭。
    # 上传失败残留、已删除资源的文件都会留在 uploads 里，索引它们等于把
    # 用户看不到的内容塞进知识库，引用卡片也没有可跳转的资源。
    index_unlinked_notes = _get("INDEX_UNLINKED_NOTES", "false").lower() == "true"

    # ---- 扫描件 OCR（2026-12）----
    # 手机拍的课件 / 扫描版 PDF 没有文字层，抽出来是空的，只能光栅化后跑 OCR。
    ocr_enabled = _get("OCR_ENABLED", "true").lower() == "true"
    ocr_max_pages = int(_get("OCR_MAX_PAGES", "20"))  # 一份几百页的扫描件别整本 OCR
    ocr_dpi = int(_get("OCR_DPI", "200"))

    # ---- 课件解析（MinerU 云端，2026-12）----
    # 版权红线分两层，别再混在一起：
    #   ① **进不进知识库**由发布者逐份决定（resource.allow_ai_parse），代码里见
    #      loader._ai_parse_authorized；未授权 → 正文整份不索引，走原来的关键词检索。
    #   ② **进库时用不用云端**由下面这个运维总开关决定；关掉后已授权的资料
    #      照样用本地 pypdf / OCR 入库，只是不把文件传给第三方。
    # 所以这个开关默认 false 并不影响功能：授权资料的正文仍然会入库。
    mineru_allow_remote = _get("MINERU_ALLOW_REMOTE", "false").lower() == "true"
    # CLI 路径；留空则自动探测 PATH 与官方安装器默认落点 ~/.mineru/bin
    mineru_cli = _get("MINERU_CLI", "")
    mineru_token = _get("MINERU_TOKEN", "")
    # vlm（默认，公式/表格/双栏效果好，约 10 s/页）| pipeline（快，传统版面+OCR 管线）
    mineru_model = _get("MINERU_MODEL", "vlm")
    # 轮询等待总时长（官网单文件默认 300 s，这里给足余量）
    mineru_timeout_seconds = int(_get("MINERU_TIMEOUT", "600"))
    # 单份课件最多解析多少页：官网 extract 上限 200 页，这里默认更保守。
    # 设为 0 或负数 = 不设上限（仍受官网 200 页约束）。
    mineru_max_pages = int(_get("MINERU_MAX_PAGES", "60"))
    # 扫描件没有文字层，不开 OCR 会解析出空白页；打开的代价只是慢
    mineru_ocr = _get("MINERU_OCR", "true").lower() == "true"
    # 解析结果缓存（按 文件sha256.md 命名）。**必须持久化**：VLM 约 10 s/页，
    # 没有缓存的话每次 /ai/index/rebuild 都要重新上传+重新付费。
    parse_cache_dir = str((BASE_DIR / _get("PARSE_CACHE_DIR", "./parse_cache")).resolve())

    # ---- 跨会话长期记忆 ----
    # 总开关：关掉后既不召回也不提取（历史数据保留，随时可再打开）
    memory_enabled = _get("MEMORY_ENABLED", "true").lower() == "true"
    # 单独关提取：每轮少一次 LLM 调用，但仍保留召回
    memory_extract_enabled = _get("MEMORY_EXTRACT_ENABLED", "true").lower() == "true"
    # 每轮注入 system prompt 的记忆条数上限
    memory_recall_limit = int(_get("MEMORY_RECALL_LIMIT", "8"))

    # ---- BYOK（用户自带 Key）----
    # 关掉后一律用平台 Key，不再每轮向主后端取用户 Key
    byok_enabled = _get("BYOK_ENABLED", "true").lower() == "true"
    # 用户 Key 缓存秒数：太短会每轮打主后端，太长改了 Key 不生效
    byok_ttl_seconds = int(_get("BYOK_TTL_SECONDS", "60"))

    # ---- 中间件栈（见 docs/10-智能体中间件设计.md）----
    # 输入合法性判断（before_agent）
    guard_enabled = _get("GUARD_ENABLED", "true").lower() == "true"
    # 语义层分类器默认关：多一次 LLM 调用，规则层已覆盖绝大多数场景
    guard_block_llm = _get("GUARD_BLOCK_LLM", "false").lower() == "true"
    # 敏感信息：SECRET（Key/密码）拦截；PII（证件/手机/银行卡/邮箱）脱敏
    secret_block_enabled = _get("SECRET_BLOCK_ENABLED", "true").lower() == "true"
    pii_redact_enabled = _get("PII_REDACT_ENABLED", "true").lower() == "true"
    pii_restore_enabled = _get("PII_RESTORE_ENABLED", "true").lower() == "true"
    # 询问用户（after_model + interrupt）
    ask_user_enabled = _get("ASK_USER_ENABLED", "true").lower() == "true"
    # 单线程最多连续中断次数，防模型反复问
    interrupt_max_per_thread = int(_get("INTERRUPT_MAX_PER_THREAD", "3"))
    # 本轮路由（docs/10 §8）：寒暄直接结束、按分支裁剪工具；关掉即退回改造前行为
    routing_enabled = _get("ROUTING_ENABLED", "true").lower() == "true"
    # 断网重连
    model_max_retries = int(_get("MODEL_MAX_RETRIES", "2"))
    model_fallback_model = _get("MODEL_FALLBACK_MODEL", "deepseek-chat")
    tool_max_retries = int(_get("TOOL_MAX_RETRIES", "2"))
    model_run_limit = int(_get("MODEL_RUN_LIMIT", "8"))
    # 旧工具输出清理（在自研摘要之前先做这层）
    ctx_edit_trigger_tokens = int(_get("CTX_EDIT_TRIGGER_TOKENS", "6000"))
    ctx_edit_keep_tool_uses = int(_get("CTX_EDIT_KEEP_TOOL_USES", "2"))

    # ---- Checkpointer（会话/中断的持久化）----
    # memory = 只在进程内（开发/测试）；sqlite = 落盘，重启后仍能 resume 未决中断
    checkpoint_backend = _get("CHECKPOINT_BACKEND", "memory")
    checkpoint_sqlite_path = _get("CHECKPOINT_SQLITE_PATH", "./data/agent_checkpoints.sqlite")

    # ---- 外部 MCP 服务（docs/10 §9.3）----
    # 默认关：MCP 服务是外部进程，测试/CI 不该被它们拖慢或撑爆工具表。
    # 打开后在 MCP_SERVERS 里按 JSON 配服务；加载失败自动降级成「没有 MCP 工具」。
    mcp_enabled = _get("MCP_ENABLED", "false").lower() == "true"
    mcp_servers = _get("MCP_SERVERS", "")
    mcp_timeout_seconds = int(_get("MCP_TIMEOUT_SECONDS", "30"))

    @property
    def cors_origin_list(self) -> list[str]:
        return [x.strip() for x in self.cors_origins.split(",") if x.strip()]

    @property
    def mysql_url(self) -> str:
        # quote_plus the password so special chars (e.g. '@') don't break URL parsing
        return (
            f"mysql+pymysql://{self.mysql_user}:{quote_plus(self.mysql_password)}"
            f"@{self.mysql_host}:{self.mysql_port}/{self.mysql_db}?charset=utf8mb4"
        )


settings = Settings()
