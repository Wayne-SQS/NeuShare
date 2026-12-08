# 契约基准的种子库

`golden_seed.sql` 是 2026-11-17 采集 `golden/golden.json` 时两个实例（Java 8081 / Python 8082）
共用的那份数据库 dump，`files/` 是同一时刻 `uploads/` 里的附件夹具。

契约用例**依赖种子态**：`resource.detail` 会自增浏览量，重复回放不重置就会出现假差异。

## 为什么不能直接用 `sql/init.sql`

`init.sql` 是面向新部署的建库脚本；基准库是开发库里当时的真实状态（115 条资源、
额外的帖子/通知、`view_count` 已累积）。两者数据不同，用 `init.sql` 跑契约会有大量
数据层假差异。

## 本地跑回归

```powershell
# 1) 起一个干净的 MySQL（端口按需改）
docker run -d --name neushare-db-test -p 3308:3306 `
  -e MYSQL_ROOT_PASSWORD=<你的密码> -e MYSQL_DATABASE=neushare `
  mysql:8.0 --character-set-server=utf8mb4 --collation-server=utf8mb4_unicode_ci

# 2) 导入种子库（必须显式指定客户端字符集，否则中文变乱码）
docker cp tests/contract/seed/golden_seed.sql neushare-db-test:/tmp/seed.sql
docker exec -e MYSQL_PWD=<你的密码> neushare-db-test `
  sh -c "mysql -uroot --default-character-set=utf8mb4 neushare < /tmp/seed.sql"

# 3) 补上 Python 侧才有的增量表（V4/V5V6V7/V8）；dump 里没有这些表
foreach ($f in 'migration_V4_ai_agent.sql','migration_V5V6V7_for_python_backend.sql','migration_V8_ai_user_memory.sql') {
  docker cp "sql/$f" neushare-db-test:/tmp/$f
  docker exec -e MYSQL_PWD=<你的密码> neushare-db-test sh -c "mysql -uroot --default-character-set=utf8mb4 neushare < /tmp/$f"
}

# 4) 附件夹具复制到项目 uploads（fileExists / 下载用例要用）
Copy-Item tests/contract/seed/files/* ../uploads/ -Force

# 5) 起后端并跑回归
uvicorn app.main:app --port 8080
$env:CONTRACT_BASE_URL='http://127.0.0.1:8080'
.venv/Scripts/python.exe -m pytest tests/contract -q
```

期望结果：只读 89 用例全绿（`stats.overview` 记 1 个 xfail，原因见 `../known_drift.py`）。

## 已知演进差异

`golden.json` 冻结在 Java 时代。V5 合并后资源类响应多出
`courseName / teacher / schoolYear / term / relevance` 五个字段，
由 `../known_drift.py` 白名单放行；其余任何差异都必须报红。
