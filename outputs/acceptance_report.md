# 验收核对总报告

**总体结论：✅ 全部验收项通过**

| # | 验收项 | 结果 | 证据 |
|---:|---|:---:|---|
| 1 | 固定种子确定性生成（两次生成完全一致） | ✅ PASS | seed=20261203，任务 38，事件 61 |
| 2 | 三 schema 配额归一/字段映射/跨版本差异 | ✅ PASS | schema 版本=[1, 2, 3]，映射行=39，差异条=40，单位换算抽查=通过 |
| 3 | 独立参考排队器逐任务逐时刻核对（裁决/队列/账目/顺序） | ✅ PASS | 比较点 308，差异 0，检查点 74，任务 38 |
| 4 | 同种子由参考排队器重建完全相同输入并得到相同裁决 | ✅ PASS | 重建事件 61，复跑比对差异 0 |
| 5 | 边界覆盖：容量恰好不足（t=45，3 任务 / 2 槽） | ✅ PASS | T-A01->INST-MS-A@45, T-A02->INST-MS-A@45, T-A03 排队(rank_no=3, 轮后位置=1)，t=55 BASE-MS-B1 完成释放 INST-MS-B 槽位，T-A03 当轮准入 INST-MS-B（等待 10 分钟） |
| 6 | 边界覆盖：同优先级等待时长接近（t=125，等待 7′ vs 6′，1 个释放槽） | ✅ PASS | t=125 BASE-GC-B1 释放 INST-GC-B 唯一空闲槽；GC 组内 T-G04(P2,waited=7,rank=2) 凭更长等待准入 INST-GC-B；T-G05(P2,waited=6,rank=3) 因槽满排队；T-G03(P3,waited=25) 优先级更低；全局队列同刻还含跨能力任务 T-Q03 |
| 7 | 增量重算 vs 全量重算（17 个变更事件，闭包+后缀+账目） | ✅ PASS | 17 个场景全部一致 |
| 8 | 主变更场景前后对比可观测（扩容提前准入 / 配额上调放行） | ✅ PASS | t=60 扩容改变 T-B01 裁决=True；t=95 配额上调改变 T-Q02 裁决=True |
| 9 | 首差异定位器（故障注入可定位首个差异任务与事件序号） | ✅ PASS | 定位=T-A03@t45，event_seq=8，field=queue_position |
| 10 | SQLite 持久化与按任务/时刻回查 | ✅ PASS | 表行数={'dim_instruments': 7, 'dim_reservations': 4, 'dim_tasks': 38, 'dim_quota_specs': 12, 'events': 61, 'normalization_diffs': 40, 'decisions': 234, 'queue_positions': 196, 'ledger_entries': 480, 'admission_order': 38, 'recompute_scenarios': 17}；T-A03@≤60 裁决行=2；T-Q02 账本行=2 |

## SQLite 持久化行数

| 表 | 行数 |
|---|---:|
| `dim_instruments` | 7 |
| `dim_reservations` | 4 |
| `dim_tasks` | 38 |
| `dim_quota_specs` | 12 |
| `events` | 61 |
| `normalization_diffs` | 40 |
| `decisions` | 234 |
| `queue_positions` | 196 |
| `ledger_entries` | 480 |
| `admission_order` | 38 |
| `recompute_scenarios` | 17 |

## 产物文件

- `原始样本 generated_inputs.json`: `/home/liang/feedback/uid42a8691e-default-802/outputs/generated_inputs.json`
- `归一模型 normalized_model.json`: `/home/liang/feedback/uid42a8691e-default-802/outputs/normalized_model.json`
- `归一报告 normalization_report.md`: `/home/liang/feedback/uid42a8691e-default-802/outputs/normalization_report.md`
- `调度轨迹 schedule_trace.json`: `/home/liang/feedback/uid42a8691e-default-802/outputs/schedule_trace.json`
- `调度报告 schedule_report.md`: `/home/liang/feedback/uid42a8691e-default-802/outputs/schedule_report.md`
- `配额账本 quota_ledger.csv`: `/home/liang/feedback/uid42a8691e-default-802/outputs/quota_ledger.csv`
- `配额账目 quota_accounts.json`: `/home/liang/feedback/uid42a8691e-default-802/outputs/quota_accounts.json`
- `配额报告 quota_report.md`: `/home/liang/feedback/uid42a8691e-default-802/outputs/quota_report.md`
- `参考核对 reference_comparison.json`: `/home/liang/feedback/uid42a8691e-default-802/outputs/reference_comparison.json`
- `参考报告 reference_report.md`: `/home/liang/feedback/uid42a8691e-default-802/outputs/reference_report.md`
- `增量结果 incremental_result.json`: `/home/liang/feedback/uid42a8691e-default-802/outputs/incremental_result.json`
- `增量报告 incremental_report.md`: `/home/liang/feedback/uid42a8691e-default-802/outputs/incremental_report.md`
- `SQLite 数据库`: `/home/liang/feedback/uid42a8691e-default-802/outputs/lab_scheduler.db`

## 回查示例

```bash
python run.py query --task T-A03 --at 60
python run.py query --task T-Q02
```
