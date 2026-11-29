#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
mkdir -p "$ROOT/.local/tk"

cd "$TMP"
apt-get download libtk8.6 libtcl8.6 tk8.6 tcl8.6 libxft2
for package in ./*.deb; do
  dpkg-deb -x "$package" "$ROOT/.local/tk"
done

echo "Tk runtime unpacked under $ROOT/.local/tk"
echo "The diagnostics module preloads it automatically."

