"""数据库迁移执行器（带版本表，可重复执行、可审计）。

为什么不用「手工按版本号跑 sql 文件」
--------------------------------------
手工执行有三个问题：不知道哪些跑过、跑重了会不会炸、出问题回滚到哪一步。
这里用一个 ``schema_migrations`` 表记录 (版本, 文件校验和, 执行时间)：

    python -m tools.migrate status     # 看哪些已执行 / 待执行
    python -m tools.migrate up         # 按文件名顺序执行待执行的迁移
    python -m tools.migrate up --dry-run
    python -m tools.migrate baseline   # 存量库：只登记不执行（库里已经手工跑过）

约定
----
- ``sql/init.sql`` 是**表结构 + 种子数据的唯一来源**，由人工执行（它会 CREATE DATABASE），
  本工具只管 ``sql/migration_*.sql`` / ``sql/migrate_*.sql`` 这些增量脚本。
- 迁移文件要求幂等（本项目现有脚本都自己探测存在性），所以即使版本表丢了，重跑也不会炸。
- 文件被改过（校验和不一致）会告警但不阻断 —— 幂等脚本重跑是无害的。

用法（在 neushare-backend-py 目录下）
-------------------------------------
    .venv\\Scripts\\python.exe -m tools.migrate status
    .venv\\Scripts\\python.exe -m tools.migrate up

连接配置与后端一致（读 .env 的 MYSQL_*）。
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import sys
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings
from app.utils.tx import mysql_code

BACKEND_DIR = Path(__file__).resolve().parent.parent
SQL_DIR = BACKEND_DIR.parent / "sql"

_MIGRATION_GLOBS = ("migration_*.sql", "migrate_*.sql")

# 「已经存在」类的 MySQL 错误：脚本本身不幂等时（例如 V3 直接 ALTER ADD COLUMN），
# 重跑会撞上这些码。把它们当作「这一步早已完成」跳过，迁移才能安全重跑。
_IGNORABLE_CODES = {
    1050,  # Table already exists
    1060,  # Duplicate column name
    1061,  # Duplicate key name
    1091,  # Can't DROP; check that column/key exists
    1304,  # PROCEDURE already exists
    1826,  # Duplicate foreign key constraint name
}

_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version     VARCHAR(128) NOT NULL PRIMARY KEY,
    checksum    CHAR(64)     NOT NULL,
    applied_at  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""


def migration_files() -> list[Path]:
    """按文件名排序（V3 → V4 → V5V6V7 → V8），这也是执行顺序。"""
    files: list[Path] = []
    for pattern in _MIGRATION_GLOBS:
        files.extend(SQL_DIR.glob(pattern))
    return sorted({p.resolve() for p in files})


def checksum(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def split_statements(sql: str) -> list[str]:
    """按 ``DELIMITER`` 指令切分语句。

    V5V6V7 里有 ``CREATE PROCEDURE ... END$$`` 这种带分号的存储过程体，
    简单按 ``;`` 切会把过程体切碎。这里按行处理：只在一行**以当前分隔符结尾**时
    才认为语句结束，``DELIMITER $$`` / ``DELIMITER ;`` 只切换分隔符本身不执行。
    """
    delimiter = ";"
    buf: list[str] = []
    statements: list[str] = []

    for raw in sql.splitlines():
        line = raw.rstrip()
        stripped = line.strip()

        if stripped.upper().startswith("DELIMITER "):
            delimiter = stripped.split(None, 1)[1].strip()
            continue

        if not buf and not stripped:
            continue
        buf.append(line)

        if stripped.endswith(delimiter):
            body = "\n".join(buf).rstrip()
            if body.endswith(delimiter):
                body = body[: -len(delimiter)].rstrip()
            buf = []
            body = _strip_leading_comments(body)
            if body and not _is_comment_only(body):
                statements.append(body)

    leftover = _strip_leading_comments("\n".join(buf).strip())
    if leftover and not _is_comment_only(leftover):
        statements.append(leftover)
    return statements


def _strip_leading_comments(stmt: str) -> str:
    """去掉语句开头的纯注释行（保留语句内部的注释）。"""
    lines = stmt.splitlines()
    while lines:
        s = lines[0].strip()
        if not s or s.startswith("--") or s.startswith("#"):
            lines.pop(0)
            continue
        break
    return "\n".join(lines).strip()


def _is_comment_only(stmt: str) -> bool:
    for line in stmt.splitlines():
        s = line.strip()
        if not s or s.startswith("--") or s.startswith("#") or s.startswith("/*") or s.endswith("*/"):
            continue
        return False
    return True


async def applied_versions(conn) -> dict[str, str]:
    rows = (await conn.execute(text("SELECT version, checksum FROM schema_migrations"))).all()
    return {str(r[0]): str(r[1]) for r in rows}


async def cmd_status(conn) -> int:
    applied = await applied_versions(conn)
    print(f"数据库：{settings.mysql_host}:{settings.mysql_port}/{settings.mysql_db}")
    print(f"{'状态':<6} {'版本':<48} 校验和")
    print("-" * 90)
    for path in migration_files():
        mark = "已执行" if path.name in applied else "待执行"
        note = ""
        if path.name in applied and applied[path.name] != checksum(path):
            note = "  [!] 文件已变更"
        print(f"{mark:<6} {path.name:<48} {checksum(path)[:12]}{note}")
    missing = set(applied) - {p.name for p in migration_files()}
    for name in sorted(missing):
        print(f"{'已执行':<6} {name:<48} (文件已删除)")
    return 0


async def cmd_up(conn, dry_run: bool) -> int:
    applied = await applied_versions(conn)
    pending = [p for p in migration_files() if p.name not in applied]
    if not pending:
        print("没有待执行的迁移，数据库已是最新。")
        return 0

    for path in pending:
        statements = split_statements(path.read_text(encoding="utf-8-sig"))
        print(f"\n==> {path.name}（{len(statements)} 条语句）{' [dry-run]' if dry_run else ''}")
        if dry_run:
            for stmt in statements[:3]:
                print("    " + stmt.splitlines()[0][:100])
            if len(statements) > 3:
                print(f"    ... 其余 {len(statements) - 3} 条")
            continue

        for i, stmt in enumerate(statements, 1):
            try:
                await conn.execute(text(stmt))
            except Exception as exc:  # noqa: BLE001
                await conn.rollback()
                if mysql_code(exc) in _IGNORABLE_CODES:
                    print(f"    [SKIP] 已存在，跳过：{stmt.splitlines()[0][:80]}")
                    continue
                print(f"    [FAIL] 第 {i} 条失败：{exc}", file=sys.stderr)
                print("    （迁移脚本要求幂等；修复后可直接重跑 up）", file=sys.stderr)
                return 1
        await conn.execute(
            text("INSERT INTO schema_migrations (version, checksum) VALUES (:v, :c) "
                 "ON DUPLICATE KEY UPDATE checksum = VALUES(checksum), applied_at = NOW()"),
            {"v": path.name, "c": checksum(path)},
        )
        await conn.commit()
        print(f"    [OK] 已登记 {path.name}")
    print("\n全部完成。")
    return 0


async def cmd_baseline(conn) -> int:
    """存量库：库里已经手工跑过这些脚本，只补登记，不重复执行。"""
    applied = await applied_versions(conn)
    for path in migration_files():
        if path.name in applied:
            continue
        await conn.execute(
            text("INSERT INTO schema_migrations (version, checksum) VALUES (:v, :c)"),
            {"v": path.name, "c": checksum(path)},
        )
        print(f"登记 {path.name}")
    await conn.commit()
    print("baseline 完成。")
    return 0


async def ensure_table(conn) -> None:
    """建版本表；先查 information_schema，避免 MySQL 对 IF NOT EXISTS 打警告。"""
    exists = (await conn.execute(text(
        "SELECT COUNT(*) FROM information_schema.tables "
        "WHERE table_schema = DATABASE() AND table_name = 'schema_migrations'"
    ))).scalar()
    if not exists:
        await conn.execute(text(_CREATE_TABLE))
        await conn.commit()


async def run(args) -> int:
    engine = create_async_engine(settings.db_url, pool_pre_ping=True)
    try:
        async with engine.connect() as conn:
            await ensure_table(conn)
            if args.command == "status":
                return await cmd_status(conn)
            if args.command == "up":
                return await cmd_up(conn, args.dry_run)
            if args.command == "baseline":
                return await cmd_baseline(conn)
            print(f"未知命令：{args.command}", file=sys.stderr)
            return 2
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="NeuShare 数据库迁移执行器")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="列出已执行 / 待执行的迁移")
    p_up = sub.add_parser("up", help="执行待执行的迁移")
    p_up.add_argument("--dry-run", action="store_true", help="只打印将要执行的语句，不改库")
    sub.add_parser("baseline", help="存量库：只登记不执行")
    args = parser.parse_args(argv)
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
