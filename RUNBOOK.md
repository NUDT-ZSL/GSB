# 蜂箱夜间巡检 · 离线回声分析工作台（RUNBOOK）

面向“蜂箱麦克风（近端）+ 放音设备（远端）同步单声道录音 + 巢口影像巡检时刻表”的
本机离线分析：逐帧收发判决、回声延迟/耦合估计、双讲区间、系数冻结保持、
三类片段归属与人工复核清单，并以内嵌真值完成逐帧验收和误判归因。

全程只使用 Python 标准库 + NumPy，不访问网络、不读取真实录音。

## 1. 环境准备（WSL Ubuntu）

- 环境：Linux (WSL2) Ubuntu，`python3` 为 3.14，NumPy 2.5.5（已安装于
  `/home/liang/.feedback/python-base`，`which python3` 可见）。
- 依赖见 `requirements.txt`（仅 `numpy>=1.24`）。
- 校验/安装：

```bash
bash setup_env.sh          # 校验 Python 与 NumPy；仅在缺失时 pip 安装
```

若使用自己的虚拟环境，确保 `python` 能 `import numpy` 即可；`run_all.sh`
会在缺少 NumPy 时自动调用 `setup_env.sh`。

## 2. 一键复现（推荐）

```bash
bash run_all.sh
```

该脚本按顺序执行：

1. `scripts/01_generate_inputs.py`：固定种子 `20261208` 生成
   `input/`（4 个样本的 `near.wav`/`far.wav`/`truth.json` 与
   `input/schedule/inspection_schedule.{csv,json}` 巡检时刻表）；
   生成前重建 `input/samples`。
2. `scripts/02_run_pipeline.py`：**先清空 `output/`**，再运行全部分析并写结果与清单。
3. `scripts/03_verify.py`：内嵌真值核对、误判归因、逻辑自检，以及两次完整重跑的
   字节级确定性校验，产出 `output/evaluation/acceptance_report.json` 与
   `output/verification_report.md`；关键验收失败时退出码非 0。

也可分步运行（需 `PYTHONPATH=src`，`run_all.sh` 已设置）：

```bash
PYTHONPATH=src python3 scripts/01_generate_inputs.py
PYTHONPATH=src python3 scripts/02_run_pipeline.py
PYTHONPATH=src python3 scripts/03_verify.py            # 加 --no-determinism 可跳过重跑校验
```

## 3. 输入目录 `input/`

| 路径 | 内容 |
| --- | --- |
| `schedule/inspection_schedule.csv/.json` | 9 条巢口影像巡检条目 `INS-01..INS-09`，时间基为录音起点 T+0（秒） |
| `samples/s1_standard/` | 综合标准样本：恒定延迟 96 采样(12 ms)、耦合 0.42，2 段双讲 + 6 个归属真值片段 |
| `samples/s2_delay_jump/` | 边界样本：延迟 96→176（9.0s，搜索范围内）→224（12.0–14.6s，越出上限 192）；双讲跨越突变 |
| `samples/s3_far_strong_near_weak/` | 边界样本：远端 RMS 0.55、耦合 0.50，蜂声 RMS 仅 0.042–0.06 |
| `samples/s4_both_active/` | 边界样本：两端强活动；双讲 #1 内含 80 ms 蜂声跌落（抖动合并）、1.8 s 长冻结 |
| `samples/<id>/truth.json` | 内嵌真值：回声分段延迟/耦合、远/近事件、双讲区间、归属片段、**逐帧状态与逐帧真值延迟** |

波形统一 8000 Hz、16-bit PCM 单声道、20 s、160000 采样；帧长 256（32 ms）、
帧移 64（8 ms）、Hann 窗，共 2497 帧。

## 4. 处理管线与业务要求对应

1. **分帧/能量/延迟**（`framing.py`、`delay.py`）：固定帧长帧移加 Hann 窗；
   逐帧短时能量与归一化（余弦）互相关；在允许延迟区间 `[12,192]` 采样内定位峰，
   同时用 `[0,320]` 宽扫描做越界诊断。输出 `output/frames/<sid>_frames.csv`：
   `delay_est_samples`（无效为空，绝不填默认值）、`delay_status`
   （`ok/no_far_energy/low_confidence/outside_search_range`）、
   `delay_confidence`、`delay_prominence`、宽扫描峰、近/远/残差能量与 RMS 摘要。
2. **自适应残差与三态判决**（`adaptive.py`、`classify.py`）：按估计延迟对齐远端
   参考，单抽头 NLMS（配置可加大抽头数）计算残差；融合近/远能量比
   `nf_ratio_db`、残差衰减 `res_atten_db`（ERLE 式）、残差-远端相关（取绝对值）
   与延迟状态，输出 `raw_state`（`near_only/far_only/double/quiet`）及每条线索；
   状态转移证据见 `output/transitions/<sid>_state_transitions.csv`
   （转移帧的能量比、衰减量、相关度、延迟与触发规则）。
3. **双向滞后与区间聚合**（`classify.py`、`intervals.py`）：进入需连续 2 帧原始
   双讲、退出保持 4 帧；按最短双讲 20 帧(160 ms) 与最大间断 16 帧(128 ms) 合并
   游程。`output/intervals/<sid>_double_intervals.csv/.json` 给出区间起止帧/采样点、
   时长、构成游程、合并间断帧数、聚合依据，以及覆盖的巡检条目 `inspection_ids`；
   过短候选以 `status=dropped_short` 保留并说明。
4. **冻结与受控恢复**（`pipeline.py::freeze_replay`）：按正式双讲区间回放 NLMS，
   区间内冻结系数；记录 `output/freeze/<sid>_freeze_records.csv/.json`：冻结起止
   采样/帧、冻结前延迟与耦合、系数范数与完整系数快照、冻结期延迟四分位中位数与
   跳变标志、解除后 12 帧以 `mu×0.25` 受控恢复及恢复区间。
5. **三类归属**（`attribution.py`）：片段级聚合能量比、残差/近端与远端的段级
   Pearson 相关、共识延迟一致性；规则 R1 近单讲且近端 RMS 超门限→
   `hive_activity`；R2a 弱本地+残差强相关、R2b 远单讲主导+近端-远端高相关+
   延迟一致、R2c 残差强追远端（失配泄漏）→`external_echo_leak`；其余→
   `uncertain`。输出 `output/attribution/<sid>_attribution_segments.csv` 及
   `*_box_activity.csv / *_echo_leak.csv / *_uncertain.csv`，每行含全部证据字段。
6. **固定种子样本与边界样本**：见第 3 节；真值与分析共用同一帧网格。
7. **误判归因**（`evaluate.py`）：`output/evaluation/misjudgments_<sid>.csv`
   逐帧/逐片段记录不一致及主因
   `delay_estimation_deviation / energy_ratio_fuzzy_band /
   hysteresis_truncation / attribution_rule_conflict`，
   `misjudgment_summary.csv` 汇总每类帧数与受影响区间。
8. **复核清单与对齐**（`review.py`）：`output/review/review_checklist.csv/.json/.md`
   共 25 条（4 样本全部归属片段），含区间采样点、类别、置信度、优先级、建议动作、
   证据依据、对齐巡检条目与关联双讲区间，并留 `reviewer_decision/reviewer_note`
   人工填写列；Markdown 版逐条列出证据与签字行。

## 5. 验收结果（本次固定种子/配置）

`python3 scripts/03_verify.py` 输出：**70 项关键检查全部通过，退出码 0**；
另有 3 项软诊断（全有效帧延迟 MAE，包含双讲蜂声干扰帧，偏差已逐条进入误判归因，
不影响验收结论）。

- 逐帧滞后判决准确率：s1 0.9876、s2 0.9896、s3 0.9892、s4 0.9732
  （区间投影后最高 0.9912/0.9896/0.9892/0.9864）。
- 远单讲稳定帧延迟 MAE：s1/s3/s4 = 0 采样（精确率 1.0），s2 = 0.22 采样
  （精确率 0.996）；耦合强度中位估计相对真值误差 ≤ 0.25%（如 s1 g=0.42→0.4198，
  s3 g=0.50→0.4998）。
- 双讲区间边界与真值偏差均在 ±4 帧(±256 采样)容差内；s4 内 80 ms 抖动未拆段；
  s2 越界段 322/325 帧显式标记 `outside_search_range`（率 0.991）。
- 25/25 个内嵌归属片段类别与规则输出一致；s2 延迟突变样本的冻结记录正确显示
  冻结前延迟 96、耦合 0.395，冻结期延迟四分位 `Q1=96→Q4=176` 跳变，
  并记录 12 帧受控恢复。
- 逻辑自检 6 项（滞后进入/退出保持、区间合并、最短时长丢弃、d=96 可估、
  d=224 越界标记）全部通过。
- 确定性：同一配置下两次完整管线运行的 44 个产物文件 SHA256 全部一致；
  结果文件不含时间戳，JSON 固定键序、CSV 固定列序与确定性浮点格式。

业务解读：`hive_activity`（P1，建议开箱核对巢口影像）与 `uncertain`（P2，
双讲混合/弱证据，人工复核）构成必须关注的范围；`external_echo_leak`（P3）
可按巡检时刻表与放音时段排除。所有结论均可在清单 `evidence_basis` 与
`output/evaluation/misjudgments_*.csv` 中回溯到逐帧数值。

## 6. 目录与复现性说明

- 所有可调参数集中在 `src/beehive_audit/config.py::AuditConfig`，
  并随 `output/run_manifest.json` 落盘（含种子、配置、Python/NumPy 版本、
  输入文件 SHA256 与全部输出指纹）。
- 重复运行 `bash run_all.sh` 会先清空 `output/` 与重建 `input/samples`，
  不会混入上一轮清单；同种子同配置下判决、区间、清单逐字段一致。
- 合成数据为离线构造的验证样本（提示音为多音级/宽带噪声嗡鸣，蜂声为
  谐波栈+起伏包络），用于核对算法正确性；接入真实录音时只需替换
  `input/samples/<id>/{near,far}.wav` 并提供对应时刻表，分析管线无需改动，
  但应按真实声学调 `config.py` 的门限与搜索范围。
