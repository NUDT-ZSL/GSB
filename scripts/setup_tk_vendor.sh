#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENDOR="$ROOT/.vendor/tkroot"
DEBS="$ROOT/.vendor/tk_debs"
mkdir -p "$DEBS" "$VENDOR"

cd "$DEBS"
apt-get download libtk8.6 libtcl8.6 tcl8.6 tk8.6 libxft2
for package in ./*.deb; do
    dpkg-deb -x "$package" "$VENDOR"
done

printf 'Tk runtime extracted under %s\n' "$VENDOR"
