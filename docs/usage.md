# 使用说明

## 构建

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER=/usr/bin/g++
cmake --build build -j"$(nproc)"
ctest --test-dir build --output-on-failure
```

可执行文件：

- `build/gsb_net`：主入口；
- `build/gsb_sparse`、`build/controlnet_sparse`：同行为兼容入口；
- `build/gsb_selftest`：独立断言测试；
- `build/gsb_network_gtest`：找到 GTest 时构建。

## 生成语料

```bash
./build/gsb_net generate --out artifacts/acceptance/base --profile base
./build/gsb_net generate --out artifacts/acceptance/scale3 --profile 3x
./build/gsb_net generate --out artifacts/acceptance/mixed --profile mixed
```

档位：

| profile | 点数 | 连边记录 | 波段 |
| --- | ---: | ---: | ---: |
| `base` | 50,000 | 501,252 | 3 |
| `3x` | 150,000 | 1,503,558 | 9 |
| `mixed` | 60,000 | 601,482 | 3 |
| `tiny` | 96 | 580 | 3 |

生成器包含稠密行、5000/30000 点长链、密网、孤立点、仅自环点、全作废点、有效标志点、
重复/反向重复、整段作废及改正量越界点。

## 整测区分析

```bash
./build/gsb_net analyze \
  --points artifacts/acceptance/base/points.tsv \
  --edges artifacts/acceptance/base/edges.tsv \
  --out artifacts/acceptance/base-run \
  --batch-size 4096 \
  --correction-limit 1000000
```

也可用 `--corpus DIR` 自动读取 `DIR/points.tsv` 与 `DIR/edges.tsv`。

跨批序复核：

```bash
./build/gsb_net analyze --corpus artifacts/acceptance/base \
  --out artifacts/acceptance/base-run-reordered \
  --batch-size 1 --shuffle-seed 20261211 --edges-first \
  --correction-limit 1000000
```

上面两次运行的点改正量、法方程项、行账目、点裁决和复测清单逐字节一致。

## 基准

全图单次调用：

```bash
./build/gsb_net bench --corpus artifacts/acceptance/base \
  --calls 300 --warmup 20 --correction-limit 1000000 \
  --out artifacts/acceptance/base-bench.json
```

固定非零元预算的连续外部调用：

```bash
./build/gsb_net bench --corpus artifacts/acceptance/base \
  --calls 200 --warmup 20 --batch-nonzeros 2000000 \
  --correction-limit 1000000 \
  --out artifacts/acceptance/base-batched.json
```

报告字段包括每次调用非零元数、总吞吐、p50/p95/p99/max 与 `VmHWM`。

## 常驻会话

```bash
./build/gsb_net serve
```

一行一条命令，一行一条 JSON 回包：

```text
POINTS path/to/points.tsv [batch-size]
EDGES path/to/edges.tsv [batch-size]
SHUFFLE seed
BUILD [correction-limit]
SUMMARY
CORRECTION P00000001
WRITE output-directory
RESET
PING
QUIT
```

连续调用只重建点结果缓冲区，不累积历史批次；原始连边在建图后释放。

## 独立对账

```bash
python3 tools/reference_oracle.py \
  --corpus artifacts/acceptance/base \
  --out artifacts/acceptance/base-oracle \
  --correction-limit 1000000

python3 tools/compare_outputs.py \
  --actual artifacts/acceptance/base-run \
  --expected artifacts/acceptance/base-oracle \
  --report artifacts/acceptance/base-compare.json
```

## 一键验收

```bash
bash scripts/run_acceptance.sh
```

该脚本构建、运行 CTest、生成三档语料、执行跨批序重放、运行独立 Python 参照、比较
全部逐点与法方程项、校验行账目与清单守恒，并检查全图/固定预算性能和峰值 RSS。
最终报告写入 `artifacts/acceptance/acceptance-report.json`。
