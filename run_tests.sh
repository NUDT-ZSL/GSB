#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -f "$ROOT/fontconfig/fonts.conf" ] && [ -z "${FONTCONFIG_FILE:-}" ]; then
  export FONTCONFIG_FILE="$ROOT/fontconfig/fonts.conf"
fi
for PREFIX in "${TK_PREFIX:-}" /home/liang/.feedback/tkprefix "$ROOT/.local/tk"; do
  if [ -n "$PREFIX" ] && [ -d "$PREFIX/usr/lib/x86_64-linux-gnu" ]; then
    export LD_LIBRARY_PATH="$PREFIX/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    export TCL_LIBRARY="$PREFIX/usr/share/tcltk/tcl8.6"
    export TK_LIBRARY="$PREFIX/usr/share/tcltk/tk8.6"
    break
  fi
done

cd "$ROOT"
exec python3 -m unittest discover -s tests -v "$@"

