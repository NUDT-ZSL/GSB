# 固件分发链路多探针健康判定与归因（GSB）

面向“分发节点升级后终端升级状态不再上报”的运维场景，在无真实链路的条件下，
用固定种子的确定性生成器产出多探针多跳探测采样与升级事件，完成装载校验、
逐跳健康态判定、端到端路径传播、故障跳段归因、设备静默映射与快照版本守卫。

## 环境准备

```bash
python3 --version            # 已在 Python 3.14 验证
pip install -r requirements.txt   # 仅依赖 NumPy（分位时延/丢包向量计算）
```

## 运行方式（python -m 入口）

```bash
python3 -m gsb generate   # 仅生成确定性原始采样与升级事件 -> outputs/raw/
python3 -m gsb run        # 全管线：生成/校验/判定/归因/快照/核对，退出码 0 表示核对通过
python3 -m gsb review     # 版本守卫下加载历史快照，复盘停滞时段与中断时段对齐
python3 -m gsb conflict   # 构造配置版本漂移，演示旧快照与新探针配置混用被拒绝
```

所有逻辑时间均为窗口号 × `tick_seconds`，不读取墙钟时间，重复运行产物字节级一致。

## 目录结构

| 路径 | 职责 |
| --- | --- |
| `configs/scenario.json` | 场景配置：拓扑、阈值、探针/路径、内嵌真值（中断/降级/失联/静默） |
| `gsb/generator.py` | 固定种子确定性生成器，固定行位注入 5 条脏记录 |
| `gsb/loader.py` | 探针/跳号/窗口/网段归属校验，输出带字段路径与行位的结构化错误清单 |
| `gsb/health.py` | NumPy 窗口指标（丢包率、失败计数、P50/P90）与三态滞后状态机 |
| `gsb/pathprop.py` | 自下而上路径传播、端到端判定表、矛盾采样分界证据 |
| `gsb/attribution.py` | 局部中断/上游传播/探针侧异常归因、设备静默映射、网段排查顺序与汇总 |
| `gsb/reference.py` | 独立纯 Python 逐跳重算参考实现（不用 NumPy、不复用主流程） |
| `gsb/verify.py` | 内嵌真值核对 + 参考实现逐窗口比对 |
| `gsb/snapshot.py` | 原子快照写入与 `config_version`/探针指纹版本守卫 |
| `gsb/pipeline.py` | 全管线编排与回滚复盘对齐 |

## 判定口径

- 单窗口严重度：失败次数达 `window_fail_count` 且零成功或 P90 ≥ 中断阈值 → 中断；
  失败达阈值或丢包率/P90 达降级阈值 → 降级；否则可用。
- 三态状态机：连续 `interrupt_enter_streak`/`degraded_enter_streak` 个窗口进入中断/降级，
  连续 `recover_streak` 个健康窗口恢复；探针心跳缺失窗口全跳置 `probe_unreachable`。
- 端到端：路径上首个中断跳为分界跳；分界跳上游中断而下游仍有成功应答时保留矛盾证据。
- 归因：多数存活探针在同一跳中断且无上游中断覆盖 → 局部中断；被上游中断区间覆盖 →
  上游传播；单探针心跳长时间缺失 → 探针侧异常。
- 设备静默：停滞窗口数达 `device_stall_windows` 且未 `COMPLETED`；静默区间被中断候选覆盖
  判为 `link_caused`，否则判为 `device_side_suspect`（无法排除设备侧升级失败）。

## 产物（outputs/）

- `raw/`：`probe_samples.jsonl`、`upgrade_events.jsonl`、`gen_manifest.json`（含注入错误清单）。
- `results/load_report.json`：装载错误（字段路径 + 行位 + 原始记录）与逐探针跳序号清单。
- `results/health_series.json`：逐探针逐跳健康态序列与每次切换依据的指标值。
- `results/end_to_end_table.json`：逐探针逐窗口端到端判定与矛盾分界证据。
- `results/fault_attribution.json`：故障候选、归因证据、受影响设备、排查顺序、网段汇总。
- `results/verification_report.json`：20 项真值/参考实现核对结果。
- `results/health_snapshot.json`：带版本与探针指纹的整体替换快照。
- `results/version_conflict_report.json`：`conflict` 子命令产出的版本冲突报告。

## 验收结论

`python -m gsb run` 当前输出 `核对 20/20 通过，总体结论: PASS`，覆盖：
内嵌中断跳段切换时刻容差、降级区间、探针失联区间、9 台设备静默归因、
独立参考实现逐跳与端到端逐窗口一致、5 条注入脏记录全部拦截且不进入健康判定、
上游中断下游偶答矛盾证据存在；两次独立运行全部产物 SHA-256 一致。
