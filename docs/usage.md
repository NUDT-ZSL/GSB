# 使用示例

## 构建

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER=/usr/bin/g++
cmake --build build --parallel "$(nproc)"
ctest --test-dir build --output-on-failure
```

## 基本诊断

```bash
./build/phyto_diagnose artifacts/corpus/base/ledger.csv \
  --taxonomy artifacts/corpus/taxonomy.txt \
  --length-spec artifacts/corpus/length_spec.txt \
  --json artifacts/base-report.json \
  --csv artifacts/base-categories.csv
```

## 多文件与目录

```bash
./build/phyto_diagnose \
  --input data/2026-Q1 \
  --input data/2026-Q1-supplement.csv \
  --taxonomy data/taxonomy.txt \
  --length-spec data/length_spec.txt \
  --out report.json
```

目录中名称含 `taxonomy`、`category`、`length`、`method`、`reference`、`oracle` 或
`report` 的辅助文件不会被误当作台账。

## 旧口径复核

```bash
./build/phyto_diagnose ledger.csv \
  --length-spec length_spec-v2.txt \
  --previous-report report-v1.json \
  --json report-v2.json
```

若版本变化，`report-v2.json` 中会包含：

```json
{
  "methodology": {
    "prior": {
      "methodology_changed": true,
      "status": "pending_recheck_superseded"
    }
  },
  "superseded_previous_intervals": {
    "status": "pending_recheck",
    "count": 43
  }
}
```

## 乱序复核

```bash
./build/phyto_diagnose ledger_shuffled.csv \
  --station-order reverse \
  --voyage-order reverse \
  --json report-shuffled.json
```

比较时移除 `timing` 字段即可验证核心结果逐字段一致。

## 连续压测

```bash
./build/phyto_diagnose artifacts/corpus/triple/ledger.csv \
  --taxonomy artifacts/corpus/taxonomy.txt \
  --length-spec artifacts/corpus/length_spec.txt \
  --benchmark-repeats 20 \
  --format none
```

标准错误会给出 P95 耗时与进程峰值 RSS。

## 一键验收

```bash
./scripts/run_acceptance.sh
```

独立 oracle 用 `fractions.Fraction` 从原始字段重算；验收器另起进程检查耗时和
`/usr/bin/time` 峰值常驻集。
