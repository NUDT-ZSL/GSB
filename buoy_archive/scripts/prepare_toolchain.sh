#!/usr/bin/env bash
# 准备 g++ 与 make 系统工具链（仅校验/复用系统工具，不引入第三方包）。
# 生成 build_env.sh，供 run_all.sh 与 Makefile 使用。
set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJ_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
ENV_FILE="$PROJ_DIR/build_env.sh"
TOOLBIN="$PROJ_DIR/toolbin"

log() { echo "[toolchain] $*"; }

find_working_gxx() {
  local cand
  for cand in "g++" "/usr/bin/g++" "g++-15" "/usr/bin/g++-15" "g++-14" "/usr/bin/g++-14" "clang++"; do
    if command -v "$cand" >/dev/null 2>&1 || [ -x "$cand" ]; then
      local real
      real="$(command -v "$cand" 2>/dev/null || echo "$cand")"
      local testbin
      testbin="$(mktemp /tmp/ba_gxx_XXXXXX)"
      if echo 'int main(){return 0;}' | "$real" -std=c++17 -O2 -x c++ - -o "$testbin" 2>/dev/null && "$testbin" >/dev/null 2>&1; then
        rm -f "$testbin"
        echo "$real"
        return 0
      fi
      rm -f "$testbin"
    fi
  done
  return 1
}

find_working_make() {
  local cand
  for cand in "make" "/usr/bin/make" "/home/liang/tmp/aptmake/root/usr/bin/make" "gmake"; do
    if command -v "$cand" >/dev/null 2>&1 || [ -x "$cand" ]; then
      local real
      real="$(command -v "$cand" 2>/dev/null || echo "$cand")"
      if "$real" --version >/dev/null 2>&1; then
        echo "$real"
        return 0
      fi
    fi
  done
  return 1
}

GXX_BIN="$(find_working_gxx || true)"
MAKE_BIN="$(find_working_make || true)"

if [ -z "$GXX_BIN" ]; then
  log "未找到可用 g++，尝试通过 apt 安装 g++/make（需要权限）..."
  if command -v apt-get >/dev/null 2>&1; then
    if sudo -n apt-get update -qq && sudo -n apt-get install -y -qq g++ make; then
      GXX_BIN="$(find_working_gxx || true)"
      MAKE_BIN="$(find_working_make || true)"
    fi
  fi
fi

if [ -z "$GXX_BIN" ] || [ -z "$MAKE_BIN" ]; then
  echo "[toolchain] 错误：无法准备 g++/make，请在 WSL Ubuntu 上执行: sudo apt-get install -y g++ make" >&2
  exit 1
fi

mkdir -p "$TOOLBIN"
ln -sfn "$GXX_BIN" "$TOOLBIN/g++"
ln -sfn "$(dirname "$GXX_BIN")/gcc" "$TOOLBIN/gcc" 2>/dev/null || true
ln -sfn "$MAKE_BIN" "$TOOLBIN/make"

{
  echo "# 由 prepare_toolchain.sh 生成，可重新生成"
  echo "export BA_CXX='$GXX_BIN'"
  echo "export BA_MAKE='$MAKE_BIN'"
  echo "export BA_TOOLBIN='$TOOLBIN'"
  echo "export PATH='$TOOLBIN':\$PATH"
} > "$ENV_FILE"

log "g++  : $GXX_BIN ($("$GXX_BIN" --version 2>/dev/null | head -1))"
log "make : $MAKE_BIN ($("$MAKE_BIN" --version 2>/dev/null | head -1))"
log "环境文件: $ENV_FILE"
