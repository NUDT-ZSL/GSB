# 射电频带稀有信号诊断内核（rbd_diag）

单机本地运行的 C++17 诊断程序：读取重复实验观测记录与权重缩放副本，输出
逐实验加权稀有比例、越界定位（单一原因类别）、长期累计漂移区间、两档采信
裁定（可采信 / 需重采）以及可回读的有限量证据。仅依赖 C++ 标准库与
GoogleTest（测试用）。

## 1. 输入格式

空白分隔的文本行，每个采样块一行，字段顺序固定：

```
block_id band_config experiment_id valid_channels rare_channels weight
```

- 空行与以 `#` 开头的行被忽略；可任意切分成多个分片文件。
- `weight` 必须为正；`0 <= rare_channels <= valid_channels`；允许
  `valid_channels == 0`（零有效通道块）。
- 同一 `(band_config, experiment_id, block_id)` 重复出现会被拒绝，杜绝
  重复计数。

## 2. 构建与测试

```bash
cmake -S . -B build -DCMAKE_CXX_COMPILER=g++-15 -DCMAKE_BUILD_TYPE=Release
cmake --build build -j
ctest --test-dir build --output-on-failure
```

GoogleTest 依次尝试：系统 `find_package`、`$RBD_GTEST_DIR` /
`/tmp/gtest-root` 本地源码、`FetchContent` 在线拉取。

## 3. 运行

```bash
# 多分片诊断（分片顺序、切分方式不影响结论）
./build/rbd_diag run --shards shard0.txt shard1.txt shard2.txt \
    --evidence evidence.txt --run-id 1

# 权重整体等比缩放副本（系数为正）
./build/rbd_diag run --shards shard0.txt --scale 1000 \
    --evidence evidence.txt --run-id 2

# 回读证据
./build/rbd_diag read-evidence evidence.txt
```

## 4. 关键口径

- 加权稀有比例：`sum(weight * rare/valid) / sum(weight)`。零有效通道块
  `block_ratio=0`，权重计入分母但不产生命中；全通道命中块 `block_ratio=1`，
  分子分母完整计入；两类块都不会被丢弃。
- 越界原因（每实验仅一个主因，优先级从高到低）：
  `ZERO_VALID_BLOCK`、`FULL_HIT_BLOCK`、`WIDE_WEIGHT_SPREAD`
  （max/min 权重比 ≥ 1e3）、`RATIO_DEVIATION`、`DRIFT_EXCURSION`。
  阈值判定带相对保护带，保证数学上等价的缩放/原始输入不会因末位浮点翻转。
- 粘滞分歧：某频带配置内首个越界实验之后的所有实验一律保持越界
  （`STICKY_DIVERGENCE`），不会回退为可采信。
- 漂移区间：解析区间基于当前实验块比率的加权经验方差与块数；块级
  重采样参考独立实现，用于 95% 覆盖校验。放宽档只增大区间倍数，不改变
  固定的漂移逻辑标志，因此越界漏报数不增加。
- 两档裁定：配置内零越界即 `ACCEPTABLE`，否则 `RESAMPLE`，并附依据摘要；
  单实验、单块实验也给出确定裁定。
- 证据留存：每实验最多 4 条，超出覆盖最旧条目；持久化为确定性文本，可
  回读且与最近一轮结论逐字段一致。

## 5. 验收对应

| 要求 | 覆盖测试 |
| --- | --- |
| 比例与独立逐块核算一致、两轮逐字段一致、零/全块保留 | `test_ratio.cpp` |
| 缩放副本相对差 ≤5e-3、裁定与越界清单不变 | `test_scaling.cpp`、`test_scale_perf.cpp` |
| 三类污染块定位、首分歧一致、粘滞不回退、单一主因 | `test_oob.cpp` |
| 漂移区间 95% 覆盖、漏报 ≤1、放宽不增漏报 | `test_drift.cpp` |
| 端到端 ≤90s、留存 ≤32MiB | `test_scale_perf.cpp`（约 1.2 万块实测毫秒级） |
| 分片顺序/切分不变结论、稳定供给 | `test_ingest.cpp` |
| 证据可回读、每实验 4 条环形覆盖 | `test_evidence_verdict.cpp` |
| 两档裁定与依据摘要、单实验/单块确定结论 | `test_evidence_verdict.cpp` |
