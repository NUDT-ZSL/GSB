# 验收报告（ACCEPTANCE）

任务：区域供热调度平台换热站多段上传分片回收裁决。实现为纯 Python 3 标准库
包 `heat_reclaim/` + 入口 `run.py`，样本由确定性生成器 `heat_reclaim/generator.py`
（种子 `20261208`）落盘到 `data/`，验收由 `python3 run.py verify` 与
`python3 -m unittest discover -s tests` 自动执行。

复现命令（工作区根目录）：

```bash
python3 run.py generate
python3 run.py run --input data/sample --output output/sample --run-id demo-sample-001
python3 run.py verify            # 退出码 0 = 全部通过
bash scripts/run_demo.sh         # 全流程 + 11 个 unittest
```

最近一次干净运行结果：`output/verify_report.json` 中 `overall_pass=true`，
场景手写断言 **32/32 通过**，推送对账专项核对 5 项全部通过，11 个 unittest
全部 `OK`（Python 3.14.4，`/home/liang/.feedback/python-base/bin/python3`
与系统 `python3` 一致）。

## 需求逐条核对

| 需求 | 实现位置 | 证据 / 结果 |
| --- | --- | --- |
| 1 分片目录归一、字节/最后活动汇总、重复上报覆盖次数 | `heat_reclaim/catalog.py` | 主样本 8 会话 / 28 终态分片；S1 的 p001/p002/p004、S2 的 p000 各有 1 次覆盖，`session_catalog.json` 记录 `report_count/overwrite_count/report_history`；单测 `CatalogTests` 验证乱序/同时刻决胜 |
| 2 对象引用闭包 + 策略保护关系、多来源全列、策略版本 | `heat_reclaim/closure.py` | 主样本 16 个受保护分片；S4 p000–p003 同时含直接叶子对象与传递组合对象 `OBJ-BUNDLE-20261103-ST04`；S1 p002/p003、S5 p000 为对象+策略双来源；来源带 `policy@version`（如 `POL-HEAT-RET-01@v1`） |
| 3 过期会话清单、过期依据、受阻分片标注 | `heat_reclaim/expiry.py` | 主样本 6 个过期会话（含边界会话 `HS-20261107-ST02-B`：截止 `2026-12-07T23:00Z`，as_of `2026-12-08T00:00Z` 届满）；4 个 `blocked_by_protection`（S1/S2/S4/S5）并逐片列出来源；单测验证 `as_of == deadline` 判过期、提前 1 小时不过期 |
| 4 旧→新选取未受保护过期分片、容量核算、缺口与来源构成 | `heat_reclaim/reclaim.py` | 主样本回收 7 片 / 1,048,288 B，回收后 3,841,904 ≤ 4,000,000（余 158,096）；旧→新累计轨迹与容量达标最小前缀（前 5 片、释放 908,288 B）齐备；构成分区 1,987,792（对象）/1,204,112（仅策略）/650,000（窗口内），合计 3,841,904 |
| 5 清单与闭包严格不相交、回收后引用完整、冲突定位对象与策略 | `heat_reclaim/integrity.py` | 主样本 `integrity_check.ok=true`，交集 `[]`，11 条对象声明引用回收后全部存在；故障注入把 `SC2-COVERED#p001` 强塞入清单时，冲突定位到对象 `OBJ-S2-DUAL` 与策略 `POL-S2-COVER@v7` |
| 6 策略变更增量重算 + 复用 + 版本 + 逐分片一致 | `heat_reclaim/incremental.py` | `data/policy_evolution/v1→v2`：3 条规则变更（01 选择器扩到 ST-01 且 v1→v2、02 扩到 p002/p003 且升 v2、04 启用并升 v2）+ 新增 `POL-HEAT-EMERG-05`；**重算 17 片 / 复用 11 片**；增量合并 vs 整体重算 vs 独立基准三者 28 片全部一致（`output/policy_evolution/equivalence_report.json` 三个 `match=true`）；v2 回收集缩为 5 片 / 460,000 B，缺口 430,192 B，增量结果同样复现 |
| 7 按会话/逻辑时刻持久化裁决、版本区分新旧、可回看 | `heat_reclaim/ledger.py` | `output/sample/ledger/`（JSONL 事件流 + `by_session/` + `shard_history.json` + `latest_decisions.json`）；重提交流 `output/resubmit/` 中 `RS-SESSION-1#p000` 版本 1 `reclaim`（10-01 时刻）→ 版本 2 `retain`（12-07 补传晚时刻），旧事件保留；`python3 run.py ledger --ledger output/resubmit/ledger --session RS-SESSION-1` 可回看 |
| 8 生成器内嵌基准逐分片核对 + 三类样本 + 缺口分支 + 首个不一致定位 | `heat_reclaim/generator.py`、`reference.py`、`verify.py` | 见下“三类必现样本”与“故障定位” |

## 三类交叠样本与容量缺口分支（均可复现）

`python3 run.py verify` 对每个样本执行独立基准逐分片比对 + 手写断言，结果：

- **样本 1 `data/scenarios/s1_object_overlap/`（对象×过期会话交叠 / 闭包过滤）**
  6 分片基准差异 0；8/8 断言通过。`SC1-OLD#p002`、`#p003` 被已提交对象
  `OBJ-S1-REF` 引用 → 裁决 `retain`；会话 `SC1-OLD` 标注
  `blocked_by_protection`，受阻分片恰为 `[p002, p003]`；可回收清单恰为
  `[SC1-OLD#p000, #p001, #p004]`（旧→新）。
- **样本 2 `data/scenarios/s2_policy_session/`（策略覆盖整段会话）**
  6 分片基准差异 0；11/11 断言通过。策略 `POL-S2-COVER@v7` 以
  `session_prefix=SC2-COVERED` 覆盖整段 4 分片，全部 `retain` 且会话受阻分片
  为全量 4 片；`SC2-COVERED#p001` 同时被对象 `OBJ-S2-DUAL` 与策略
  `POL-S2-COVER@v7` 保护，双来源全部列明；对照会话 `SC2-FREE` 两片入回收。
- **样本 3 `data/scenarios/s3_cap_gap/`（回收后容量恰好不足）**
  10 分片基准差异 0；13/13 断言通过。账面：总占用 100,000；安全回收
  `SC3-RECLAIM` 4 片共 40,000；回收后 60,000；上限 50,000 →
  **剩余缺口恰好 10,000**（= 单个 10,000 B 分片），`gap_branch=true`；
  剩余构成按来源拆分：对象保护 20,000（2 片）、仅策略保护 20,000（2 片）、
  窗口内保留 20,000（2 片）；清单与闭包交集为空、完整性 PASS。
  单元测试另覆盖上限恰为 60,000 时缺口 0 的边界。

## 首个不一致分片与原因定位（故障注入）

`verify` 不依赖“永远正确”的实现，主动注入两类故障并验证定位能力，
结果写入 `output/verify_report.json -> fault_injection`：

- 把 `SC1-OLD#p002` 的裁决由 `retain` 篡改为 `reclaim` 后，逐分片比对给出的
  **首个不一致**为 `shard_id=SC1-OLD#p002, field=decision`
  （expected `retain` / actual `reclaim`，原因：与独立基准不一致）。
- 把双保护分片 `SC2-COVERED#p001` 强行加入回收清单后，完整性核对输出冲突：
  定位到对象 `OBJ-S2-DUAL` 与策略 `POL-S2-COVER@v7`，证明冲突可定位到具体
  对象与策略。

## 与既有推送记录对账

主样本 `data/sample/push_records.json` 含 6 条推送：4 条会话汇总 `matched`；
`PUSH-RPT-S3-20261028-EARLY` 因推送后补入 `S3#p002` 判 `drift`；
历史回收推送 `PUSH-PLAN-RP-20261201` 含 9 片，其中 7 片仍可回收、
`HS-20261020-ST02-A#p002`（策略保护）与 `HS-20261105-ST05-A#p001`
（策略保护）判 `push_conflict` 并附来源，避免按旧推送误删。对账结论见
`output/sample/reconciliation.json`。

## 测试与产物

- 单元/验收测试：`python3 -m unittest discover -s tests -v` → `Ran 11 tests ... OK`，
  其中 `GeneratorAcceptanceTests` 在临时目录重新生成数据并运行完整 `run_verify`，
  断言 32 项场景检查与 5 项推送对账核对全过、增量等价、台账版本与故障定位均成立；
  CLI 用例覆盖 `run`/`verify` 退出码、产物以及 `--incremental-state`
  增量结果与整体重算逐分片一致（17 重算 / 11 复用）。
- 关键产物：`output/sample/`（主样本全套报告 + 台账 + `report.md`）、
  `output/verify_report.json`（验收结论）、
  `output/policy_evolution/`（需求 6 三跑与等价证据）、
  `output/resubmit/`（需求 7 版本证据）、
  `output/verify_work/`（verify 内部独立复现的演示工作目录）。

## 环境准备

仅需 Python 3.10+ 标准库；无第三方依赖、无网络/外部服务。
WSL Ubuntu 上使用 `/home/liang/.feedback/python-base/bin/python3`（3.14.4）
或系统 `python3` 均可。若后续希望用 pytest，`pyproject.toml` 已配置
`testpaths=["tests"]`，现有 unittest 用例同样可被 pytest 收集。
