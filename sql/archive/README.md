# sql/archive —— 废弃的 SQL

> 这里是一次性/已被取代的 SQL，**不要执行**。当前有效脚本在上一层 `sql/` 目录。

| 文件 | 为什么废弃 |
|------|-----------|
| `neushare.sql` | 早期最简建库脚本（少量表 + 无演示数据），已被完整的 [`../init.sql`](../init.sql)（90 KB，含 12 分类/115 资源/种子账号）取代 |
| `migrate_ai_agent.sql` | 被 [`../migration_V4_ai_agent.sql`](../migration_V4_ai_agent.sql) 取代 |
| `fix_password.sql` / `update_password.sql` | 一次性密码修复脚本，演示账号密码现由 `init.sql` 直接写入 |

## 当前应执行的顺序

```
sql/init.sql                              建库 + 建表 + 种子数据（表结构唯一来源）
sql/migrate_form_card.sql                 推荐卡片表（增量）
sql/migration_V3_comment_like.sql         评论点赞（增量）
sql/migration_V4_ai_agent.sql             AI 会话 / 消息（增量）
sql/migration_V5V6V7_for_python_backend.sql  结构化检索字段（增量）
sql/migration_V8_ai_user_memory.sql       跨会话长期记忆（增量）
```

以上增量脚本都是幂等的（可重复执行）。
`test-data-with-files.sql` 是**测试数据补充**，只在需要带真实可下载文件的联调场景手动执行，不属于初始化流程。
