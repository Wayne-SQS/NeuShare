# NeuShare — 东北大学校园学习资料分享平台

> 全栈项目：Vue 3 Web 端 + Python FastAPI 后端 + AI 智能体服务 + HarmonyOS 移动端
>
> ⚠️ Spring Boot 后端已于 2026-11-18 退役，现全部为 Python 后端（FastAPI）。

---

## 项目简介

东北大学软件学院学习资料分享平台。学生/教师可上传、搜索、浏览、评论、点赞、收藏课程资料，管理员审核资源和用户管理。

### 三端架构

```
        ┌──────────────────────────────────────────────┐
        │              NeuShare Platform               │
        ├──────────────┬──────────────┬────────────────┤
        │  🌐 Web      │  🐍 API      │  🤖 AI         │
        │  Vue 3       │  FastAPI     │  LangGraph     │
        │  :3000       │  :8080       │  :8000         │
        └──────────────┴──────────────┴────────────────┘
                        │              │
                    🗄️ MySQL 8    🗄️ MySQL 8 + FAISS
```

| 端 | 技术栈 | 说明 |
|----|--------|------|
| **Web 前端** | Vue 3 + Vite 5 + Element Plus + Pinia + ECharts | SPA 应用，用户端 + 管理后台 + AI 悬浮窗 |
| **后端 API** | FastAPI + SQLAlchemy 2.0 (asyncmy) + JWT | RESTful，89 个端点，与旧 Spring 后端契约 100% 兼容 |
| **AI 服务** | FastAPI + LangGraph 1.x + LangChain 1.x + FAISS | RAG 学伴、联网检索、BYOK、SSE 流式输出 |
| **移动端** | HarmonyOS NEXT + ArkUI + ArkTS | 鸿蒙原生，3 层 HAR 架构，5 级断点 |
| **数据库** | MySQL 8 | 16 张表，预置种子数据 |

---

## 快速开始

> 后端不再内置任何默认口令：启动前必须提供 `MYSQL_PASSWORD` 与 `JWT_SECRET` 两个环境变量（`JWT_SECRET` 长度需 ≥ 32 字节，**主后端与 AI 服务必须同值**）。BYOK 还需要 `AI_KEY_ENCRYPT_SECRET`。

```bash
# 0. 配置环境变量（任选其一）
cp neushare-backend-py/.env.example neushare-backend-py/.env   # 主后端
cp neushare-ai/.env.example neushare-ai/.env                   # AI 服务
# 或一次性用 docker compose（根目录 .env：MYSQL_ROOT_PASSWORD / JWT_SECRET / AI_KEY_ENCRYPT_SECRET）

# 数据库：MySQL 8 建库后执行 sql/init.sql（建表 + 种子数据）
mysql -uroot -p < sql/init.sql
mysql -uroot -p neushare < sql/migration_V5V6V7_for_python_backend.sql   # V5/V6/V7 增量（幂等）

# 主后端 (Python 3.11+)
cd neushare-backend-py
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8080      # → localhost:8080
python -m pytest tests/contract -q             # 契约回归（需先起一个实例并灌种子数据）

# AI 服务 (Python 3.11+)
cd neushare-ai
pip install -r requirements.txt
uvicorn app.main:app --port 8000               # → localhost:8000
python -m pytest tests -q                      # 护栏测试，不需要 API key

# Web 前端
cd neushare-frontend
npm install && npm run dev        # → localhost:3000

# 鸿蒙 App
# DevEco Studio 打开项目根目录 → Sync → Run
```

### 上线部署

生产形态、加固项与验收步骤见 **[docs/09-上线检查清单.md](docs/09-上线检查清单.md)**：

| 主题 | 入口 |
|---|---|
| 一键起全栈（MySQL + Redis + 后端 + AI + 前端） | `docker compose up -d --build` |
| HTTPS / 证书 / HSTS | [deploy/README.md](deploy/README.md)（`deploy/nginx.tls.conf` + `gen-selfsigned`） |
| 数据库迁移（带版本表，可重跑） | `python -m tools.migrate status` / `up` |
| 健康检查 / Prometheus 指标 | `GET /health`（DB 掉线返回 503）、`GET /metrics` |
| 备份 / 恢复 | `scripts/backup_db.ps1`、`scripts/backup_db.sh`、`scripts/restore_db.ps1` |
| CI（lint + 单测 + 契约 + 构建） | `.github/workflows/ci.yml` |

已内置的上线加固：登录限流与账号锁定、上传/请求体大小上限、写接口 `Idempotency-Key`、
JWT 吊销（登出/改密）、结构化日志 + `X-Request-ID`、多 worker + 计数校准互斥锁。

---

## 功能矩阵

| 功能 | Web | 鸿蒙 | 说明 |
|------|:---:|:----:|------|
| 资源浏览/搜索 | ✅ | ✅ | 分类 · 关键词 · 热门 · 排序 |
| 资源上传 | ✅ | ✅ | 链接分享 + 分类标签 |
| 用户注册/登录 | ✅ | ✅ | JWT + BCrypt |
| 评论系统 | ✅ | ✅ | 树形评论 + 回复 |
| 点赞/收藏 | ✅ | ✅ | 防重复 + 定时校准 |
| 关注系统 | ✅ | — | 用户关注/取关 |
| 通知系统 | ✅ | — | 审核结果 · 回复 · 点赞 · 关注 |
| 个人中心 | ✅ | ✅ | 资料 · 资源 · 收藏 · 历史 |
| 管理后台 | ✅ | — | 仪表板 · 审核 · 用户 · 轮播图 |
| 学习社区 | — | ✅ | 发帖 · 点赞 · 收藏 · 热门 |
| 考研指南 | — | ✅ | 报名流程 · 科目攻略 |
| AI 模型对比 | — | ✅ | 10 款大模型价格 + 评分 |
| 身份卡片 | — | ✅ | 年级设置 + 课程推荐 |
| 多设备适配 | ✅ | ✅ | Phone · Tablet · Desktop 5 级断点 |
| 意图框架 | — | ✅ | 小艺助手语音搜索 |

---

## 项目结构

```
NeuShare/
├── neushare-frontend/          # Vue 3 Web 前端
│   └── src/
│       ├── api/                # Axios 请求模块
│       ├── components/         # Header, Footer, ResourceCard, Sidebar
│       ├── views/              # Home, ResourceDetail, Upload, Login
│       │   ├── profile/        # ProfileInfo, MyResources, MyFavorites
│       │   └── admin/          # Dashboard, Audit, UserManage, BannerManage
│       ├── router/             # Vue Router + beforeEach 守卫
│       ├── store/              # Pinia 状态管理
│       └── utils/              # 常量 · 格式化 · 课程数据
│
├── neushare-backend-py/        # Python 主后端（FastAPI, :8080）
│   ├── app/api/v1/             # 15 个路由模块，89 个端点
│   ├── app/services/           # 业务逻辑（含 V5/V6 结构化检索）
│   ├── app/models/ · db/       # SQLAlchemy 模型 · 异步会话
│   ├── app/core/               # 配置 · 鉴权 · 响应信封 · 异常处理器
│   ├── tests/contract/         # 147 条契约用例 + 由旧后端采集的黄金基准
│   └── tools/                  # capture_golden（重新基线化的唯一入口）
│
├── neushare-ai/                # AI 智能体服务（FastAPI + LangGraph, :8000）
│   ├── app/agent/              # LangGraph 图 · 工具 · 护栏
│   ├── app/auth/ db/ ingestion/# JWT 互通 · 会话持久化 · FAISS 向量入库
│   └── tests/                  # 护栏测试（无 key 可跑）
│
├── sql/                        # 建表 init.sql + 各版本迁移
│
├── common/                     # 鸿蒙公共 HAR
│   └── src/main/ets/
│       ├── theme/              # ColorTokens · AppTheme (亮靛蓝/暗黑白双主题)
│       ├── components/         # GlassCard · ColorDot · TypeTag · EmptyState · Skeleton
│       ├── network/            # HttpClient · AuthStore
│       └── utils/              # BreakpointSystem (5级断点) · ResourceTypeUtils
│
├── entry/                      # 鸿蒙应用入口
│   └── src/main/ets/
│       ├── pages/              # 22 个页面（Index 内含 4 个 Tab 子组件）
│       ├── components/         # ResourceCard · BannerSwiper · CategoryCard
│       ├── services/           # ResourceService · FavoriteService · CommunityService
│       ├── models/ api/ data/  # 数据模型 + API 层 + 本地数据
│       └── entryability/       # EntryAbility (意图 + 断点 + 沉浸式状态栏)
│
├── docs/                       # 设计文档
│   ├── 01–06-*.md              # 需求/功能/拓展/智能体方案/产品视角/OSS 迁移
│   ├── 07-后端Python化迁移计划.md
│   ├── 08-网课资源清单.md
│   ├── 配色美化方案.md          # 亮色靛蓝毛玻璃 / 深色极简黑白
│   ├── HarmonyOS-一次开发多端部署-UI设计教程.md
│   ├── HarmonyOS-功能开发教程.md
│   └── 历史/                   # 已完成阶段的日志与计划（只存档）
│
└── AGENTS.md                   # 助手开发指南：架构 / 命令 / API 清单 / 关键约定
```

> `CLAUDE.md` 只剩一行 `@AGENTS.md` 引用，给 Claude Code 用；内容统一维护在 `AGENTS.md`。

---

## 设计系统（2026-06-13 重构）

### 亮色主题 — 靛蓝毛玻璃
- **主色** `#4A6BFF` 清爽靛蓝
- **辅色** 粉 `#FF8FB1` · 黄 `#FFD93D` · 绿 `#6BCB77` · 青 `#00C2CB`
- **背景** `#F4F7FF` 淡蓝白 · 卡片 `#FFFFFFB8` 毛玻璃
- **质感** 多彩渐变 + backdropBlur(40) + 小圆点装饰

### 深色主题 — 极简黑白
- **唯一强调色** `#FFFFFF` 纯白
- **背景** `#0E0E10` 极深灰 · 卡片 `#1C1C1F`
- **零彩色** 全靠白色强度/加粗/边框/小圆点区分层级

> 详细规范见 `docs/配色美化方案.md`

---

## 安全

- JWT 鉴权 + 角色权限（user / admin）
- BCrypt 密码加密
- 资源归属校验（非上传者/管理员不可操作）
- CORS 限制 localhost 来源
- 敏感配置环境变量注入
- 防重复点赞/关注（唯一约束）

---

## License

MIT © NEU Software College
