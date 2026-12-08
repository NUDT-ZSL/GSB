# 电梯风险排序多进程对齐核验

本项目针对“多进程数据并行训练后，逐设备风险打分、批次归一统计量、设备/站点归属和高危清单不一致”的问题，提供一个固定种子、可重复运行、以单进程全量路径为真值的核验工具。默认覆盖：

- 3 种进程规模：2、4、8；
- 2 种片内顺序：`asc`、`desc`；
- 2 种序列场景：常规场景，以及补齐比例 40%、最短:最长 = 1:20 的短序列压力场景；
- 单进程全量参考、阈值敏感度、相反顺序复跑、进程终止与重启恢复；
- 同轮耗时、进程峰值 RSS，以及逐样本/逐批/归属/清单判定。

最新一次本机验收结果为 `pass`，证据在 `artifacts/elevator_verification/`，入口为 `summary.json` 和 `acceptance.md`。

## 环境与安装

目标环境是 Linux/WSL Ubuntu 和本地 CPU。仓库环境已在 Python 3.14、PyTorch 2.15.0 CPU 上验证。

```bash
cd /path/to/repository
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

如果本机 PyTorch CPU 轮子无法从默认源解析，可使用：

```bash
python -m pip install torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu
```

## 一键复现

```bash
python3 -m elevator_align --output-dir artifacts/elevator_verification
```

命令成功时进程返回码为 0，并输出总状态与报告路径。常用可调参数：

```bash
python3 -m elevator_align \
  --output-dir artifacts/elevator_verification \
  --profiles baseline stress \
  --world-sizes 2 4 8 \
  --batch-size 128 \
  --seed 20261209 \
  --device-count 1024 \
  --samples-per-device 3 \
  --conv-channels 192 \
  --conv-kernel 15 \
  --threshold-quantiles 0.5 0.6 0.7 0.8 0.85 0.9 0.95 \
  --interrupt-world-size 4 \
  --timing-repeats 3
```

命令应在仓库根目录执行；`pytest.ini` 已将仓库根目录加入测试导入路径。

## 数据契约

数据完全由 `DatasetSpec.seed` 和场景参数生成：

- 设备唯一编号：`ELV-<场景>-<序号>`；
- 站点：每台设备绑定一个稳定站点，不能因分片或排序改变；
- 样本唯一标识：`SMP-<场景>-<设备序号>-<日内序号>`，所有比对、归属和清单都以该主键为准；
- 变长序列：记录实际长度、补齐长度、补齐区间和补齐值；
- 告警等级：每条非补齐位置取 1 到 4，样本级记录 `alert_level`；
- 训练标签和固定整数卷积核也保存在数据包中。

`profiles/<场景>/dataset.npz` 含完整数组，`dataset_rows.jsonl` 含逐样本元数据，`dataset_summary.json` 含固定种子的哈希、实测补齐率、实测长度比和特征维度。

## 对齐原理

1. 规范顺序固定为样本唯一标识的字典序，不使用进程到达顺序、站点顺序或数组位置作为身份。
2. 序列特征在 Conv1D 后立即取整为 `int64`；所有训练充分统计量（正/负类计数、一阶和、二阶和）都是整数。
3. 各进程只提交本片的整数统计量；协调进程按场景只做一次精确整数合并，再拟合确定性的对角线性判别排序头和固定校准温度。因此进程数、片内顺序不改变模型参数。
4. 打分按全局样本索引回填，输出前再次按 `sample_id` 排序；设备、站点、告警等级均从同一稳定索引读取，不依赖批次或片内位置。
5. 分数只做固定 14 位小数量化，用于吸收 CPU 后端无意义的最后一位浮点差异；该量化远严格于 `1e-5` 验收线，不改变排序。
6. 批次统计只在一个规范批次内按样本主键顺序使用 `math.fsum` 汇总，包括均值、标准差、分位数、阈值高危数、归一均值和归一标准差。

## 验收结果字段

顶层 `summary.json`：

- `passed` / `status`：全部场景是否通过；
- `dataset_spec`、`world_sizes`、`shard_orders`、`batch_size`：本轮配置；
- `profiles.<场景>`：各场景状态、数据哈希、运行数和明细目录。

`profiles/<场景>/profile_summary.json` 的关键字段：

- `runs[].score_alignment.matching_sample_ratio`：相对偏差不超过 `1e-5` 的样本比例；
- `runs[].batch_alignment.out_of_tolerance_batch_count`：逐批统计量超过 `1e-4` 的批数；
- `runs[].batch_alignment.first_over_tolerance`：若有越界，首个越界批序号、设备标识、站点和样本标识；
- `runs[].batch_alignment.max_deviation_locator`：全轮最大偏差定位，即使未越界也可回看；
- `runs[].device_attribution.misassigned_sample_count`：设备或站点归属错误样本数；
- `runs[].threshold_sensitivity`：各候选阈值高危设备数及与参考清单的差异数；
- `runs[].speed_ratio`、`runs[].memory_ratio`：同轮性能和峰值内存判定；
- `runs[].artifact_hashes`：逐样本主账、逐设备主账、批审计和阈值清单的 SHA-256，便于跨运行自动比对；
- `acceptance.opposite_shard_order_exact`：同进程数相反片内顺序的 0 差异复核；
- `acceptance.threshold_list_difference_non_growing`：清单差异是否随进程数增大而扩大；
- `acceptance.interruption_recovery`：终止时已保留批、恢复后批数、重复批数和恢复后一致性。

## 证据目录

```text
artifacts/elevator_verification/
├── summary.json
├── acceptance.md
├── manifest.json
└── profiles/
    ├── baseline/
    │   ├── dataset.npz
    │   ├── dataset_rows.jsonl
    │   ├── dataset_summary.json
    │   ├── profile_summary.json
    │   ├── reference/
    │   │   ├── device_scores.jsonl
    │   │   ├── batch_audit.jsonl
    │   │   ├── threshold_lists.json
    │   │   ├── threshold_sensitivity.json
    │   │   ├── device_batch_index.json
    │   │   └── run.json
    │   ├── runs/world-<N>__<order>/...
    │   └── resume_demo/...
    └── stress/...
```

`batch_audit.jsonl` 每行保留该批统计量、与参考的逐字段绝对偏差、阈值判定，以及批内样本/设备/站点顺序。`device_scores.jsonl` 是逐样本风险打分主账，以 `sample_id` 唯一标识；`device_risk_scores.jsonl` 是逐设备聚合主账，含站点、最高告警等级、最高/平均风险分和样本标识。`device_batch_index.json` 用于从某台设备直接定位其涉及批次。

`threshold_sensitivity.json` 对每个候选阈值保留：

- 参考清单与当前运行清单的高危设备数；
- 相对参考新增/移除的逐设备记录，含设备编号、站点、告警等级和最高风险分；
- 相对上一个更严格阈值的清单变化；
- 候选阈值来源、各批阈值判定。

## 中断恢复

核验工具会在 `resume_demo/checkpoints/` 中为每个完整全局批原子写入：

- 样本唯一标识、设备、站点、告警等级和规范索引；
- 正/负类计数、一阶/二阶整数统计量；
- 整数特征载荷和批状态。

JSON 账目最后写入，作为该批的提交标记；临时 NPZ/JSON 不会被计账。进程在任意时刻收到 `SIGTERM` 时，已提交批保持可读。重启时按唯一 `batch_id` 装载，只补算缺失批，最终模型仍由全量精确统计量拟合，因此已完成批不会重复计入。

## 性能与内存口径

- 耗时从进程启动前到所有 worker 完成训练统计与打分后停止，包含进程启动、特征计算、训练统计、模型拟合和打分；数据生成与报告落盘不计入同一轮耗时。
- 每个“参考/进程数/顺序”配置同轮重复 `--timing-repeats` 次（默认 3），取墙钟中位数并保留全部原始样本；复测分数必须逐样本完全一致，否则直接判失败。这样既保留真实训练路径，又避免宿主机瞬时负载把一次停顿时报误判为性能不达标。
- `peak_process_rss_bytes` 取协调进程与所有 worker `ru_maxrss` 的最大值，即单个进程的峰值常驻内存；代码页由 fork 共享，不做无意义的 RSS 相加。
- 默认验收要求每个多进程组合 `speed_ratio <= 0.75` 且 `memory_ratio <= 2.5`。

## 测试

```bash
python3 -m pytest -q
```

测试覆盖固定种子数据契约、整数特征不随片内顺序/块大小变化、三个进程数的逐样本/逐批/归属/阈值对齐、越界批定位，以及终止后恢复和重复批检查。
