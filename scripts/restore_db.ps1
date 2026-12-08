<#
.SYNOPSIS
    NeuShare 数据库恢复脚本（Windows / PowerShell 5.1）。

.DESCRIPTION
    把一个 mysqldump 备份（.sql，或 .sql.gz）导入到指定数据库。
    导入时强制 --default-character-set=utf8mb4，避免中文数据乱码。

    安全设计：
      - 默认要求交互式二次确认（手动输入目标库名）；
      - 自动化场景用 -Force 跳过确认；
      - 口令通过 MYSQL_PWD 环境变量传给 mysql 客户端，不出现在命令行里。

    注意：本脚本不会自动建库。目标库必须已存在，且建议为空库：
        CREATE DATABASE neushare DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
    恢复会覆盖同名表的数据，执行前请先另存一份当前库的备份。

.PARAMETER BackupFile
    备份文件路径（.sql / .sql.gz），或备份目录（目录下需有 neushare.sql）。

.PARAMETER Database
    目标数据库名，默认 neushare。

.PARAMETER MysqlHost
    MySQL 主机，默认 127.0.0.1。

.PARAMETER Port
    MySQL 端口，默认 3307。

.PARAMETER User
    MySQL 用户，默认 root。

.PARAMETER Password
    数据库口令；不传则从环境变量 MYSQL_PWD / MYSQL_PASSWORD / MYSQL_ROOT_PASSWORD 读取。

.PARAMETER Force
    跳过二次确认（用于计划任务 / 演练脚本）。生产环境请谨慎使用。

.EXAMPLE
    $env:MYSQL_PASSWORD = '从密码管理器取'
    .\scripts\restore_db.ps1 -BackupFile .\backups\neushare_20261207_033000\neushare.sql

.EXAMPLE
    # 非交互演练
    .\scripts\restore_db.ps1 -BackupFile D:\ns-backups\neushare_20261207_033000 -Database neushare_test -Force

.NOTES
    本文件必须保存为「UTF-8 带 BOM」，否则 PowerShell 5.1 会按 GBK 解码导致中文乱码。
    退出码：0=成功，1=失败 / 用户取消。
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [string]$BackupFile,
    [string]$Database = 'neushare',
    [string]$MysqlHost = '127.0.0.1',
    [int]$Port = 3307,
    [string]$User = 'root',
    [string]$Password = '',
    [switch]$Force
)

$ErrorActionPreference = 'Stop'

# ---------- 解析备份文件 ----------
$resolved = [System.IO.Path]::GetFullPath($BackupFile)
if (Test-Path -LiteralPath $resolved -PathType Container) {
    $resolved = Join-Path $resolved 'neushare.sql'
}
if (-not (Test-Path -LiteralPath $resolved -PathType Leaf)) {
    Write-Host "[ERROR] 备份文件不存在：$resolved" -ForegroundColor Red
    exit 1
}

$isGzip = $resolved.ToLowerInvariant().EndsWith('.gz')
if (-not ($resolved.ToLowerInvariant().EndsWith('.sql') -or $isGzip)) {
    Write-Host "[ERROR] 只支持 .sql 或 .sql.gz 备份文件：$resolved" -ForegroundColor Red
    exit 1
}

# ---------- 口令处理 ----------
if ([string]::IsNullOrEmpty($Password)) { $Password = $env:MYSQL_PWD }
if ([string]::IsNullOrEmpty($Password)) { $Password = $env:MYSQL_PASSWORD }
if ([string]::IsNullOrEmpty($Password)) { $Password = $env:MYSQL_ROOT_PASSWORD }
if ([string]::IsNullOrEmpty($Password)) {
    Write-Host '[ERROR] 未提供数据库口令：请用 -Password 传入，或设置环境变量 MYSQL_PASSWORD / MYSQL_ROOT_PASSWORD。' -ForegroundColor Red
    exit 1
}

$mysql = Get-Command mysql -ErrorAction SilentlyContinue
if ($null -eq $mysql) {
    Write-Host '[ERROR] 找不到 mysql 客户端，请确认 MySQL 8 客户端已安装并在 PATH 中。' -ForegroundColor Red
    exit 1
}

# ---------- 二次确认 ----------
$fileInfo = Get-Item -LiteralPath $resolved
Write-Host ''
Write-Host '即将执行数据库恢复（会覆盖目标库中的同名表）' -ForegroundColor Yellow
Write-Host "  备份文件 : $($fileInfo.FullName)"
Write-Host "  文件大小 : $([Math]::Round($fileInfo.Length / 1MB, 2)) MB"
Write-Host "  目标实例 : $MysqlHost`:$Port"
Write-Host "  目标库   : $Database"
Write-Host '  该操作不可撤销，建议先对当前库做一次备份。' -ForegroundColor Yellow
Write-Host ''

if (-not $Force) {
    $answer = Read-Host "请输入目标库名 '$Database' 以确认，输入其他内容将取消"
    if ($answer -ne $Database) {
        Write-Host '已取消，未做任何改动。' -ForegroundColor Yellow
        exit 1
    }
}

# ---------- 如需解压，先解到临时文件 ----------
$tempSql = $null
$sqlToImport = $resolved
if ($isGzip) {
    $tempSql = [System.IO.Path]::GetTempFileName()
    Write-Host "解压备份到临时文件：$tempSql"
    $inStream = [System.IO.File]::OpenRead($resolved)
    $outStream = [System.IO.File]::Create($tempSql)
    $gzip = New-Object System.IO.Compression.GzipStream($inStream, [System.IO.Compression.CompressionMode]::Decompress)
    try {
        $gzip.CopyTo($outStream)
    }
    finally {
        $gzip.Dispose()
        $outStream.Dispose()
        $inStream.Dispose()
    }
    $sqlToImport = $tempSql
}

# ---------- 调 mysql 客户端导入 ----------
$oldMysqlPwd = $env:MYSQL_PWD
$proc = $null
try {
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $mysql.Source
    $psi.Arguments = "--default-character-set=utf8mb4 --host=$MysqlHost --port=$Port --user=$User $Database"
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true

    $env:MYSQL_PWD = $Password
    $proc = New-Object System.Diagnostics.Process
    $proc.StartInfo = $psi
    if (-not $proc.Start()) {
        throw '无法启动 mysql 客户端'
    }

    $stderrTask = $proc.StandardError.ReadToEndAsync()
    $stdoutTask = $proc.StandardOutput.ReadToEndAsync()

    Write-Host "导入中：$sqlToImport -> $Database ..."
    $inputStream = [System.IO.File]::Open($sqlToImport, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::Read)
    try {
        $inputStream.CopyTo($proc.StandardInput.BaseStream)
        $proc.StandardInput.BaseStream.Flush()
    }
    finally {
        $inputStream.Dispose()
        $proc.StandardInput.Close()
    }

    $proc.WaitForExit()
    $importExit = $proc.ExitCode
    $stderr = $stderrTask.Result
    $stdout = $stdoutTask.Result

    if ($importExit -ne 0) {
        if (-not [string]::IsNullOrWhiteSpace($stderr)) {
            Write-Host $stderr -ForegroundColor Red
        }
        throw "mysql 导入失败，退出码 $importExit"
    }
    if (-not [string]::IsNullOrWhiteSpace($stderr)) {
        Write-Host $stderr -ForegroundColor Yellow
    }
    if (-not [string]::IsNullOrWhiteSpace($stdout)) {
        Write-Host $stdout
    }

    Write-Host ''
    Write-Host "恢复完成：$Database（来自 $($fileInfo.Name)）" -ForegroundColor Green
    Write-Host '建议继续执行：' -ForegroundColor Green
    Write-Host "  curl -fsS http://127.0.0.1:8080/health"
    Write-Host "  docker compose logs --tail=100 backend"
    exit 0
}
catch {
    Write-Host "[ERROR] 恢复失败：$($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
finally {
    if ($null -ne $proc) {
        $proc.Dispose()
    }
    if ($null -eq $oldMysqlPwd) {
        Remove-Item Env:MYSQL_PWD -ErrorAction SilentlyContinue
    }
    else {
        $env:MYSQL_PWD = $oldMysqlPwd
    }
    if ($null -ne $tempSql -and (Test-Path -LiteralPath $tempSql)) {
        Remove-Item -LiteralPath $tempSql -Force -ErrorAction SilentlyContinue
    }
}
