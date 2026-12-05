# 逐帧修复流水线 SLI / 错误预算 / 阶段裁决

本项目是一个仅依赖 Python 3 标准库（`sqlite3`、`json`、`random`、`argparse`、`unittest` 等）的本地决策流水线，用于把逐帧修复批次按逻辑时间切分到滚动 SLI 窗口，核算错误预算，叠加发布推进/回滚事件，并把剩余预算重新分配给后续高风险帧型批次。

## 一键运行

在仓库根目录执行：

```bash
python3 film_sli_budget/run_pipeline.py
```

默认会按固定种子 `20261206` 重新生成数据，执行完整分析、边界验收、增量/全量对账、SQLite 持久化和报告输出。退出码为 `0` 表示内置验收全部通过。

其他常用命令：

```bash
# 只生成 data/generated/*.json
python3 film_sli_budget/run_pipeline.py generate --seed 20261206

# 只运行三类边界样本、真值复算和对账验收
python3 film_sli_budget/run_pipeline.py check

# 运行 8 个 unittest 用例
python3 film_sli_budget/run_tests.py

# 独立生成脚本
python3 film_sli_budget/generate_data.py 20261206
```

## 主要产物

- `data/generated/main_dataset.json`：主场景事件、配置、未来批次和内嵌帧级真值。
- `data/generated/boundary_samples.json`：预算恰好耗尽、阶段边界骤升、跨两个窗口边界三类样本。
- `data/generated/batch_events.json`、`phase_events.json`、`future_batches.json`、`config.json`：拆分后的输入。
- `reports/pipeline_report.txt`：ASCII 表格形式的完整决策报告（中文业务内容）。
- `reports/run_console.log`：完整入口控制台输出留档。
- `reports/acceptance_report.json`：边界样本、生成器真值和对账结果。
- `reports/audit_records.ascii.jsonl`：`ensure_ascii=True` 的 ASCII 审计记录。
- `audit/film_sli_audit.sqlite3`：SQLite 审计数据库，包含批次版本、窗口、批次窗口折算、预算账、阶段裁决、分配、对账、边界检查和审计日志。

## 输入约定

每个批次事件至少包含：

```json
{
  "batch_id": "B-FLICKER-009",
  "asset_id": "ASSET-009",
  "frame_type": "flicker_severe",
  "phase_id": "P2_GRAY",
  "logical_start": 520,
  "logical_end": 640,
  "total_frames": 120,
  "success_frames": 72,
  "failed_frames": 48
}
```

校验规则：

- `total_frames`、`success_frames`、`failed_frames` 必须是非负整数，布尔值不计为整数。
- `success_frames + failed_frames == total_frames`。
- 若提供 `logical_end`，要求 `logical_end - logical_start == total_frames`。
- 校验失败时输出业务码和批次号，例如 `BATCH_FRAME_SUM_MISMATCH`，并跳过该批次。
- 阶段事件的 `action` 只接受 `advance`/`推进` 或 `rollback`/`回滚`；非法动作输出 `PHASE_ACTION_INVALID` 并跳过。

主数据刻意包含 4 个非法批次事件、1 个非法阶段事件，以及同一 `B-DUP-018` 在同一逻辑时刻的 v1/v2 重复装载。

## 计算规则

- 一个逻辑时刻单位对应一帧；批次帧区间按半开区间 `[start, end)` 处理。
- SLI 窗口默认 `window_size_frames=96`、`slide_frames=96`，即按逻辑时刻滑移且相邻窗口不重叠，保证相邻窗口覆盖帧数之和等于其并集区间内的批次观测帧数。
- 跨窗口批次先按帧时间计算各窗口覆盖帧数，再用最大余数法把失败帧整数分配到各窗口；分配后失败帧总数保持不变。
- 窗口 SLI 等于成功覆盖帧除以采样覆盖帧；无观测帧窗口标记 `EMPTY_WINDOW`，SLI 为 `N/A`。
- 错误预算额度以“允许失败帧数”为单位。每窗口扣减量等于该窗口归属失败帧；累计消耗严格不超过额度。
- 耗尽时刻用最近有观测窗口的失败帧比外推：当前窗口边界加剩余预算除以最近失败帧比。最近失败帧比为零时不给出耗尽时刻，状态为 `ZERO_FAILURE_RATE_NO_EXHAUSTION`；剩余为零且比率为正时落在当前边界。
- 阶段裁决顺序：显式回滚事件优先；否则峰值失败率达到回滚阈值判 `ROLLBACK`；预算恰好耗尽判 `PAUSE_OBSERVE`；最近失败率达到暂停阈值或剩余预算比例过低判 `PAUSE_OBSERVE`；其余判 `ADVANCE`。
- 再分配权重为“未来批次剩余未投放帧数 × 该帧型历史失败帧比”，用最大余数法分配整数预算。账目恒满足：已消耗加各批次分配量之和等于预算额度；主场景帧型分配总额随历史失败率单调增加：干净拷贝 3、老化 6、重颗粒 10、强闪烁 18。
- 重复装载按 `batch_id` 幂等替换当前记录，`record_version` 递增，并在 `batch_versions` 保留每次装载和 `REPLACE_CHANGED`/`RELOAD_IDENTICAL` 标记。
- 全量路径从去重后的当前批次重新切分；增量路径逐条事件累加，并在同批次重复装载时先扣减旧贡献再加入新贡献。两者逐 `(窗口, 批次)`、逐窗口比较 SLI、失败帧、累计消耗和剩余预算；超过一个失败帧的差异进入差异清单并归因。

## 主场景当前结果

固定种子运行的关键结果：

- 原始批次事件 23 条；当前有效批次 18 个；拒绝 5 条；有效阶段事件 6 条。
- 12 个窗口中 `W11` 为空窗口；总覆盖帧 1660，与批次总帧数一致。
- 预算额度 220，累计消耗 183，剩余 37，全台账未超过额度。
- `P2_GRAY` 在 `PH-004` 回滚，触发窗口 `W06`，失败率 `31.25%`，当时剩余预算 76。
- 回滚阶段消耗最多批次为 `B-FLICKER-009` / `flicker_severe`，共 48 个失败帧。
- 最终 `P3_FULL` 因剩余预算占比 `16.82% <= 20%` 判为暂停观察。
- 三类边界样本、零失败率外推、生成器真值复算和增量/全量对账均通过。

## SQLite 回看示例

```python
import sqlite3

conn = sqlite3.connect("film_sli_budget/audit/film_sli_audit.sqlite3")
conn.row_factory = sqlite3.Row
for row in conn.execute(
    """
    SELECT phase_id, rollback_event_id, batch_id, frame_type_label,
           consumed_failure_frames
    FROM v_rollback_phase_batch_consumption
    WHERE run_id = 'MAIN-FIXED-SEED-20261206'
    ORDER BY consumed_failure_frames DESC
    """
):
    print(dict(row))
```

也可以查看 `phase_decisions.basis_json`、`batch_window_allocations`、`budget_ledger`、`allocation_plans` 和 `audit_log.ascii_payload`。
