# 文件存储迁移阿里云 OSS 计划

> 状态：**待开发**（记录于 2026-11-19）
> 来源：课程提到「阿里云 OSS 调 FastAPI」，作为后续架构升级方向
> 结论：先做「服务端中转」，直传与回调作为二期

---

## 1. 为什么要改

当前 NeuShare 的文件（资源附件、封面）**存在后端本地磁盘** `uploads/`：

- 多实例部署时文件不共享；
- 大文件占用后端带宽与磁盘；
- 无法直接接 CDN、防盗链、图片处理；
- 容器化后需要挂载卷，迁移麻烦。

OSS（阿里云对象存储）把「存文件」从业务进程里剥离出来，后端只负责鉴权、元数据与业务状态。

---

## 2. 现状

| 端 | 现状 |
|---|---|
| 后端 | `neushare-backend-py` 把文件写入 `UPLOAD_PATH=../uploads`，返回相对 URL |
| Web | Vite 配了 `/files → localhost:8080` 代理（`vite.config.js`），图片/下载走代理 |
| 鸿蒙 | 资源 `coverUrl`/`contentUrl` 直接使用后端返回的相对地址 |
| AI 服务 | `resource_loader` 读 `UPLOADS_DIR=../uploads` 里的 Markdown 构建 FAISS 索引 |
| 数据库 | `resource.content_url`、`resource.cover_url` 存 `/files/...` 或相对路径 |

---

## 3. 目标架构

### 一期：服务端中转（推荐先做）

```
前端/鸿蒙 ──multipart──→ FastAPI /api/upload
                              │ 校验类型/大小
                              ▼
                         oss2 SDK ──PUT──→ OSS Bucket
                              │
                              ▼
                        返回 OSS URL，写 resource.content_url
```

- 改动面最小，前端几乎不用动；
- 后端仍能校验内容、记日志、控制权限；
- 缺点是大文件占后端带宽。

### 二期：STS 直传（可选）

```
前端 ──要凭证──→ FastAPI /api/upload/sts（AssumeRole，限制前缀与有效期）
前端 ──PUT──→ OSS（直传）
前端 ──回调──→ FastAPI 记元数据
```

适合大文件、移动端弱网。

### 三期：OSS 事件回调（可选）

OSS 配置「上传完成」事件 → HTTP 回调 FastAPI `/api/oss/callback`，用于图片压缩、转码、AI 索引更新。**必须验签**。

---

## 4. 改造清单

### 4.1 后端（neushare-backend-py）

- [ ] 新增 `oss` 配置：`OSS_ENDPOINT`、`OSS_BUCKET`、`OSS_ACCESS_KEY_ID`、`OSS_ACCESS_KEY_SECRET`、`OSS_PUBLIC_BASE_URL`
- [ ] 新增 `app/services/oss_service.py`：`put_object(key, data, content_type)`、`sign_url(key, expires)`
- [ ] 改上传接口：`resource.py` 的上传逻辑从「写本地磁盘」改为「上传 OSS」，返回 OSS URL
- [ ] 保留本地实现作为降级（`STORAGE_BACKEND=local|oss`，默认 local，便于本地开发）
- [ ] 文件名校验：扩展名白名单 + MIME + 大小上限（沿用 `max-file-size: 100MB`）
- [ ] 删除资源时同步删除 OSS 对象（避免孤儿文件）

### 4.2 数据库

- [ ] `resource.content_url` / `resource.cover_url` 改存 OSS URL（或统一存 key，展示时拼 base URL）
- [ ] 存量数据迁移脚本：把 `/files/xxx` 映射为 OSS key 并上传

### 4.3 Web 前端

- [ ] `vite.config.js` 的 `/files` 代理保留用于本地模式，OSS 模式下不再需要
- [ ] 图片/下载链接直接使用 OSS URL；私有桶场景改用后端签发的临时 URL
- [ ] 上传失败/超大文件的错误提示

### 4.4 鸿蒙端

- [ ] `ResourceApi` / `DetailPage` 的下载逻辑改为 OSS URL
- [ ] 上传若走直传，需要接 STS 凭证接口
- [ ] 注意 OSS 域名不走本地代理的 `trust_env` 逻辑

### 4.5 AI 服务（neushare-ai）

- [ ] `resource_loader` 不再扫本地 `UPLOADS_DIR`，改为按 DB 里的 `content_url` 下载文本（或维护独立的 OSS 文档前缀）
- [ ] 索引重建接口 `/ai/index/rebuild` 同步适配
- [ ] 注意：下载大文件要限制大小与超时，避免阻塞索引构建

### 4.6 配置与部署

- [ ] `.env.example` 补 OSS 变量（占位符，不含真实 key）
- [ ] `docker-compose.yml` 增加 OSS 环境变量
- [ ] 生产用 RAM 子账号，最小权限：`oss:PutObject` / `oss:GetObject` / `oss:DeleteObject`（限定 bucket 与前缀）

---

## 5. 安全红线

- AccessKey **只放服务端环境变量**，绝不进前端、不进 git；
- 私有 Bucket 用**签名 URL**（有效期 5–15 分钟），不要公开整个桶；
- OSS 回调必须**验签**，防止伪造「上传成功」；
- 上传接口校验扩展名、MIME、大小，防止传恶意脚本；
- STS 凭证限制到**指定前缀 + 短有效期**，不要给全桶权限；
- 删除操作要校验资源归属（只能删自己的）。

---

## 6. 验收标准

1. 本地上传一份 PDF → 返回 OSS URL，Web 与鸿蒙都能打开；
2. 删除资源后 OSS 对象同步删除；
3. 未登录/无权限用户无法上传；
4. 超过大小限制返回 413/400，不写 OSS；
5. `STORAGE_BACKEND=local` 时行为与现在完全一致（回归不破坏）；
6. AI 索引重建能读取 OSS 上的笔记（二期前可先跳过）。

---

## 7. 不在本期范围

- CDN 加速与图片处理（`x-oss-process`）
- 多区域容灾
- 文件版本管理
- 直传与事件回调（二期/三期）

---

## 8. 参考

- 阿里云 OSS Python SDK：`oss2`
- 上传模式对比见本文第 3 节
- 现有本地实现：`neushare-backend-py/app/api/v1/resource.py`、`.env.example` 的 `UPLOAD_PATH`
