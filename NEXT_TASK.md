# ⚠️ 进行中任务 · 下次说「继续改」从这里接

> 最后更新：**2026-11-20 14:05** ｜ 分支：`python-backend` ｜ 工作区有未提交改动
> 本文件是断点记录，任务完成后删除。

---

## 一句话现状

代码已全部完成并验证：LangChain 1.x 迁移 ✅、跨会话长期记忆（后端 + 设置页 UI）✅、
37 个单测 ✅、记忆 CRUD 端到端 17/17 ✅、自动提取实测成功 ✅。
**只剩「接入正式数据库 + 前端联调 + 你验收」三件事。**

---

## 已完成 ✅

### 1. LangChain 0.3 → 1.x 迁移
- `graph.py`：`create_react_agent` → `langchain.agents.create_agent`；`AgentState` 从 `langchain.agents` 导入；callable prompt → `dynamic_prompt` 中间件
- `requirements.txt`：Python 3.14 + langchain 1.4 / langgraph 1.2 / langchain-community 0.4 / faiss-cpu 1.16 / sentence-transformers 6.3
- 装好了：torch 2.15.0+cpu、faiss-cpu 1.16.0、sentence-transformers 6.3.0

### 2. 跨会话长期记忆
| 层 | 文件 |
|---|---|
| 表模型 | `app/db/models.py` → `AiUserMemory` |
| 存取 | `app/memory/store.py`（CRUD + 去重 + `recall_text`） |
| 提取 | `app/memory/extract.py`（后台任务，LLM 提取四类） |
| 状态 | `app/agent/graph.py` → `NeushareAgentState.memory` + `build_prompt` 注入 |
| 流 | `app/agent/stream.py` → `stream_answer(memory_text=...)` |
| 路由 | `app/main.py` → 两个 chat 端点召回 + 回答后 `schedule_extract` + `/ai/memory` CRUD ×5 |
| 配置 | `app/config.py` → `MEMORY_ENABLED` / `MEMORY_EXTRACT_ENABLED` / `MEMORY_RECALL_LIMIT` |
| SQL | `sql/migration_V8_ai_user_memory.sql` |
| 前端 | `src/api/ai.js` + `src/views/profile/AiSettings.vue`（记忆区块） |
| 测试 | `tests/test_memory.py`（13 个单测） |

### 3. 实测证据
```
pytest -q                                    → 37 passed
npm run build                                → ✓ built in 12.84s
记忆 CRUD 端到端                              → 17 passed / 0 failed
对话后自动提取                                → 3 条（偏好/目标/基本信息，from_conv=3）
服务启动 + /ai/health + /docs + 401 鉴权      → 全部正常
```

### 4. 修掉的两个真 bug（都有回归测试）
1. 模型返回带引号的 key（`"\"category\""`）→ `_parse` 增加 `_clean_key` 归一化
2. `EXTRACT_PROMPT.format()` 把 JSON 示例的 `{}` 当占位符 → 改用 `.replace()`

---

## 未完成 ⏳（需要你操作/确认）

### P0-1 接正式数据库
项目根 `.env` 不存在，所以 compose 起不来。需要你在 `D:\NeUshare\.env` 里配置：
```
MYSQL_ROOT_PASSWORD=<自己设>
JWT_SECRET=<与主后端一致，至少32字节>
AI_KEY_ENCRYPT_SECRET=<自己设>
```
然后：
```powershell
cd D:\NeUshare
docker compose up -d db
docker cp sql\migration_V8_ai_user_memory.sql neushare-db:/tmp/v8.sql
docker exec neushare-db sh -c "mysql -uroot -p<密码> neushare < /tmp/v8.sql"
```
⚠️ 注意：3307 端口当前被 `aiguanli-mysql`（AIcap 项目）占用。
如果要用 NeuShare 自己的库，先把 `aiguanli-mysql` 停掉，或改建 compose 端口。

### P0-2 前端联调
```powershell
# 终端 1：AI 服务
cd D:\NeUshare\neushare-ai; .\.venv\Scripts\uvicorn.exe app.main:app --port 8000
# 终端 2：主后端 8080（需要 MySQL）
# 终端 3：前端
cd D:\NeUshare\neushare-frontend; npm run dev
```
打开个人中心 → AI 助手设置 → 「AI 记忆」区块，验证：分类筛选、搜索、添加、双击/点编辑、开关、删除、清空。

### P0-3 你验收后
- 删除本文件 + `~/.dsh/AGENTS.md` 第 0 节的指针
- 存档（`git add -A && git commit`）

---

## 环境事实（别再踩）

| 项 | 实际情况 |
|---|---|
| venv | `D:\NeUshare\neushare-ai\.venv`，Python 3.14.7 |
| 已装 | langchain 1.4.0 / langgraph 1.2.11 / torch 2.15.0+cpu / faiss-cpu 1.16.0 / sentence-transformers 6.3.0 / transformers 5.23.0 |
| Docker | 已启动；`aiguanli-mysql`(3307, AIcap) + `aicap-qdrant`(6333) 在跑；**无 neushare 库** |
| 根 `.env` | **不存在** |
| `neushare-ai/.env` | 有（DeepSeek/Tavily/Service，**无 JWT_SECRET、无 MySQL 密码**） |
| vectorstore | 已生成（112 chunks），在 `.gitignore` 里 |

---

## 坑位备忘

- **pip 大包**：走官方 PyPI + 代理（7897）比镜像快；torch 用 `--index-url https://pypi.org/simple`。
- **prompt 里有 `{}` 就不能用 `.format()`** —— 用 `.replace()`。
- **DeepSeek 思考 + tools**：`reasoning_content` 必须逐轮回传。
- **`HuggingFaceEmbeddings` 已弃用**（LangChain 0.2.2 起），建议后续换 `langchain-huggingface`；现在仍可用。
- **pwsh 5.1**：读中文文件用 `[System.IO.File]::ReadAllText($p,[Text.Encoding]::UTF8)`。

---

## 恢复方式

> **继续改，读 D:\NeUshare\NEXT_TASK.md**
