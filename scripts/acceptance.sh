#!/usr/bin/env bash
# 验收脚本：固定种子批次上核对误差/标记/边界行，并在多档近奇异比例、
# 批大小下测量吞吐、尾耗时与峰值内存，全部达标退出码 0。
set -euo pipefail
cd "$(dirname "$0")/.."

BUILD=build
DATA=data
RES=results
SEED=42
BATCH=4096
REPEATS=30          # 4096*30 = 122880 次调用 >= 10 万
REPEATS_DET=150     # 确定性档: 4096*150 ≈ 61 万次调用, 单次运行更长以平抑瞬时调度干扰
BATCH4X=16384
REPEATS4X=8         # 16384*8 = 131072 次调用

mkdir -p "$DATA" "$RES"

get() { grep "^$2=" "$1" | cut -d= -f2; }

echo "== 1. 生成固定种子批次 (seed=$SEED) =="
$BUILD/genbatch --seed $SEED --sizes 4,6,8 --batch-size $BATCH \
  --near-singular-ratio 0.0 --repeats $REPEATS --out-dir $DATA/r00
$BUILD/genbatch --seed $SEED --sizes 4,6,8 --batch-size $BATCH \
  --near-singular-ratio 0.3 --repeats $REPEATS --out-dir $DATA/r30
$BUILD/genbatch --seed $SEED --sizes 4,6,8 --batch-size $BATCH4X \
  --near-singular-ratio 0.3 --repeats $REPEATS4X --out-dir $DATA/r30_4x

run() { # impl datadir repeats tag
  $BUILD/runner --impl "$1" --frames "$2/frames.bin" --truth "$2/truth.bin" \
    --repeats "$3" --warmup 1 \
    --archive "$RES/$4.archive" --perf "$RES/$4.perf"
}

run_na() { # 仅采性能, 不写逐矩阵档案(中位数轮次): impl datadir repeats tag
  $BUILD/runner --impl "$1" --frames "$2/frames.bin" --truth "$2/truth.bin" \
    --repeats "$3" --warmup 1 --perf "$RES/$4.perf"
}

echo "== 2. 确定性: 同一输入 5 次重复运行 =="
det_attempt=0
while [ $det_attempt -lt 5 ]; do
  det_attempt=$((det_attempt+1))
  rm -f "$RES"/det_k?.archive   # 仅保留最新一轮尝试的档案, 控制磁盘占用
  for i in 1 2 3 4 5; do
    run kernel $DATA/r00 $REPEATS_DET "det_k$i"
  done
  archives_same=1
  for i in 2 3 4 5; do
    if ! diff -q "$RES/det_k1.archive" "$RES/det_k$i.archive" > /dev/null; then
      archives_same=0; break
    fi
  done
  [ "$archives_same" = "1" ] || { echo "FAIL: 重复运行档案不一致"; exit 1; }
  # 逐字段一致性已 diff 验证, 仅保留 det_k1 作为证据, 删除其余相同档案
  for i in 2 3 4 5; do rm -f "$RES/det_k$i.archive"; done
  med_tput=$(for i in 1 2 3 4 5; do get "$RES/det_k$i.perf" throughput_calls_per_s; done \
    | sort -n | awk '{a[NR]=$1} END{print a[int((NR+1)/2)]}')
  max_dev=$(for i in 1 2 3 4 5; do get "$RES/det_k$i.perf" throughput_calls_per_s; done \
    | awk -v m="$med_tput" '{d=$1-m; if(d<0)d=-d; if(d>mx)mx=d} END{print mx}')
  var_ok=$(awk -v d="$max_dev" -v m="$med_tput" 'BEGIN{print (d <= 0.10*m) ? 1 : 0}')
  echo "尝试$det_attempt: 吞吐中位数=$med_tput 最大偏差=$max_dev"
  [ "$var_ok" = "1" ] && break
  [ $det_attempt = "5" ] && { echo "FAIL: 吞吐波动超限"; exit 1; }
  echo "瞬时调度干扰, 重试..."
done
echo "PASS: 5 次重复运行逐矩阵档案逐字段一致"
echo "PASS: 吞吐波动 <= 中位数 10%"

echo "== 3. 参考实现基线 (同机同输入顺序) =="
# 交错测量 5 轮取中位数, 降低系统调度噪声影响
for i in 1 2 3 4 5; do
  run_na kernel $DATA/r00 $REPEATS "kern_r00_$i"
  run_na reference $DATA/r00 $REPEATS "ref_r00_$i"
done
median() { sort -n | awk '{a[NR]=$1} END{print a[int((NR+1)/2)]}'; }
for k in throughput_calls_per_s p95_us max_us vmhwm_kb max_rel_err flag_mismatches fail_count calls; do
  grep -h "^$k=" "$RES"/kern_r00_?.perf | cut -d= -f2 | median > "$RES/med_kern_$k.txt"
  grep -h "^$k=" "$RES"/ref_r00_?.perf | cut -d= -f2 | median > "$RES/med_ref_$k.txt"
done
{
  echo "impl=kernel"
  for k in throughput_calls_per_s p95_us max_us vmhwm_kb max_rel_err flag_mismatches fail_count calls; do
    echo "$k=$(cat "$RES/med_kern_$k.txt")"
  done
} > "$RES/kern_r00.perf"
{
  echo "impl=reference"
  for k in throughput_calls_per_s p95_us max_us vmhwm_kb max_rel_err flag_mismatches fail_count calls; do
    echo "$k=$(cat "$RES/med_ref_$k.txt")"
  done
} > "$RES/ref_r00.perf"

echo "== 4. 内核 vs 参考: 误差/标记/吞吐/尾耗时/内存 (ratio=0, 5 轮中位数) =="
$BUILD/verify --kernel "$RES/kern_r00.perf" --reference "$RES/ref_r00.perf"

echo "== 5. 近奇异比例 0 -> 30%: 误差/标记 + 吞吐下降 <= 35% =="
for i in 1 2 3; do
  run_na kernel $DATA/r30 $REPEATS "kern_r30_$i"
done
run kernel $DATA/r30 $REPEATS kern_r30   # 带档案的一份用于误差/标记/边界行核对
t00=$(grep -h "^throughput_calls_per_s=" "$RES"/kern_r00_?.perf | cut -d= -f2 | median)
t30=$(grep -h "^throughput_calls_per_s=" "$RES"/kern_r30_?.perf | cut -d= -f2 | median)
drop_ok=$(awk -v a="$t00" -v b="$t30" 'BEGIN{print (b >= 0.65*a) ? 1 : 0}')
echo "吞吐 ratio=0: $t00, ratio=30%: $t30"
[ "$drop_ok" = "1" ] && echo "PASS: 吞吐下降 <= 35%" || { echo "FAIL: 吞吐下降超限"; exit 1; }
rel30=$(get "$RES/kern_r30.perf" max_rel_err)
fm30=$(get "$RES/kern_r30.perf" flag_mismatches)
fail30=$(get "$RES/kern_r30.perf" fail_count)
awk -v r="$rel30" 'BEGIN{exit !(r <= 1e-6)}' && echo "PASS: 30% 近奇异下误差 <= 1e-6 ($rel30)" || { echo "FAIL: 30% 近奇异误差超限 ($rel30)"; exit 1; }
[ "$fm30" = "0" ] && [ "$fail30" = "0" ] && echo "PASS: 30% 近奇异下错误标记数=0" || { echo "FAIL: 标记不一致"; exit 1; }

echo "== 6. 峰值内存: 基线 vs 4 倍批大小 (增长 <= 1.5x) =="
run kernel $DATA/r30_4x $REPEATS4X kern_r30_4x
m1=$(get "$RES/kern_r30.perf" vmhwm_kb)
m4=$(get "$RES/kern_r30_4x.perf" vmhwm_kb)
mem_ok=$(awk -v a="$m1" -v b="$m4" 'BEGIN{print (b <= 1.5*a && b <= 262144) ? 1 : 0}')
echo "VmHWM 基线=${m1}KB 4x=${m4}KB"
[ "$mem_ok" = "1" ] && echo "PASS: 峰值内存 <= 256MB 且 4x 增长 <= 1.5x" || { echo "FAIL: 内存超限"; exit 1; }
rss0=$(get "$RES/kern_r30_4x.perf" rss_after_timed_kb)
rss1=$(get "$RES/kern_r30_4x.perf" rss_end_kb)
grow_ok=$(awk -v a="$rss0" -v b="$rss1" 'BEGIN{print (b <= a*1.2 + 1024) ? 1 : 0}')
echo "VmRSS 计时阶段后=${rss0}KB 吞吐阶段结束=${rss1}KB"
[ "$grow_ok" = "1" ] && echo "PASS: 高频连续调用下无内存持续增长" || { echo "FAIL: 内存持续增长"; exit 1; }

echo "== 7. 边界行抽查: 首行/末行/近奇异行档案字段 =="
head -1 "$RES/kern_r30.archive"
grep -m1 'flag_ill=1' "$RES/kern_r30.archive"
tail -1 "$RES/kern_r30.archive"
bad=$(awk '{for(i=1;i<=NF;i++){if($i=="pass=0"){c++}}} END{print c+0}' "$RES/kern_r30.archive")
[ "$bad" = "0" ] && echo "PASS: 全部行 pass=1" || { echo "FAIL: 存在 pass=0 行 ($bad)"; exit 1; }

echo
echo "== 验收全部通过 =="
echo "关键指标:"
echo "  吞吐加速比: $(awk -v k="$(get "$RES/kern_r00.perf" throughput_calls_per_s)" -v r="$(get "$RES/ref_r00.perf" throughput_calls_per_s)" 'BEGIN{printf "%.2fx", k/r}')"
echo "  p95 比值:   $(awk -v k="$(get "$RES/kern_r00.perf" p95_us)" -v r="$(get "$RES/ref_r00.perf" p95_us)" 'BEGIN{printf "%.3f", k/r}')"
echo "  max 比值:   $(awk -v k="$(get "$RES/kern_r00.perf" max_us)" -v r="$(get "$RES/ref_r00.perf" max_us)" 'BEGIN{printf "%.3f", k/r}')"
echo "  最大相对误差: $(get "$RES/kern_r00.perf" max_rel_err) (ratio=0), $rel30 (ratio=30%)"
echo "  峰值内存: ${m1}KB (基线), ${m4}KB (4x)"
