# Generate a self-signed certificate for local / intranet HTTPS testing.
# Production MUST use a real CA (certbot / cloud provider), not this.
#
# Usage (from repo root):
#   powershell -ExecutionPolicy Bypass -File deploy/gen-selfsigned.ps1 [-Cn your.domain.com] [-Days 365]
#
# Output: deploy/certs/fullchain.pem, deploy/certs/privkey.pem
# NOTE: this file is intentionally ASCII-only so Windows PowerShell 5.1 parses it
#       correctly without a BOM.

param(
    [string]$Cn = "localhost",
    [int]$Days = 365
)

$ErrorActionPreference = "Stop"

$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$certDir = Join-Path $root "deploy\certs"
New-Item -ItemType Directory -Force -Path $certDir | Out-Null

$openssl = "openssl"
$gitOpenssl = "D:\Git\usr\bin\openssl.exe"
if (-not (Get-Command $openssl -ErrorAction SilentlyContinue)) {
    if (Test-Path $gitOpenssl) {
        $openssl = $gitOpenssl
    } else {
        throw "openssl not found. Install Git for Windows (ships openssl) or OpenSSL, then retry."
    }
}

$keyPath = Join-Path $certDir "privkey.pem"
$crtPath = Join-Path $certDir "fullchain.pem"

& $openssl req -x509 -newkey rsa:2048 -nodes `
    -keyout $keyPath -out $crtPath `
    -days $Days -subj "/CN=$Cn" `
    -addext "subjectAltName=DNS:$Cn,DNS:localhost,IP:127.0.0.1"

if ($LASTEXITCODE -ne 0) {
    throw "openssl failed with exit code $LASTEXITCODE"
}

Write-Host "OK: $crtPath"
Write-Host "OK: $keyPath"
Write-Host "Now start: docker compose -f docker-compose.yml -f deploy/docker-compose.tls.yml up -d --build"
Write-Host "Browser will warn about the self-signed cert - that is expected for testing."
