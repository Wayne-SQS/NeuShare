#!/usr/bin/env bash
# Generate a self-signed certificate for local / intranet HTTPS testing.
# Production MUST use a real CA (certbot / cloud provider), not this.
#
# Usage (from repo root):
#   bash deploy/gen-selfsigned.sh [CN] [DAYS]
set -euo pipefail

CN="${1:-localhost}"
DAYS="${2:-365}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CERT_DIR="$ROOT/deploy/certs"
mkdir -p "$CERT_DIR"

openssl req -x509 -newkey rsa:2048 -nodes \
    -keyout "$CERT_DIR/privkey.pem" \
    -out "$CERT_DIR/fullchain.pem" \
    -days "$DAYS" -subj "/CN=$CN" \
    -addext "subjectAltName=DNS:$CN,DNS:localhost,IP:127.0.0.1"

echo "OK: $CERT_DIR/fullchain.pem"
echo "OK: $CERT_DIR/privkey.pem"
echo "Now run: docker compose -f docker-compose.yml -f deploy/docker-compose.tls.yml up -d --build"
