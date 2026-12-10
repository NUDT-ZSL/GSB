# 使用与验收操作

## 构建

需要 C++17 编译器、CMake ≥ 3.16 与网络（首次配置会拉取 GoogleTest
v1.17.0；也可用 `-DCHESSSTREAM_GTEST_SRC=<gtest-src>` 或环境变量
`CHESSSTREAM_GTEST_SRC` 指定本地 googletest 源码离线构建）。

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j"$(nproc)"
ctest --test-dir build --output-on-failure
```

本机 PATH 中的 `g++` 包装器可能指向已删除的 relay 工具链；CMakeLists
会在未显式指定编译器时回退到 `/usr/bin/g++-15`，也可显式：

```bash
cxx=/usr/bin/g++ cmake -S . -B build -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER=/usr/bin/g++
```

一键脚本：`scripts/run_acceptance.sh`（配置 + 构建 + ctest + 打印摘要）。

## 生成语料

```bash
./build/chess_gen artifacts/corpus
```

产出 `chess_scale.bin`（约 27 MiB，2700 分支 × 20–40 节点）、
`chess_fault.bin`（27 个注入畸形分支 + 末尾挂起分支）与四类边界文件、
`mini.bin`。语料由固定种子确定性生成，可重复。

## 全量验收驱动

```bash
./build/chess_acceptance --artifact-dir artifacts/runs \
    --corpus-dir artifacts/corpus
echo $?   # 0 表示全部硬性检查通过
```

它会：生成/复用语料；对九种切分形态做 27 MiB 逐节点等价与前缀检查点
核对；校验故障隔离、计划原因/区间/最后节点、四类边界；写出账目与审计；
并派生 `chess_bench` 子进程对 whole/batch64/small_blocks/burst 及五种
切分形态做吞吐、p95 时延与峰值 RSS 门限。证据：

- `artifacts/runs/acceptance-report.json`（机器可读总报告）
- `artifacts/runs/summary.txt`（人读摘要与指标表）
- `artifacts/runs/bench_<mode>.json`（各形态子进程指标）
- `artifacts/runs/delivery_ledger_clean.jsonl` /
  `delivery_ledger_fault.jsonl`（配送账目，≤256 KiB）
- `artifacts/runs/binary_ledger_*.bin`（定长账目）
- `artifacts/runs/branch_audit_*.jsonl` / `incidents_fault.jsonl`
  （回查记录）

## 单形态基准

```bash
./build/chess_bench --corpus artifacts/corpus/chess_scale.bin \
  --mode batch64 --out artifacts/runs/bench_batch64.json
# mode: whole byte_at_a_time marker_split utf8_split escape_split
#       boundary burst small_blocks batch64 mixed
```

## 作为接入内核使用（CLI）

```bash
./build/chess_cli run --input artifacts/corpus/mini.bin --mode boundary \
  --ledger /tmp/ledger.jsonl --audit /tmp/audit.jsonl \
  --incidents /tmp/incidents.jsonl --binary-ledger /tmp/ledger.bin

./build/chess_cli query --input artifacts/corpus/chess_scale.bin \
  --branch b000029 --seq 25
```

库 API 见 `include/chessstream/receiver.hpp`：`Receiver::feed` 可在任意
字节边界重复调用，`finish()` 唯一收束挂起分支；`store()` 提供分支查询与
`ancestorPath`；`outcomes()`/`incidents()` 提供账目与回查数据。

## 单元测试

```bash
./build/chess_tests                 # 50 个用例
./build/chess_tests --gtest_filter='ChunkEquivalence.*'
```
