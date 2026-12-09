# 包裹分片推理与核验内核

本工作区交付一套纯 CPU、可本地反复运行的包裹图像分片推理核验内核。它会自建确定性批次、取得单进程全量参数参考、按声明执行 1/2/4/8 片多顺序多投递排列推理，并输出逐样本账目、归属对照、快照、性能内存摘要和两档裁定。

最新完整验收轮次为 `accept-20261209T160826`，结论为 **GO_LIVE（可上线）**。稳定报告见 `artifacts/parcel-shard-kernel/ACCEPTANCE_REPORT.md`，机器可读裁定见 `artifacts/parcel-shard-kernel/final_verdict.json`。

## 一键复跑

```bash
cd /home/liang/feedback/uid42a8691e-default-1236
bash scripts/run_acceptance.sh
```

脚本默认使用：

- `ROOT=artifacts/parcel-shard-kernel`
- 基准批次 `256` 个样本
- 四倍扩样批次 `1024` 个样本
- 独立校准批次 `512` 个样本
- 生产分片数 `8`
- 每个生产性能配置独立进程池重复 `5` 次
- 参考推理与分片样本级前向均使用 `1` 个 Torch 线程，保证同计算形状下逐字段可复算

也可以直接调用 CLI：

```bash
python3 -m parcel_shard_kernel.cli acceptance \
  --root artifacts/parcel-shard-kernel \
  --base-samples 256 \
  --scale-factor 4 \
  --production-shards 8 \
  --performance-repeats 5 \
  --reference-threads 1 \
  --reference-timing-repeats 5 \
  --require-go-live
```

环境只需 Linux/WSL、Python、CPU 版 PyTorch 和 NumPy：

```bash
python3 -m pip install -r requirements.txt
```

当前验证环境为 Python 3.14.4、PyTorch 2.15.0+cpu、NumPy 2.5.5、24 个逻辑 CPU；未使用 GPU。

## 测试

```bash
python3 -m pytest -q
```

测试覆盖参数分片完整覆盖与精确重组、顺序规划、spawn 分片端到端零偏差、快照版本拒绝、首越界定位和耗时/内存互换公式。

## 内核语义

### 输入批次

`prepare` 生成三类确定性数据：

- `data/base/manifest.json`：256 个基准包裹图像。
- `data/scaled/manifest.json`：1024 个四倍扩样包裹图像。
- `data/calibration/manifest.json`：512 个独立校准图像，用于确定性训练 `ParcelRouteCNN`。

每个样本包含唯一 `sample_id`、`barcode`、输入 `route_label`、`collected_at`、`delivery_order`、长短比档位、宽高、图像相对路径和图像文件 SHA-256。图像保存为 `images/<sample_id>.npy`，格式为 `CHW uint8`，并包含 1.0、1.25、1.5、2.0、3.0 五种长短比。

模型为无 BatchNorm 的小型 CPU CNN：卷积通道 `(48, 96, 192, 192)`，经自适应池化和线性层输出 6 条线路概率。校准训练固定随机种子，最终校准集、基准批次和四倍批次对清单线路标签的准确率均为 `1.000000`。

### 参数分片与重组

模型参数按 `state_dict` 顺序展平为同一个 float32 向量，再按声明切成 `N=1/2/4/8` 个连续覆盖区间。每个分片文件记录：

- 分片号与总分片数；
- 在完整参数向量中的 `offset` 和 `length`；
- 分片张量；
- 文件 SHA-256。

`shard_declarations/declaration_n<N>.json` 记录完整参数布局、每片覆盖范围、完整向量 SHA-256 和支持的顺序策略。工作进程重组时会校验覆盖区间连续无重叠、文件校验和、分片长度和重组后向量哈希，再按布局恢复 `state_dict`。测试验证重组张量与原始模型参数逐张量 `torch.equal`。

### 顺序与归属

每次运行先确定运行时投递顺序，再按该顺序将样本连续切给 N 个片；片内可选择：

- `delivery_forward`：保持该片投递顺序；
- `reverse`：片内逆序；
- `sample_id_asc`：标识排序；
- `barcode_asc`：条码排序；
- `hash`：确定性哈希顺序。

必需矩阵在 `base` 和 `scaled` 上各执行 15 个案例：N=1/2/4/8 各两种片内顺序，加 N=4/N=8 两个额外投递打乱与排序压力案例，再加 5 个 N=8 性能重复。N=1 也使用 `multiprocessing.Pool(1)` 独立工作进程，不提供退化为父进程串行的旁路。

所有输出以 `sample_id` 和 `barcode` 为键回收；每条账目记录 `shard_id` 与 `intra_shard_index`。顺序只改变调度和记录位置，不改变样本键、图像预处理形状或单样本前向计算。

## 本轮验收结果

| 闸门 | 要求 | `accept-20261209T160826` 实测 | 结论 |
|---|---|---:|---|
| 逐样本标签 | N=1/2/4/8 与多种顺序必须与参考完全一致 | 30 个案例、30 组账目，标签错配 0 | 通过 |
| 置信度偏差 | 单样本相对偏差 ≤1e-4；N≥4 的 p99 ≤1e-5；越界率 ≤0.1% | 最大相对偏差 0.000e+00，最大 p99 0.000e+00，越界 0 | 通过 |
| 归属 | 投递/片内顺序打乱后错配为 0；条码集合相同；跨切分逐字段一致 | 19,200 次样本-案例比对，字段不一致 0，条码集合异常 0 | 通过 |
| 快照与复算 | 版本/指纹一致，拒绝跨版本混用；账目可复算 | 30 份快照校验、30 份账目重算，异常 0 | 通过 |
| 耗时/内存互换 | S≥2.5；R≤min(2.6, 2.0+0.4(S−2.5)) | S=3.1569；进程树 PSS 比=1.5485；允许上限=2.2628；最大单进程 RSS 比=0.9230 | 通过 |
| 四倍扩样 | 时间增长 ≤3.2；内存增长 ≤2.2；偏差/归属不变 | 时间增长=2.8419；PSS 内存增长=1.0351；扩样矩阵全部通过 | 通过 |

性能计时采用重复中位数：参考为 5 次完整串行推理的中位墙钟 `0.9195s`；N=8 分片性能组为 5 个独立进程池的中位墙钟 `0.2913s`。扩样比较使用同样的 5 次重复中位数：基准分片 `0.2913s`，四倍批次分片 `0.8277s`，时间增长 `2.8419x`；进程树 PSS 峰值聚合分别为 `385.1 MiB` 和 `398.6 MiB`，内存增长 `1.0351x`。

内存同时记录三种口径：

- `tree_pss_peak_bytes`：进程树各进程 PSS 峰值之和，共享库页按比例计入，作为主内存互换指标；
- `max_process_peak_rss_bytes`：协调进程和 worker 的 `/proc` HWM/`ru_maxrss` 最大值；
- `tree_rss_peak_bytes`：进程树 RSS 峰值之和，保留在每个 `run_report.json` 中供审计。

规范运行使用 fork 和共享的 PyTorch 运行时映射，RSS 求和会重复计算共享页，因此裁定主闸门使用 PSS，并额外要求最大单进程 RSS 不超过硬上限。

## 产物位置

稳定入口：

- `artifacts/parcel-shard-kernel/ACCEPTANCE_REPORT.md`：最新一轮人类可读报告。
- `artifacts/parcel-shard-kernel/final_verdict.json`：最新一轮机器可读裁定。
- `artifacts/parcel-shard-kernel/latest-acceptance/`：指向最新轮次目录的符号链接。

轮次目录：

- `artifacts/parcel-shard-kernel/acceptance/<matrix-id>/final_verdict.json`
- `artifacts/parcel-shard-kernel/acceptance/<matrix-id>/ACCEPTANCE_REPORT.md`
- `artifacts/parcel-shard-kernel/runs/base/<matrix-id>/matrix_summary.json`
- `artifacts/parcel-shard-kernel/runs/scaled/<matrix-id>/matrix_summary.json`
- `artifacts/parcel-shard-kernel/runs/reference/<batch>/reference.jsonl`
- `artifacts/parcel-shard-kernel/runs/reference/<batch>/reference_metrics.json`

每个案例目录 `runs/<batch>/<matrix-id>/cases/<case-id>/` 包含：

- `snapshot.json`：片数、参数覆盖范围与哈希、投递顺序、每片片内顺序和批次/模型指纹；
- `sample_results.jsonl`：逐样本标签、置信度、逐类概率、片号和片内序号；
- `sample_account.csv`：逐样本完整偏差账目；
- `deviation_list.csv`：仅列出违规样本，无违规时只含表头；
- `ownership_map.csv`：标识、条码、投递顺序、片号/序号和归属校验；
- `account_summary.json`：统计、分长短比 p99、首个越界样本和闸门结果；
- `run_report.json`：耗时、内存、worker 统计和产物路径；
- `recomputed_verification.json`：从同一输入和结果重算账目后的一致性检查。

## 单命令与排障

查看某轮报告：

```bash
sed -n '1,120p' artifacts/parcel-shard-kernel/ACCEPTANCE_REPORT.md
```

重算单个案例账目：

```bash
python3 -m parcel_shard_kernel.cli verify-run \
  --root artifacts/parcel-shard-kernel \
  --run-dir artifacts/parcel-shard-kernel/runs/base/accept-20261209T160826/cases/n08_reverse
```

只重跑一个显式配置：

```bash
python3 -m parcel_shard_kernel.cli run-config \
  --root artifacts/parcel-shard-kernel \
  --batch base \
  --shard-count 8 \
  --delivery-strategy shuffle \
  --delivery-seed 20261209 \
  --intra-strategy reverse \
  --intra-seed 41027 \
  --run-dir artifacts/parcel-shard-kernel/manual/n8-check
```

若任一逐样本一致性、归属、快照、性能互换或扩样闸门失败，`evaluate` 会写入 `CONTINUE_CONVERGENCE`，且带 `--require-go-live` 的验收命令以退出码 `3` 结束；流水线不会把失败轮次包装成可上线结论。
