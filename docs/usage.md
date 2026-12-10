# 构建与运行

## 1. 构建

```bash
cmake -S . -B build \
  -DCMAKE_CXX_COMPILER=/usr/bin/g++-15 \
  -DCMAKE_BUILD_TYPE=Release
cmake --build build -j
```

GoogleTest 通过 CMake `FetchContent` 自动拉取，无需系统预装。
若 `/tmp` 不可写，可指定 `TMPDIR=$PWD/.tmp`（构建前先 `mkdir -p .tmp`）。

## 2. 生成自带字节样本

```bash
./build/birdstream_gen samples
```

产出：

- `samples/acoustic_events_800k.bs`：约 800 KiB 主样本，异常稀疏注入，
  满足 1%/5% 比例口径；
- `samples/acoustic_events_4m.bs`：约 4 MiB 性能样本；
- `samples/edge_cases.bs`：集中的边界场景；
- `samples/stress_cases.bs`：高密度异常压力样本（验证隔离性，不参与比例口径）。

## 3. 运行接入内核

```bash
./build/birdstream_cli <input.bs> <mode> <outdir>
```

`mode` 取值：`whole|byte|marker|utf8|escape|boundary|burst|mixed`。
`outdir` 产出：

- `writable.jsonl`：可写入当日物种记录的调用；
- `resend.jsonl`：需终端重发的调用（含原因）；
- `cancelled.jsonl`：已取消/丢弃的调用；
- `audit.jsonl`：全量审计记录（含片段字节区间与终态依据）；
- `summary.txt`：运行摘要计数。

非 `whole` 模式会自动与整段对照口径逐字段比对，进程在存在不一致时返回
非零退出码，标准输出打印 `mismatches=`。

## 4. 单元测试与基准

```bash
ctest --test-dir build --output-on-failure   # 45 个 GoogleTest 用例
./build/birdstream_bench                     # 吞吐/时延/内存基准
```

## 5. 达标口径

| 指标 | 门槛 | 实测（4 MiB，混合/突发） |
| --- | --- | --- |
| 六类切分不一致调用/片段 | 0 / 0 | 0 / 0 |
| 截断调用误写入 | 0 | 0 |
| 已结束调用重发率 | ≤ 1% | 远低于 1% |
| 缺参数退回率 | ≤ 5% | 远低于 5% |
| 吞吐 | ≥ 6 MiB/s | 约 78 MiB/s |
| 确认时延 p95 / 最大 | ≤ 5 / 25 ms | 约 0.004 / 0.74 ms |
| 峰值常驻内存 | < 256 MiB | 约 155 MiB |
| 四倍负载内存增幅 | ≤ 30% | 0% |
