# 训练步瓶颈归因内核

面向共享 GPU 集群夜间批量训练的本地归因工具：把每个训练步拆成**计算、通信、空等**
三类区间，按并行组与设备两个维度输出瓶颈排序、配额超限清单、通信热点窗与带证据的
处置建议。全部计算在本机完成，不访问外部集群或真实训练服务。

## 环境准备

```bash
python3 --version            # 已在 Python 3.14 验证
python3 -m pip install -r requirements.txt
```

## 目录结构

```
attribution/            归因内核包
  parser.py             事件流/配额/台账解析、训练步索引与区间合法性校验
  reconcile.py          计算/通信/空等三区间切分与恒等式核对
  ranking.py            拖尾、通信突增、空等标记与双维度瓶颈排序
  policy.py             配额阈值判定、热点归集与建议生成
  persistence.py        runs/history 持久化、批次索引与回查
  pipeline.py           主编排与两次运行差异比对
  cli.py / __main__.py  命令行入口
tools/generate_samples.py  固定种子确定性样例生成器（不导入 attribution 包）
samples/                五个内置场景的 JSONL 样例
tests/                  unittest 验收测试（14 个用例）
runs/history/           历史归因报告与批次索引的持久化目录
```

## 判定规则

- 训练步总时长取并行组同步屏障窗口（最早开始到最晚结束），屏障前等待计入空等。
- 逐设备核对 `计算 + 通信 + 空等 = 总时长`（容差 2e-6 秒），不满足即标记
  `sum_mismatch`，并保留原始事件行证据。
- 结构校验同时覆盖区间重叠（`overlapping_intervals`）与通信早于计算
  （`comm_before_compute`）。
- 计算拖尾：设备计算时长 ≥ 同组同步中位数的 1.5 倍。
- 通信突增：设备通信时长 ≥ 同组同步中位数的 1.5 倍；连续步合并为通信热点窗。
- 空等：设备空等占比 ≥ 40%。
- 配额：声明配额等于阈值记 `at_limit`（建议抢占），大于阈值记 `over_limit`（建议缩容）。
- 排序按瓶颈出现次数降序，同分按设备/并行组标识字典序；每个被标记对象恰好一条建议，
  不新增未标记对象。

## 命令用法

```bash
# 1. 生成固定种子样例（逐字节可复现）
python3 tools/generate_samples.py

# 2. 对单个场景执行归因并持久化到 runs/history
python3 -m attribution run \
  --events samples/compute_tail/events.jsonl \
  --quotas samples/compute_tail/quotas.jsonl \
  --specs  samples/compute_tail/device_specs.jsonl \
  --batch-id batch-compute_tail

# 3. 同一事件流连跑两次，逐训练步复算并输出差异清单
python3 -m attribution replay \
  --events samples/comm_spike/events.jsonl \
  --quotas samples/comm_spike/quotas.jsonl \
  --specs  samples/comm_spike/device_specs.jsonl \
  --batch-id batch-comm_spike --save

# 4. 历史回查与跨批次比对（配额调整前后）
python3 -m attribution history
python3 -m attribution fetch --batch-id batch-compute_tail --section suggestions
python3 -m attribution compare --batch-a batch-a --batch-b batch-b

# 一键演练全部场景
./run_demo.sh

# 验收测试
python3 -m unittest discover -s tests -v
```

## 内置场景

| 场景 | 预期瓶颈归属 | 预期建议 |
| --- | --- | --- |
| `baseline` | 无 | 无 |
| `compute_tail` | `pg-a-d01` 计算拖尾（3 个训练步） | 抢占 |
| `comm_spike` | `pg-a-d02` 通信突增，`pg-a` 热点窗 step-03~step-04 | 通信优化 |
| `quota_boundary` | `pg-a` 恰等于阈值、`pg-b` 超过阈值 | 抢占 / 缩容 |
| `contradiction` | 重叠、通信早于计算、三区间和不一致三类时序矛盾 | 不产建议，仅保留证据 |

## 持久化报告

每次运行写入 `runs/history/<batch_id>.report.json`（规范化 JSON、键排序、无时间戳噪声），
并在 `runs/history/index.json` 登记批次索引，支持按训练批次标识回查与调整前后比对。
