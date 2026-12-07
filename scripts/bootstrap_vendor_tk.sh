#!/usr/bin/env bash
set -euo pipefail

# Reproduce the optional project-local Tk fallback without root.
# It downloads Ubuntu packages and extracts only the runtime files into vendor/tk-runtime.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
RUNTIME="${PROJECT_ROOT}/vendor/tk-runtime"
WORKDIR="$(mktemp -d)"
trap 'rm -rf "${WORKDIR}"' EXIT

mkdir -p "${RUNTIME}/python" "${RUNTIME}/lib"
mkdir -p "${RUNTIME}/xdg-data/fonts"
cd "${WORKDIR}"
apt-get download \
  python3-tk python3.14-tk tk8.6 tcl8.6 \
  libtcl8.6 libtk8.6 libxft2 libxrender1 libxext6 libx11-6 \
  libxau6 libxdmcp6 libxcb1 libfontconfig1 libfreetype6 libpng16-16t64 \
  libbrotli1 libuuid1 fonts-wqy-microhei

mkdir -p extract
for deb in *.deb; do
  dpkg-deb -x "${deb}" extract
done

cp -a extract/usr/lib/python3.14/tkinter "${RUNTIME}/python/tkinter"
mkdir -p "${RUNTIME}/python/lib-dynload"
cp -a extract/usr/lib/python3.14/lib-dynload/_tkinter*.so "${RUNTIME}/python/lib-dynload/"
cp -a extract/usr/lib/x86_64-linux-gnu/. "${RUNTIME}/lib/"
cp -a extract/usr/share/tcltk "${RUNTIME}/tcltk"
cp -a extract/usr/share/fonts/truetype/wqy/wqy-microhei.ttc "${RUNTIME}/xdg-data/fonts/"
fc-cache -f "${RUNTIME}/xdg-data/fonts" >/dev/null 2>&1 || true

echo "Vendor Tk runtime and Chinese font installed under ${RUNTIME}"
