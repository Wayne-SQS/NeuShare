#!/usr/bin/env bash
# ============================================================================
# NeuShare 数据库 + uploads 备份脚本（Linux / cron 专用）
#
# 与 scripts/backup_db.ps1 等价：
#   1. mysqldump 导出到 backups/neushare_<时间戳>/neushare.sql（utf8mb4）
#   2. 复制 uploads/ 下最近 7 天修改过的文件到同一时间戳目录
#   3. 只保留最近 KEEP 份（默认 7），更早的整目录删除
#
# crontab 示例（每天 03:30，日志留 14 天由 logrotate 处理）：
#   30 3 * * * MYSQL_PASSWORD='从密码管理器取' /opt/neushare/scripts/backup_db.sh >> /var/log/neushare/backup.log 2>&1
#
# 更推荐把口令放进 root 专属文件（chmod 600），避免出现在 crontab 里：
#   /etc/neushare/backup.env:
#       MYSQL_HOST=127.0.0.1
#       MYSQL_PORT=3307
#       MYSQL_USER=root
#       MYSQL_PASSWORD=***
#       MYSQL_DB=neushare
#   30 3 * * * set -a; . /etc/neushare/backup.env; set +a; /opt/neushare/scripts/backup_db.sh >> /var/log/neushare/backup.log 2>&1
#
# 可用环境变量：
#   MYSQL_HOST MYSQL_PORT MYSQL_USER MYSQL_PASSWORD MYSQL_DB
#   BACKUP_ROOT  默认 <仓库根>/backups
#   UPLOADS_DIR  默认 <仓库根>/uploads
#   KEEP         默认 7
#
# 退出码：0=成功，1=失败（任何失败都会清理本次不完整目录并打印原因）。
# ============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

MYSQL_HOST="${MYSQL_HOST:-127.0.0.1}"
MYSQL_PORT="${MYSQL_PORT:-3307}"
MYSQL_USER="${MYSQL_USER:-root}"
MYSQL_PASSWORD="${MYSQL_PASSWORD:-}"
MYSQL_DB="${MYSQL_DB:-neushare}"
BACKUP_ROOT="${BACKUP_ROOT:-$REPO_ROOT/backups}"
UPLOADS_DIR="${UPLOADS_DIR:-$REPO_ROOT/uploads}"
KEEP="${KEEP:-7}"

if [[ -z "$MYSQL_PASSWORD" ]]; then
    echo "[ERROR] 未设置 MYSQL_PASSWORD 环境变量" >&2
    exit 1
fi
if ! [[ "$KEEP" =~ ^[1-9][0-9]*$ ]]; then
    echo "[ERROR] KEEP 必须是 >= 1 的整数，当前值: $KEEP" >&2
    exit 1
fi
if ! command -v mysqldump >/dev/null 2>&1; then
    echo "[ERROR] 找不到 mysqldump，请安装 MySQL 8 客户端" >&2
    exit 1
fi

STAMP="$(date '+%Y%m%d_%H%M%S')"
BACKUP_DIR="$BACKUP_ROOT/neushare_$STAMP"
BACKUP_OK=0

cleanup() {
    local status=$?
    if [[ "$BACKUP_OK" -eq 1 ]]; then
        exit 0
    fi
    # 统一以退出码 1 结束，便于 cron / 监控判断；原始退出码打印在日志里。
    echo "[ERROR] 备份失败（原始退出码 $status），本次备份未完成" >&2
    if [[ -n "${BACKUP_DIR:-}" && -d "$BACKUP_DIR" ]]; then
        echo "[ERROR] 清理未完成目录: $BACKUP_DIR" >&2
        rm -rf -- "$BACKUP_DIR"
    fi
    exit 1
}
trap cleanup EXIT

umask 077
mkdir -p "$BACKUP_ROOT" "$BACKUP_DIR"

# ---------- 1) 数据库 ----------
echo "[$(date '+%F %T')] 开始备份 $MYSQL_DB（$MYSQL_HOST:$MYSQL_PORT）"

MYSQL_PWD="$MYSQL_PASSWORD" mysqldump \
    --default-character-set=utf8mb4 \
    --single-transaction \
    --quick \
    --routines \
    --events \
    --triggers \
    --set-gtid-purged=OFF \
    --host="$MYSQL_HOST" \
    --port="$MYSQL_PORT" \
    --user="$MYSQL_USER" \
    --result-file="$BACKUP_DIR/neushare.sql" \
    "$MYSQL_DB"

if [[ ! -s "$BACKUP_DIR/neushare.sql" ]]; then
    echo "[ERROR] mysqldump 输出为空: $BACKUP_DIR/neushare.sql" >&2
    exit 1
fi

# ---------- 2) 近 7 天变更的上传文件 ----------
COPIED=0
SKIPPED=0
if [[ -d "$UPLOADS_DIR" ]]; then
    mkdir -p "$BACKUP_DIR/uploads"
    while IFS= read -r -d '' file; do
        rel="${file#"$UPLOADS_DIR"/}"
        dest_dir="$BACKUP_DIR/uploads/$(dirname "$rel")"
        mkdir -p "$dest_dir"
        cp -p -- "$file" "$BACKUP_DIR/uploads/$rel"
        COPIED=$((COPIED + 1))
    done < <(find "$UPLOADS_DIR" -type f -newermt '7 days ago' -print0)
    # 统计未变更文件，只用于日志
    SKIPPED="$(find "$UPLOADS_DIR" -type f ! -newermt '7 days ago' -print 2>/dev/null | wc -l | tr -d ' ')"
else
    echo "[WARN] uploads 目录不存在，跳过附件备份: $UPLOADS_DIR" >&2
fi

# ---------- 3) 只保留最近 KEEP 份 ----------
mapfile -t backups < <(
    find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d -name 'neushare_*' -printf '%f\n' | sort -r
)
REMOVED=()
if (( ${#backups[@]} > KEEP )); then
    for old in "${backups[@]:KEEP}"; do
        rm -rf -- "$BACKUP_ROOT/$old"
        REMOVED+=("$old")
    done
fi

BACKUP_OK=1
SQL_SIZE="$(du -h "$BACKUP_DIR/neushare.sql" | cut -f1)"
echo "[$(date '+%F %T')] 备份完成: $BACKUP_DIR"
echo "  数据库   : $BACKUP_DIR/neushare.sql ($SQL_SIZE)"
echo "  上传文件 : 复制 $COPIED 个（近 7 天变更），跳过 $SKIPPED 个旧文件"
echo "  保留策略 : 最近 $KEEP 份；本次清理: ${REMOVED[*]:-无}"
echo "  恢复示例 : ./scripts/restore_db.ps1 -BackupFile $BACKUP_DIR/neushare.sql -Database $MYSQL_DB"
exit 0
