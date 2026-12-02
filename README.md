# WAL 段回收判定系统（纯 Python 标准库）

面向艺术品来源索引库 WAL 段回收场景：在删除任何段之前，给出可解释、可审计、可重复的判定——
哪些段可回收、哪些段被什么条件挡下、最小安全重做位点落在哪个 LSN，并沉淀带版本号的回收账目。

## 运行环境

- Python 3（开发验证版本 3.14），仅使用标准库，无需第三方包、无需外部数据库。
- 样本生成器与判定程序同目录，样本与所有输出均落本地文件。

## 目录结构

- `RULEBOOK.md`：唯一规则来源（RP/BR/AR/CC/IS/E 编号体系），账目条目均回引规则编号。
- `generate_samples.py`：固定种子 `20261203` 的确定性样本生成器。
- `walrecycle/`：判定包（加载校验、引擎、区间集合、快照、报告、CLI）。
- `acceptance_test.py`：12 项验收测试（含手工推导、边界等号、增量字节稳定性、退出码）。
- `run_demo.sh`：端到端一键演示。

## 使用方式

```bash
python3 generate_samples.py --out data          # 生成确定性样本
python3 -m walrecycle.cli judge --scenario data/handcrafted --output out/handcrafted --mode full
python3 -m walrecycle.cli judge --scenario data/handcrafted_m1 --output out/handcrafted --mode incremental
python3 -m walrecycle.cli readback --output out/handcrafted --version v001 --scenario data/handcrafted_m2
python3 acceptance_test.py                       # 验收测试
```

每次判定在输出目录生成 `v001/、v002/…` 版本快照，内含：

- `snapshot_header.json`：版本号、输入指纹、M 及其全部来源、参与/未参与副本、覆盖异常、对照口径结果。
- `entries.jsonl`：逐段账目（每行一个确定性 JSON，未受影响段在增量时逐字节复用）。
- `incremental_diff.json`：受影响段清单与新旧判定差异。
- `decision_report.json` / `audit_report.txt`：机读汇总与人工审计报告。
- `readback.json`：旧快照回读结果，按输入指纹标出 `basis_current` / `basis_stale`。

## 核心口径

- 最小安全重做位点 `M = min(最新检查点 redo LSN, 参与副本保留位点, 恢复窗口下界 LSN)`。
- 副本可用性：`RP-1` 已上报 replay；`RP-2` 未上报但有活跃槽取 restart_lsn；`RP-3` 活跃槽但
  restart 缺失，保守取最早段起点；`RP-4` 无活跃槽不参与最小值并显式标记。
- 主阻断原因按 `AR-1` 固定优先级唯一归因：归档缺失 → 副本滞后 → 窗口未覆盖 → 检查点 redo，
  其余命中原因全部保留为次级清单。
- 等号边界显式声明：`BR-1a`（M 等于段起点保留该段）、`BR-2`（检查点 LSN 等于所属段起点保留）、
  `BR-4`（副本位点等于段末尾不算越过）、`BR-5`（窗口下界等于段末尾不算覆盖）。
- `CC-1/CC-2`：独立的整数闭区间集合运算构造保留集 `H` 与回收集 `R=U−H`，与规则引擎逐段比对，
  不一致直接以 `E2001` 失败，禁止输出回收结论。

## 结构校验退出码

| 场景 | 错误码 | 退出码 |
| --- | --- | --- |
| 起始 LSN > 结束 LSN | E1001 | 11 |
| 段间闭区间重叠 | E1002 | 12 |
| 检查点 LSN 越出覆盖 | E1003 | 13 |
| 窗口下界 < 最早段起点 | E1004 | 14 |
| 段号重复 / LSN 非法 / schema | E1005/E1010/E1099 | 15/16/2 |
| 检查点登记段不一致 | E1007 | 17 |

校验失败只写 `validation_error.json`，不生成任何快照、不给任何可回收结论。

## 手工验收样例（data/handcrafted）

段 1–7、10（8/9 断链，8000–8999 LSN 空洞），检查点 redo=5500，窗口下界=4500，
副本 north=6000、west-lag=2500、south-silent 从未上报且无槽（RP-4 不参与）。
推导 `M=min(5500,6000,2500,4500)=2500`，仅 seg1 满足 `end_lsn < M` 可回收；
seg3 主原因为归档缺失（同时命中副本滞后），seg2 被 west-lag 的 BR-4 等号规则挡下。
两次增量分别验证归档补齐与副本追赶：未受影响段账目行逐字节不变，旧快照回读可标出全部过期条目。
