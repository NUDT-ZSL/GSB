# 边缘观测网络自适应采样裁决台 — 使用说明

面向“雨季野外边缘观测网络”的离线裁决工具：读取固定种子生成的终端事件流与站点登记表，
按站点 × 事件类型计算分层依据、分配可解释的整数采样率、做链路层级仲裁、折算守恒比对、
回查触发事件并给出诊断，最后以递增快照支持版本比对。**仅使用 Python 3 标准库
（`json`、`random`、`argparse`、`unittest` 等），无需安装任何第三方包。**

运行环境：Linux（WSL Ubuntu）+ Python 3.10+（开发验证环境为 Python 3.14）。

## 一键复现

```bash
bash run_demo.sh
```

该脚本依次完成：固定种子造数 → 默认裁决（快照 v1）→ 紧预算调整场景（快照 v2）→
版本比对 → E_VER 演示 → 验收核对 → 15 项单元/端到端测试。也可分步执行下面的命令。

## 1. 样本构造器（要求 6）

```bash
python3 make_sample.py            # 使用 config/generator_config.json 的默认参数
```

常用可配置项（命令行覆盖配置文件）：

```bash
python3 make_sample.py \
  --seed 20260601 --sites 30 --horizon-sec 3600 --recent-window-sec 600 \
  --baseline-rate 5.0 --hierarchy-depth 4 --budget-cap 64 \
  --burst-site S07 --burst-type FAULT --burst-at 3180 --burst-span 120 \
  --burst-count 16 --error-ratio 0.9 \
  [--inject-registry-conflicts | --no-inject-registry-conflicts] \
  --out-dir data
```

产出（默认写入 `data/`）：

- `edge_events.jsonl`：事件流，每行含 `event_id / site_id / type / ts（到达逻辑时刻，秒）/
  error（错误标记）/ tier（链路层级）`；
- `sites.json`：站点登记表，含 `site_id / name / parent_id / level / baseline_rates_per_min /
  registered_window_rate_per_min / budget / budget_hard`，并按默认场景注入 1 条重复编号
  （S12）、1 条缺失父引用（S27→S99）、1 个层级环（S20↔S21）；
- `edge_stream_manifest.json`：**构造器内嵌真值**——种子、生效配置、逐站点逐类型原始到达
  计数 `counts`、注入突发片段 `burst_episodes`（含 `anchor_event_ids` 触发事件标识）、
  登记表冲突清单；
- `generator_effective_config.json`：本次实际生效配置。

同一种子与配置重复运行，三个核心文件逐字节一致（测试 `test_fixed_seed_byte_reproducible` 锁定）。

默认场景内置 4 个确定性突发片段：`B0` S01/FAULT（根汇聚抬升）、`B1` S07/FAULT（雨季主突发，
16 条、90% 错误，统一 k=10 仅恢复约 1/16，自适应 k=1 全部恢复）、`B2` S22/LINK_STATE
（下游突发而上游 S11 同类型近窗口零样本，仲裁继承 k=32 后不可重建）、`B3` S27/FAULT
（预算硬封顶 4 且父引用缺失，唯一 `E_DIAG` 站点）。

## 2. 采样裁决与守恒比对（要求 1–5、7）

```bash
python3 run_sampling.py run                 # 读 config/sampling_config.json 的默认路径
python3 run_sampling.py verify             # 用构造器真值重新验收并刷新 acceptance_report.json
python3 -m unittest discover -s tests -v    # 单元与端到端测试
```

`run` 的处理链与产物：

1. **分层依据**（`edge_sampler/layering.py`）：按 `[0, H-W)` 基线时段与近窗口 `[H-W, H)`
   分别计算速率（事件/分钟），输出突变幅度 `surge_ratio = window_rate / baseline_rate`
   与错误密度 `error_density`；窗口零到达的单元置 `zero_sample=true`、`surge_ratio=null`，
   **不沿用基线**；登记表重复编号/父引用缺失由 `registry.py` 产出 `E_SITE`。
2. **采样率分配**（`allocation.py`）：整数采样率 k = “每 k 个事件保留一条”，确定性等距
   抽样保留序号 `i % k == 0`。触发规则（阈值在 `config/sampling_config.json`）：
   突变 ≥4/2.5/1.5 → k=1/2/3（`SURGE_CRITICAL/HIGH/MID`，基线零到达但窗口有突发按
   `SURGE_BASELINE_ZERO` 取 k=1）；错误密度 ≥0.20/0.08/0.03 → k=1/2/3
   （`ERROR_DENSITY_*`）；窗口零样本 → k=32（`ZERO_WINDOW_SAMPLE`）；其余 k=8
   （`BASELINE_DEFAULT`）。站点预算以“保留条数总和 ≤ budget×budget_scale”为硬约束，
   超预算时按优先级（错误密度 → 突变幅度 → 事件量）**从最低优先级类型开始逐档降档**，
   高错误密度类型最后被牺牲；被降档单元与物理不可满足的站点分别产出 `E_BUDGET`
   （`TYPE_DOWNGRADED` / `BUDGET_HARD_INSUFFICIENT`）。
3. **层级仲裁**（`hierarchy.py`）：按登记表父引用构建森林并检测环；自上而下对每个
   父子边、每类事件比较下游诉求 k 与上游当前粒度 kp：若下游更细（`k_demand < k_parent`），
   按任务规则 **下游继承上游粒度**（`DOWNSTREAM_INHERITS_UPSTREAM`，记录
   `inherited_from` 与双方诉求），结果写入 `arbitrations` 与逐单元 `arbitration` 字段；
   层级环或上游无对应粒度时产出 `E_ARB`（`HIERARCHY_CYCLE` / `NO_UPSTREAM_GRANULARITY`）
   并附双方诉求。
4. **折算与守恒比对**（`reconcile.py`）：`reconstructed_total = kept_count × k +
   residual_correction`，其中残余修正 `residual_correction = N - kept×k` 纠正最后一个
   不完整步长块的重复权重，应用后严格等于原始计数（`corrected_deviation=0`）。报告同时给出
   保守运维口径的未修正展开偏差 `deviation = kept×k - N` 与 `relative_deviation`，
   配置 `reconcile.relative_tolerance=0.10`、`gate_basis="expansion"`；超差单元进入
   `outputs/unreconstructable.json` 并注明事件类型。`gate_basis` 可改为 `corrected`
   （严格残余闭合口径）。
5. **触发回查与诊断**（`diagnose.py`）：对超差/预算硬不足单元用 120s 滑窗定位最密突发簇
   与锚点事件（时刻、event_id、错误标记、突变幅度、错误密度），并与 manifest 注入片段
   对齐；在站点预算内搜索可行调整（提高该类型采样率 / 解除层级继承 / 细化上游粒度，
   候选步长 `diagnosis.candidate_strides`，且同时校验上下游预算与容差/锚点覆盖）。
   存在可行方案时给出可执行结论；所有受影响单元均无可行调整时站点标注 `E_DIAG`。
6. **诊断视图**（`report.py`）：`outputs/diagnostic_view.json` 与
   `outputs/diagnostic_view.md` 按 `(site_id, type)` 字典序稳定输出，逐行列分层依据、
   期望/分配/最终 k 与触发条件、仲裁方向与继承来源、折算总量与偏差、触发回查与建议。

## 3. 快照版本与比对（要求 8）

每次 `run` 默认在 `outputs/snapshots/` 写入递增版本 `snapshot_vNNN.json`（含生效配置、
逐单元最终 k/偏差/可重建标记、发现计数与内容哈希 `content_hash`）。

```bash
python3 run_sampling.py snapshots
python3 run_sampling.py compare \
  --old outputs/snapshots/snapshot_v001.json \
  --new outputs/snapshots/snapshot_v002.json \
  --out outputs/snapshot_compare_v1_v2.json
python3 run_sampling.py ever-demo     # 生成 version 同为 99、内容不同的快照对并演示 E_VER
python3 run_sampling.py compare-current --old outputs/snapshots/snapshot_v001.json
# 载入旧快照与当前 outputs/sampling_report.json 直接比对（0 差异表示当前结果即该版本）
```

比对输出逐站点逐类型的 k 与相对偏差差异、`RECONSTRUCTABLE_TO_UNRECONSTRUCTABLE`
（及反向）状态翻转清单；两个快照 **版本号相同但 content_hash 不同** 时返回 `E_VER`。

调整场景示例（带宽进一步收紧，预算系数 0.55）：

```bash
python3 run_sampling.py run --config config/sampling_config_stress.json \
  --tag stress-budget-scale-055
```

该场景输出在 `outputs/stress/`，快照仍写入共享 `outputs/snapshots/`（v2）；v1→v2 比对
识别出 45 个由可重建转为不可重建的单元（见 `outputs/snapshot_compare_v1_v2.json`）。

## 4. 验收口径

`python3 run_sampling.py verify`（或流水线内置的 `acceptance_report.json`）以
`edge_stream_manifest.json` 内嵌计数为真值，逐项核对：

- 构造器真值计数 == 事件流逐站点逐类型重数；
- 事件台账守恒：`kept_count + discarded_count == original_count`，且保留文件
  `retained_events.jsonl` 可复算；
- 任务恒等式：`reconstructed_total + discarded_weight == original_count`（残余修正闭合，
  `corrected_deviation == 0`）；
- 不可重建清单每条都能回查到真实触发事件（峰值簇锚点或注入片段 `anchor_event_ids`）；
- 保留事件全部来自原始事件流。

当前固定种子默认运行 5 项检查全部 `PASS`，`python3 -m unittest discover -s tests` 15 项全部通过。

## 5. 目录与关键文件

```
make_sample.py                 样本构造器入口
run_sampling.py                裁决/验收/快照比对入口（run|verify|compare|ever-demo|snapshots）
run_demo.sh                    一键复现脚本
config/generator_config.json   样本构造默认参数（种子/站点数/基线速率/突发/错误比例/层级深度/预算）
config/sampling_config.json   裁决默认配置（阈值/容差/步长阶梯/默认路径/旧统一速率）
config/sampling_config_stress.json  紧预算调整场景
edge_sampler/                  内核包（generator/registry/layering/allocation/hierarchy/
                               sampling/reconcile/diagnose/burst_trace/snapshots/
                               acceptance/report/pipeline/io_utils/constants）
data/                          固定种子样本（事件流、登记表、真值清单、生效配置）
outputs/                       裁决产物与快照（含 stress/ 子场景、ever_demo/ 演示对）
tests/                         unittest 套件（生成器复现、规则、仲裁、守恒、E_VER、端到端）
```

## 6. 设计说明与口径选择

- 采样率 k 严格按题意定义为“每多少个事件保留一条”，抽样为确定性等距网格，不使用随机 thinning，
  因而预算所需保留条数可精确估算、结果可复算。
- 计数守恒在离线全量可见条件下由残余修正严格闭合；报告同时保留未修正展开偏差作为
  “值班台现有低采样折算口径”的保守风险指标，容差门禁默认作用于该口径（可配置切换）。
  突发内容是否真正保住由 `trigger_kept_ratio / anchor_covered` 与 `burst_recovery.json`
  独立度量，避免“计数误差小但突发事件被跳过”的假象（默认场景旧统一 k=10 下 S07 主突发
  16 条仅保留 1 条即为明证）。
- 所有输出 JSON 不写入墙钟时间，保证同配置重跑内容稳定（快照版本号与 `content_hash` 除外）。
