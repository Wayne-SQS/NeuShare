<#
.SYNOPSIS
    NeuShare 数据库 + 上传目录备份脚本（Windows / PowerShell 5.1）。

.DESCRIPTION
    1. 用 mysqldump 把业务库导出到 backups\neushare_<时间戳>\neushare.sql；
    2. 把 uploads\ 下「最近 7 天修改过」的文件按原相对路径复制到同一时间戳目录；
    3. 只保留最近 -Keep 份备份（默认 7 份），更早的整个目录自动删除。

    密码优先取 -Password 参数；未传时依次读取环境变量
    MYSQL_PWD / MYSQL_PASSWORD / MYSQL_ROOT_PASSWORD。
    密码通过 MYSQL_PWD 传给 mysql 客户端，不出现在命令行里。

.PARAMETER MysqlHost
    MySQL 主机，默认 127.0.0.1。docker compose 部署时是 127.0.0.1 + 3307。

.PARAMETER Port
    MySQL 端口，默认 3307（与 docker-compose.yml 的宿主机映射一致）。

.PARAMETER User
    MySQL 用户，默认 root。

.PARAMETER Password
    数据库口令；不传则从环境变量读取（推荐做法）。

.PARAMETER Database
    业务库名，默认 neushare。

.PARAMETER BackupRoot
    备份根目录，默认 <仓库根>\backups。

.PARAMETER UploadsPath
    上传目录，默认 <仓库根>\uploads。

.PARAMETER Keep
    保留份数，默认 7，必须 >= 1。

.EXAMPLE
    $env:MYSQL_PASSWORD = '从密码管理器取'
    .\scripts\backup_db.ps1 -MysqlHost 127.0.0.1 -Port 3307 -User root

.EXAMPLE
    # 指定单独备份目录，只保留 3 份
    .\scripts\backup_db.ps1 -Password '***' -BackupRoot D:\ns-backups -Keep 3

.NOTES
    - 需要 PATH 中有 mysqldump（MySQL 8 客户端）。
    - 本文件必须保存为「UTF-8 带 BOM」，否则 PowerShell 5.1 会按 GBK 解码导致中文乱码。
    - 退出码：0=成功，1=失败（任何失败都明确打印原因）。
#>
[CmdletBinding()]
param(
    [string]$MysqlHost = '127.0.0.1',
    [int]$Port = 3307,
    [string]$User = 'root',
    [string]$Password = '',
    [string]$Database = 'neushare',
    [string]$BackupRoot = '',
    [string]$UploadsPath = '',
    [int]$Keep = 7
)

$ErrorActionPreference = 'Stop'

# ---------- 参数校验与默认路径 ----------
if ($Keep -lt 1) {
    Write-Host '[ERROR] -Keep 必须大于等于 1' -ForegroundColor Red
    exit 1
}

$repoRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
if ([string]::IsNullOrWhiteSpace($BackupRoot)) {
    $BackupRoot = Join-Path $repoRoot 'backups'
}
if ([string]::IsNullOrWhiteSpace($UploadsPath)) {
    $UploadsPath = Join-Path $repoRoot 'uploads'
}
$BackupRoot = [System.IO.Path]::GetFullPath($BackupRoot)
$UploadsPath = [System.IO.Path]::GetFullPath($UploadsPath)

if ([string]::IsNullOrEmpty($Password)) { $Password = $env:MYSQL_PWD }
if ([string]::IsNullOrEmpty($Password)) { $Password = $env:MYSQL_PASSWORD }
if ([string]::IsNullOrEmpty($Password)) { $Password = $env:MYSQL_ROOT_PASSWORD }
if ([string]::IsNullOrEmpty($Password)) {
    Write-Host '[ERROR] 未提供数据库口令：请用 -Password 传入，或设置环境变量 MYSQL_PASSWORD / MYSQL_ROOT_PASSWORD。' -ForegroundColor Red
    exit 1
}

$mysqldump = Get-Command mysqldump -ErrorAction SilentlyContinue
if ($null -eq $mysqldump) {
    Write-Host '[ERROR] 找不到 mysqldump，请确认 MySQL 8 客户端已安装并在 PATH 中。' -ForegroundColor Red
    exit 1
}

# ---------- 准备本次备份目录 ----------
$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$backupDir = Join-Path $BackupRoot ("neushare_" + $stamp)
$sqlFile = Join-Path $backupDir 'neushare.sql'
$backupCreated = $false

try {
    if (-not (Test-Path -LiteralPath $BackupRoot)) {
        New-Item -ItemType Directory -Path $BackupRoot -Force | Out-Null
    }
    if (Test-Path -LiteralPath $backupDir) {
        throw "备份目录已存在，请稍后重试：$backupDir"
    }
    New-Item -ItemType Directory -Path $backupDir -Force | Out-Null
    $backupCreated = $true

    # ---------- 1) 导出数据库 ----------
    Write-Host "导出数据库 [$Database] -> $sqlFile"
    $oldMysqlPwd = $env:MYSQL_PWD
    try {
        $env:MYSQL_PWD = $Password
        & $mysqldump.Source `
            --default-character-set=utf8mb4 `
            --single-transaction `
            --quick `
            --routines `
            --events `
            --triggers `
            --set-gtid-purged=OFF `
            --host=$MysqlHost `
            --port=$Port `
            --user=$User `
            --result-file=$sqlFile `
            $Database
        $dumpExit = $LASTEXITCODE
    }
    finally {
        if ($null -eq $oldMysqlPwd) {
            Remove-Item Env:MYSQL_PWD -ErrorAction SilentlyContinue
        }
        else {
            $env:MYSQL_PWD = $oldMysqlPwd
        }
    }
    if ($dumpExit -ne 0) {
        throw "mysqldump 失败，退出码 $dumpExit"
    }
    if (-not (Test-Path -LiteralPath $sqlFile)) {
        throw "mysqldump 未生成文件：$sqlFile"
    }
    $sqlSize = (Get-Item -LiteralPath $sqlFile).Length
    if ($sqlSize -le 0) {
        throw "mysqldump 生成的文件为空：$sqlFile"
    }

    # ---------- 2) 复制近 7 天变更的上传文件 ----------
    $copied = 0
    $skipped = 0
    $uploadsRoot = $null
    if (Test-Path -LiteralPath $UploadsPath -PathType Container) {
        $uploadsRoot = (Resolve-Path -LiteralPath $UploadsPath).Path.TrimEnd('\')
    }
    if ($null -ne $uploadsRoot) {
        $uploadsBackup = Join-Path $backupDir 'uploads'
        $cutoff = (Get-Date).AddDays(-7)
        Get-ChildItem -LiteralPath $uploadsRoot -Recurse -File -ErrorAction SilentlyContinue | ForEach-Object {
            if ($_.LastWriteTime -ge $cutoff) {
                $relative = $_.FullName.Substring($uploadsRoot.Length).TrimStart('\')
                $dest = Join-Path $uploadsBackup $relative
                $destDir = Split-Path -Parent $dest
                if (-not (Test-Path -LiteralPath $destDir)) {
                    New-Item -ItemType Directory -Path $destDir -Force | Out-Null
                }
                Copy-Item -LiteralPath $_.FullName -Destination $dest -Force
                $copied++
            }
            else {
                $skipped++
            }
        }
    }
    else {
        Write-Host "[WARN] 上传目录不存在，跳过附件备份：$UploadsPath" -ForegroundColor Yellow
    }

    # ---------- 3) 清理过期备份 ----------
    $removed = @()
    $existing = @(Get-ChildItem -LiteralPath $BackupRoot -Directory -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match '^neushare_\d{8}_\d{6}$' } |
        Sort-Object Name -Descending)
    if ($existing.Count -gt $Keep) {
        $existing | Select-Object -Skip $Keep | ForEach-Object {
            Remove-Item -LiteralPath $_.FullName -Recurse -Force
            $removed += $_.Name
        }
    }

    # ---------- 4) 汇总 ----------
    $sizeMb = [Math]::Round($sqlSize / 1MB, 2)
    Write-Host ''
    Write-Host '备份完成' -ForegroundColor Green
    Write-Host "  备份目录 : $backupDir"
    Write-Host "  数据库   : $sqlFile ($sizeMb MB)"
    Write-Host "  上传文件 : 复制 $copied 个（近 7 天变更），跳过 $skipped 个旧文件"
    Write-Host "  保留策略 : 最近 $Keep 份"
    if ($removed.Count -gt 0) {
        Write-Host "  已清理   : $($removed -join ', ')"
    }
    else {
        Write-Host '  已清理   : 无'
    }
    Write-Host ''
    Write-Host "恢复示例 : .\scripts\restore_db.ps1 -BackupFile `"$sqlFile`" -Database $Database"
    exit 0
}
catch {
    Write-Host "[ERROR] 备份失败：$($_.Exception.Message)" -ForegroundColor Red
    if ($backupCreated -and (Test-Path -LiteralPath $backupDir)) {
        # 失败时清掉不完整目录，避免被当成一份可用备份
        Remove-Item -LiteralPath $backupDir -Recurse -Force -ErrorAction SilentlyContinue
    }
    exit 1
}
