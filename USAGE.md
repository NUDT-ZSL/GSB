# 共享 GPU 分子推理归因内核

纯 Python 3 标准库实现（`sqlite3 / json / math / random / hashlib / argparse`），
无需第三方包、GPU 或外部服务。固定种子生成请求流、设备台账、显存/算力采样、
通信记录与批次时间片，内核按请求切分三段等待区间，标记显存边界与通信热点，
产出带证据行的配额/迁移建议，并持久化到 SQLite、给出重载逐字节一致的摘要校验值。

## 快速运行

```bash
python3 main.py              # 生成 seed=20261202 的数据集 -> 归因 -> 落库 -> 重载校验
python3 main.py selftest     # 193 项人工真值/边界/突增/证据/重载断言
python3 selftest.py          # 同上，直接运行验收脚本
python3 -m attribution       # 等价入口（支持同样的子命令）
```

回查与校验：

```bash
python3 main.py request REQ-00009        # 按请求标识回查分解 + 时间片占用证据行
python3 main.py model MODEL-BETA         # 按模型标识回查全部分解/标记/热点/建议
python3 main.py checksum                 # 从 SQLite 重载结果束并输出 SHA256
python3 main.py run --seed 42 --db /tmp/a.db --out /tmp/out
```

## 目录与产物

- `attribution/generator.py`：固定种子生成器；`generate_dataset(seed)` 构造主场景，
  `build_handcrafted_fixture()` 构造人工验收真值数据集。
- `attribution/kernel.py`：切分、核对、汇总排序、显存边界、通信突增、建议与覆盖、
  canonical JSON 与 SHA256。
- `attribution/storage.py`：SQLite schema、`write_all`、`load_bundle`、
  `get_request_detail`、`get_model_detail`。
- `attribution/report.py`：`attribution_report.md` / `attribution_report.json` /
  `canonical_bundle.json` / `summary_checksum.txt`。
- `attribution/pipeline.py`：端到端编排与重载字节比对。
- `main.py`：CLI 入口；`selftest.py`：验收自测。
- `data/attribution.db`：本地 SQLite（原始输入表 + 结果表 + 证据表 + 检查记录）。
- `output/`：报告、canonical 结果束、校验值、重载校验、种子输入快照。

## 归因契约

- 时间均为整数逻辑毫秒。每个请求以其所在批次时间片的 `[开算时刻, 结束时刻]` 为界：
  `排队 = 开算 - 到达`，`计算 = 结束 - 开算`，`通信 = 完成 - 结束`。
- 总延迟取请求流记录的 `total_latency_ms`（缺失时取 `完成-到达`）。
  核对 `排队+计算+通信 == 总延迟`；不等时保留原值、记录差额 `delta` 并置
  `consistent=0`，绝不静默修正。主场景刻意注入 2 条记账不一致请求
  （`REQ-00009` 差额 -41ms、`REQ-00016` 差额 +57ms）。
- 输出排序：分解按 `(完成时刻, 请求标识)`；模型按 `排队+通信` 降序、同键按模型标识
  字典序；设备按三段合计降序、同键按设备标识字典序。
- 显存边界：模型峰值样本取 `(峰值降序, 时刻升序, 样本标识)` 的稳定最大值，
  与所在设备 `mem_quota_mb` 比较，输出 `EQUAL_QUOTA`（幅度 0）与
  `STRICT_EXCEED`（幅度 `peak-quota`）及超限逻辑时刻、样本证据行。
- 通信突增：窗 `COMM-Wxx` 与前一相邻窗比较 `本窗流量/前窗流量 >= 1.8`；
  突增窗关联所有通信等待区间 `[批次结束, 请求完成)` 与窗 `[start,end)` 相交的模型。
- 建议口径：被标记模型（排队+通信超阈值 / 显存边界 / 突增窗关联）各一条
  `REDUCE_CONCURRENCY_QUOTA`；被标记设备（三段合计超阈值或承载显存边界模型）
  各一条 `MIGRATE_DEVICE`，目标设备按“配额-主因模型峰值”余量最大、标识字典序稳定选取。
  每条建议携带 `IVL:`（区间序号）、`EVID:`（设备占用证据行）、
  `MEM:`（超限时刻样本）、`COMM:`（通信窗序号）等证据标识；
  `coverage` 保证标记主体与建议主体一一覆盖，未标记对象不产生建议。

## 可重复性与校验值

结果束经 `json.dumps(sort_keys=True, separators=(",",":"), ensure_ascii=False)`
规范化后计算 SHA256，写入 `output/summary_checksum.txt` 与数据库 `run_meta`。
流水线把结果写入 SQLite 后，再从规范化表 `load_bundle` 重建同构结果束，
比较 canonical 字节（`output/canonical_bundle.json` 与
`output/canonical_bundle.reloaded.json` 应 `cmp` 一致）并写
`output/reload_verification.json`。固定种子重复运行校验值不变；
`python3 selftest.py` 内对临时目录完整跑一遍该流程并断言逐字节一致。

## 验收对照

`selftest.py` 第 1–8 组断言对应任务验收：人工三区间真值逐段求和核对与不一致分支；
显存 `M-TEST-X` 恰好等于 10000/配额、`M-TEST-Y` 6200>5000（+1200）；
突增窗 `TW3`（400/110≈3.6364）关联 `M-TEST-X/M-TEST-Y` 且排除负样本；
建议证据行与覆盖完整性（含未标记 `M-TEST-Z`/`DEV-TEST-C` 不得出现建议）；
SQLite 回查与重载摘要一致；固定种子主场景锚点回归。
