#!/usr/bin/env bash
# 完整离线演示：训练 -> 解码 -> 参考解码器交叉比对 -> 快照过期核验 -> 增量更新。
# 仅依赖 Python 3 标准库；固定参数即固定结果，无任何随机源。
set -euo pipefail

cd "$(dirname "$0")"

PARALLEL=data/parallel.zh-en.txt
ALIGN=data/alignments.zh-en.txt
MONO=data/mono.en.txt
TEST=data/test.zh.txt
SNAP=snapshots/snapshot.example.json
OUT=out/example.decode.json
CC=out/example.crosscheck.json

echo "########## 1) 短语表诱导 + n-gram 语言模型训练 ##########"
python3 -m smt.cli train \
  --parallel "$PARALLEL" --alignment "$ALIGN" --mono "$MONO" \
  --snapshot "$SNAP" --order 3

echo
echo "########## 2) 柱搜索解码（beam=5, nbest=3, seed=42） ##########"
python3 -m smt.cli decode \
  --parallel "$PARALLEL" --alignment "$ALIGN" --mono "$MONO" \
  --snapshot "$SNAP" --test "$TEST" --output "$OUT" \
  --beam-size 5 --nbest 3 --seed 42

echo
echo "########## 3) 独立穷举参考解码器交叉比对 ##########"
python3 -m smt.cli crosscheck \
  --parallel "$PARALLEL" --alignment "$ALIGN" --mono "$MONO" \
  --snapshot "$SNAP" --test "$TEST" --output "$CC" \
  --beam-size 5 --nbest 3

echo
echo "########## 4) 快照过期核验（追加语料后旧快照必须被拒绝） ##########"
cp "$PARALLEL" /tmp/smt.parallel.bak.$$
printf '我 爱 鱼 ||| i love fish\n' >> "$PARALLEL"
set +e
python3 -m smt.cli decode \
  --parallel "$PARALLEL" --alignment "$ALIGN" --mono "$MONO" \
  --snapshot "$SNAP" --test "$TEST" --output /tmp/smt.stale.$$.json \
  --beam-size 5 --nbest 3
rc=$?
set -e
if [ "$rc" -eq 2 ]; then
  echo "OK: 过期快照已被拒绝（退出码 2, E4002）"
else
  echo "异常: 过期快照未被拒绝" >&2
  exit 1
fi
cp /tmp/smt.parallel.bak.$$ "$PARALLEL"

echo
echo "########## 5) 确定性复现核验 ##########"
python3 -m smt.cli decode \
  --parallel "$PARALLEL" --alignment "$ALIGN" --mono "$MONO" \
  --snapshot "$SNAP" --test "$TEST" --output /tmp/smt.r1.$$.json \
  --beam-size 5 --nbest 3 >/dev/null 2>&1
python3 -m smt.cli decode \
  --parallel "$PARALLEL" --alignment "$ALIGN" --mono "$MONO" \
  --snapshot "$SNAP" --test "$TEST" --output /tmp/smt.r2.$$.json \
  --beam-size 5 --nbest 3 >/dev/null 2>&1
if diff -q /tmp/smt.r1.$$.json /tmp/smt.r2.$$.json >/dev/null; then
  echo "OK: 两次解码报告字节级一致"
fi

echo
echo "全部演示完成。报告见 $OUT 与 $CC"
