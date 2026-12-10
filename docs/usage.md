# 使用说明

## 构建

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=/usr/bin/g++
cmake --build build --parallel "$(nproc)"
ctest --test-dir build --output-on-failure
```

只需要 C++17 标准库、CMake、g++/clang++；无 GoogleTest 或第三方依赖。

## 生成台账

```bash
./build/pollinator generate --out artifacts/corpus/baseline --seed 20261211 --scale 1
./build/pollinator generate --out artifacts/corpus/triple --seed 20261211 --scale 3
```

输出：

```text
artifacts/corpus/baseline/ledger.txt
artifacts/corpus/baseline/corpus.json
artifacts/corpus/triple/ledger.txt
artifacts/corpus/triple/corpus.json
```

## 生成独立参考

```bash
python3 tools/reference_oracle.py \
  --ledger artifacts/corpus/baseline/ledger.txt \
  --out artifacts/baseline-reference.json
```

参考实现只使用 Python 标准库，直接从原始整数记录重算点估计、区间宽度、类别和排序。

## 汇总

```bash
./build/pollinator analyze \
  --ledger artifacts/corpus/baseline/ledger.txt \
  --out artifacts/baseline-report.json
```

不传 `--out` 时输出到标准输出。`validate` 可用于快速检查台账字段与声明规模：

```bash
./build/pollinator validate --ledger artifacts/corpus/baseline/ledger.txt
```

## 基准

```bash
./build/pollinator bench \
  --ledger artifacts/corpus/triple/ledger.txt \
  --repeat 10 \
  --out artifacts/triple-bench.json
```

`bench` 每轮都从读入台账开始计时，并报告 `mean_ms`、`p95_ms`、`max_ms` 和内部
`peak_rss_kib`。

## 独立验收

```bash
python3 tools/verify_acceptance.py \
  --root "$PWD" \
  --binary build/pollinator \
  --baseline-ledger artifacts/corpus/baseline/ledger.txt \
  --baseline-report artifacts/baseline-report.json \
  --baseline-reference artifacts/baseline-reference.json \
  --triple-ledger artifacts/corpus/triple/ledger.txt \
  --triple-report artifacts/triple-report.json \
  --triple-reference artifacts/triple-reference.json \
  --verification-out artifacts/acceptance-report.json
```

验收器默认在基准档重复 10 轮、三倍档重复 3 轮计算 95 分位耗时，并另起进程测量峰值
常驻内存。`--skip-measure` 可跳过资源测量以便快速检查数据结论。

## 一键验收

```bash
./scripts/run_acceptance.sh
```

完整日志保存在 `artifacts/run-acceptance.log`。
