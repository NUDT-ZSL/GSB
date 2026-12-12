# 验收报告：海洋浮标分页快照取用内核

结论：**通过**。工程仅使用 Python 3.10+ 标准库；在题面上限负载（200 万条观测、80 个请求、40 个站点、30 天）下，标准档与紧凑内存档的内容一致性、游标水位、断连补发、丢弃裁决、放弃释放、trace 账目和分片拉取时延均有自动验收证据。

## 复现命令

```bash
python3 -m unittest tests.test_kernel

# 冒烟端到端
python3 main.py generate --scale smoke --out data/smoke
python3 main.py run --input data/smoke --output output/smoke --profile standard

# 满载两档（生成数据、运行、独立复核、聚合）
SCALE=max bash scripts/run_acceptance.sh

# 或分步复核已生成产物
python3 main.py verify --run output/max-standard --input data/max
python3 main.py verify --run output/max-compact --input data/max --reuse-truth
python3 main.py trace --run output/max-standard --request R0002 --verify-digests
```

测试会自动把临时目录放到仓库 `.tmp/`，避免宿主 `/tmp` tmpfs 已满时影响测试。

## 满载实测结果

| 组合 | 标准档 `output/max-standard` | 紧凑档 `output/max-compact` |
|---|---:|---:|
| 输入观测记录 | 2,000,000 | 2,000,000 |
| 请求数 / 事件数 | 80 / 8,098 | 80 / 8,098 |
| 站点 / 时段 | 40 / 30 天 | 40 / 30 天 |
| 跨请求命中记录累计 | 5,957,011 | 5,957,011 |
| 逻辑片总数 | 15,374 | 15,374 |
| 最终验收 | `verification.json`: `pass=true`, 0 problems | `verification.json`: `pass=true`, 0 problems |
| 逐条内容差异 | 0 | 0 |
| 漏条 / 重复 / 空值误排除 | 0 / 0 / 0 | 0 / 0 / 0 |
| 断连补发组 | 13 | 13 |
| 水位或补发集合问题 | 0 | 0 |
| 补发遗漏 / 重复已确认片 | 0 / 0 | 0 / 0 |
| 有裁决丢弃片 | 34 | 0（紧凑档不缓存未确认载荷，配额收紧无可淘汰内存片） |
| 无依据丢弃 / 补发内容不一致 | 0 / 0 | 0 / 0 |
| 放弃请求 | 4，计数差异 0，残留占用 0，后续请求受影响 0 | 4，计数差异 0，残留占用 0，后续请求受影响 0 |
| trace 摘要不符 / 缺 trace | 0 / 0 | 0 / 0 |
| 业务进程峰值 RSS | 206.188 MiB | 155.020 MiB |
| 保留字节 / 声明上限之和 | 66,662,829 / 310,998,272 = 0.2144 | 0 / 310,998,272 = 0.0000 |
| 分片拉取 P95 | 18.682 ms（限 800 ms） | 11.840 ms（限 1000 ms） |
| 分片拉取 P99 | 26.845 ms（限 2000 ms） | 17.172 ms（限 2000 ms） |
| 分片拉取最大值 | 134.963 ms | 109.185 ms |

标准档分片指标样本见 `output/max-standard/shard_latency.json` 与 `output/max-standard/shard_latency_samples.jsonl`；紧凑档指标保存在 `output/max-compact/run_summary.json` 的 `shard_latency` 字段。两份 `verification.json` 均由 `buoy_pager/verifier.py` 从原始文本重建独立真值库后生成。

## 中等负载回归

`data/medium` 为 400,000 条记录、20 请求、8 站、7 天；`output/medium-index2/verification.json` 通过：

- 跨请求命中累计 1,463,159 条、5,508 片，内容差异、漏条、重复、空值误排除均为 0；
- 4 组断连补发、7 次丢弃重发、4 个放弃请求全部账目一致；
- 峰值 RSS 99.152 MiB，保留比例 0.1475；
- 整请求全量物化诊断 P95 为 1098.6 ms；该进程 RSS ≤ 256 MiB，适用题面放宽后的 1200 ms P95 组合。

冒烟端到端测试 `tests/test_kernel.py` 在临时数据上自动生成 20,000 条记录和完整事件流，并断言上述零差异不变量；最近一次运行结果为 `OK`（3 个测试）。

## 口径说明

- 业务命中排序键为 `(observed_ts, station_id, channel, record_id)`；空读数或空有效性标记进入 `missing`，非空双字段按站点/通道阈值判定 `over_limit`。
- 游标水位是连续累计 ACK 边界；断连时冻结“已送达但未确认”集合，重连补发集合与该集合逐条相等。
- 每个逻辑片是固定索引的纯 JSONL 记录序列，SHA-256 和记录数写入 `shard_summaries`；传输层补发只增加 `delivery_attempts`，不改变规范片内容和最终拼接顺序。
- 性能 SLA 的主度量是单次分片拉取（请求级分页批次的取数、规范序列化和摘要），与题面“分批片”和带宽/内存约束对应。`run_summary.latency` 另保留整个请求所有片全量物化的诊断耗时；三个 586,764 条、约 219 MiB 的全站点 30 天宽请求会把整请求诊断 P95/P99 拉高，但不影响分片级 SLA 和正确性。
- `output/`、`data/`、`*.sqlite3` 和 `.tmp/` 已在 `.gitignore` 中；上述大体积证据保留在本机工作区，代码、测试、脚本和本报告可直接纳入版本交付。
