# 极端/破坏性压测

专打正常流程不会出现的边界：并发、竞态、网络波动、暴力输入。
**会改库**，只能在可丢弃的库上跑（跑前导一次 `../contract/seed/README.md` 的种子库）。

```powershell
# 全部场景
.venv/Scripts/python.exe tests/stress/run_stress.py --scenario all
# 单个场景 + 自定义并发
.venv/Scripts/python.exe tests/stress/run_stress.py --scenario toggle --workers 96
```

报告默认写到 `%TEMP%\neushare_stress.json`（含每个接口/用例的 code 分布与延迟分位）。

## 场景

| 场景 | 打法 | 关注点 |
|---|---|---|
| `read` | 600 次混合读 / 80 并发 | 5xx、长尾、单进程吞吐上限 |
| `amplify` | 200 并发读同一资源详情 | `view_count` 会不会丢更新 |
| `double` | 同用户 60 并发点赞 + 60 并发取消 | 唯一键、计数、事务原子性 |
| `toggle` | 3 账号 × 13 目标 × 20 轮随机 点赞/收藏/关注 | 计数漂移、死锁、残留行 |
| `jitter` | 100 个客户端超时 + 30 个半截 socket | 中断请求是否污染库、服务是否还活着 |
| `bruteforce` | 400 次错密码 + 30 次正确登录 | 限流、锁定、是否拖垮事件循环 |
| `jwt` | alg=none / 篡改 role / 过期 / 16KB token | 能否绕过、是否 500 |
| `extreme` | SQLi、5000 字关键词、超大分页、路径穿越、畸形 JSON | 崩溃、500、注入 |
| `upload` | 20 × 2MB 并发上传 | 内存、磁盘、句柄 |
| `pool` | 400 并发检索 / 200 并发 | 连接池排队与超时 |

## 2026-12-07 实测（修复前 → 修复后）

| 场景 | 结果 |
|---|---|
| `read` | 600 请求 0 个 5xx；80 并发下 p50 340ms / p99 1048ms；单进程吞吐封顶 ~430 rps（多进程客户端实测，非压测器瓶颈）。加固后复测 p50 329ms / p99 1156ms，中间件开销可忽略 |
| `amplify` | 200 并发 → `view_count` 精确 +200，无丢更新 |
| `double` | 修复前：60 并发取消有 **10 个成功**，`like_count` 156→157→**147**（凭空丢 9 赞）；修复后 1 成功，156→157→**156** |
| `toggle` | 修复前：840 次操作触发 **18 次 MySQL 1213 死锁**、9 次未处理 500、3 次连接中断；修复后 840/840 HTTP 200，0 死锁 0 Traceback，计数与明细表逐项一致 |
| `jitter` | 100 个被中断的请求**全部落库**（浏览 +100）；服务零异常。⇒ 写接口超时重试没有幂等保护，可能重复创建（已加 `Idempotency-Key`，见下） |
| `bruteforce` | 修复前：无锁定、无限流，400 次错密码全放行，p50 4.0s（bcrypt 阻塞事件循环）。加固后：430 次尝试里 **424 次 HTTP 429**，第 6 次起账号锁定，`after_correct_login=429`（带着正确密码也进不去），p50 133ms |
| `jwt` | 7 种伪造 token 全部 401，无 500 |
| `extreme` | SQLi / 超长关键词 / 畸形 JSON 均有正常信封；超长标题修复前 500「系统异常」，修复后 400「参数格式错误：内容过长或超出范围」 |
| `upload` | 20 × 2MB 并发全部成功，p50 341ms，0.5s 写 40MB。加固后 >50MB 直接 413，流式落盘中止并删除半截文件 |
| `pool` | 400 并发检索全部 200，p50 1.28s / p99 4.4s（`pool_size=10 + max_overflow=20` 排队所致；已改为默认 20 + 20，可用 `DB_POOL_SIZE` 调） |

> ⚠️ `bruteforce` 会真的把 `20240001` 锁 15 分钟（Redis 键 `rl:login:lock:20240001`）。
> 跑完想继续别的场景，先清一下：
> `docker exec <redis容器> redis-cli FLUSHALL`（或 `DEL rl:login:lock:20240001 rl:login:fail:20240001`）。

## 已修的问题

1. **取消计数竞态**（7 处）：`SELECT ... 再 DELETE` 在并发下多个请求都能删成功并各减一次计数。
   改为「DELETE 先行 + `rowcount==0` 才算未操作」。
2. **MySQL 死锁直接 500**：新增 `app/utils/tx.py::retry_on_deadlock`，
   1213/1205 自动回滚重试 3 次，挂在全部点赞/收藏/关注/评论写路径上；附单测 `tests/test_tx_retry.py`。
3. **bcrypt 阻塞事件循环**：`verify_password`/`hash_password` 挪到 `asyncio.to_thread`，
   拼错密码的洪水不再拖慢全站。
4. **超长字段 → 500**：新增 `DataError` 处理器，返回 400 而不是「系统异常」。
5. **登录无限流**（2026-12 上线加固）：账号 + IP 双维度限流，连续失败 5 次锁 15 分钟，
   见 `app/core/ratelimit.py` + `app/api/v1/auth.py`。
6. **写接口无幂等**：新增 `Idempotency-Key` 中间件（`app/core/idempotency.py`），
   重复请求回放首次响应（`X-Idempotent-Replay: true`），并发重复返回 409。
7. **单进程吞吐**：Dockerfile 改为 `--workers ${WEB_CONCURRENCY}`（默认 2），
   计数校准加 Redis 互斥锁，多 worker 不会重复执行。
8. **连接池偏小**：`pool_size` 默认 10 → 20（`DB_POOL_SIZE` / `DB_MAX_OVERFLOW` 可调）。

## 仍待决策

- **多实例文件存储**：uploads 还是单机卷，多实例要换 OSS/NFS（见 `docs/06-文件存储迁移OSS计划.md`）。
- **AI 服务单 worker**：FAISS + embedding 常驻内存，加 worker 会成倍吃内存，扩容优先加实例。

