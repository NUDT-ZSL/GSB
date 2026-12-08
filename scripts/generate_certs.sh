#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CERT_DIR="${1:-$ROOT/certs}"
FORCE="${2:-}"

mkdir -p "$CERT_DIR"

if [[ "$FORCE" != "--force" && -s "$CERT_DIR/old.crt" && -s "$CERT_DIR/old.key" \
  && -s "$CERT_DIR/new.crt" && -s "$CERT_DIR/new.key" \
  && -s "$CERT_DIR/cert-manifest.json" ]]; then
  echo "certificate materials already present: $CERT_DIR"
  exit 0
fi

openssl req -x509 -newkey rsa:2048 -nodes \
  -keyout "$CERT_DIR/old.key" -out "$CERT_DIR/old.crt" \
  -days 3650 -sha256 \
  -subj "/C=CN/ST=Shanghai/L=Shanghai/O=IceWorkshop-Old/CN=ice-old.local" \
  -addext "subjectAltName=DNS:localhost,IP:127.0.0.1"

openssl req -x509 -newkey rsa:2048 -nodes \
  -keyout "$CERT_DIR/new.key" -out "$CERT_DIR/new.crt" \
  -days 3650 -sha256 \
  -subj "/C=CN/ST=Shanghai/L=Shanghai/O=IceWorkshop-New/CN=ice-new.local" \
  -addext "subjectAltName=DNS:localhost,IP:127.0.0.1"

chmod 600 "$CERT_DIR/old.key" "$CERT_DIR/new.key"
python3 "$ROOT/scripts/cert_manifest.py" "$CERT_DIR"
echo "generated old/new self-signed certificate materials in: $CERT_DIR"
