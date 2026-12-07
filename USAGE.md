# 动作轨迹 → 文本条件骨骼动画 · 离线可复现流水线使用说明

面向动作技术员的本地离线流水线：用固定种子生成/读取带遮挡的标记点轨迹与中文动作描述，
解析阶段语义并构建根链/左链/右链条件向量，种子驱动潜变量与关节旋转增量，经骨架 FK
解码逐帧骨骼姿态与根位移；随后核验关节限位、足底接触滑步、生成-标记偏差并给出
互斥归因与交叉引用；全部结果（姿态序列、越限清单、滑步清单、参数快照）写入 SQLite，
支持按快照哈希守卫重跑与按记录号版本化回读。

- 仅依赖 Python 3.10+ 与 NumPy；`sqlite3 / argparse / json / hashlib / csv` 均为标准库。
- 已在 WSL Ubuntu（Python 3.14 + NumPy 2.5）验证；无外部数据集、无网络服务。

## 1. 环境准备

```bash
bash setup_env.sh                 # 检查 python3 / numpy / sqlite3，缺 numpy 时 pip install -r requirements.txt
# 或手动：
python3 -m pip install -r requirements.txt
```

## 2. 一键复现（推荐）

```bash
./run.sh                          # 生成确定性样本 -> 跑完整流水线 -> 写 output/ 与 motion_replay.db
python3 verify_acceptance.py      # 63 项独立验收：真值核对/确定性/快照重跑/错误码/版本回读/对照分支
```

也可以分步执行（等价于 `python3 -m motion_replay ...`，顶层脚本 `generate_samples.py`、
`run_pipeline.py`、`query_db.py` 是薄封装）：

```bash
# 1) 固定种子样本生成器（要求 7）：data/sample_jump/
python3 generate_samples.py --data data/sample_jump --seed 20261208 --frames 120

# 2) 完整流水线（要求 1-6、8）：产物写 output/，记录写 motion_replay.db
python3 run_pipeline.py --data data/sample_jump \
  --record-id JUMP-SAMPLE-001 --db motion_replay.db --out output

# 3) 按快照重跑并逐字段核对（快照 ID 见上一步输出或 output/snapshots/）
python3 -m motion_replay rerun --snapshot SNAP-JUMP-SAMPLE-001-v1-<hash> \
  --db motion_replay.db --out output

# 4) 按记录号/版本回读；不传 --version 命中最新版本并明确提示版本
python3 query_db.py --record-id JUMP-SAMPLE-001 --db motion_replay.db
python3 query_db.py --record-id JUMP-SAMPLE-001 --version 1 --frame 37 --show all
python3 -m motion_replay list --db motion_replay.db

# 5) 只解析动作文本（对照夹具可看到缺失/矛盾告警）
python3 -m motion_replay align --text data/text_fixtures/action_text_missing_stage.txt --frames 120
python3 -m motion_replay align --text data/text_fixtures/action_text_reversed.txt --frames 120
```

## 3. 输入与产物

样本目录 `data/sample_jump/`（由生成器构造，也可替换为真实/外部同构输入）：

| 文件 | 内容 |
| --- | --- |
| `skeleton.json` | 23 节点人形骨架：父子关系、静息偏移、类别/三链归属、每轴 Euler 活动度表、膝/肘屈曲限位 150°、足部标记 |
| `markers.json` | 120 帧 × 23 标记点世界坐标与 `visibility`；遮挡帧坐标为 `null`、`visibility=false` |
| `action_text.txt` | 中文动作描述：预备(1-30)、起跳(31-44)、腾空(45-74)、落地(75-120，1 基帧号)，含朝向/幅度语义 |
| `run_config.json` | 种子、生成步数、阈值与统计窗口等全部参数 |
| `ground_truth.json` | 仅供验收对照：阶段边界、3 段遮挡、4 组注入超限帧、注入右足滑步 78-85、注入噪声帧 |

`output/` 产物：

| 文件 | 对应要求 |
| --- | --- |
| `result.json` | 完整结果束：配置、哈希、对齐、清单、逐帧旋转/增量/根位移/潜变量摘要、FK 关键点、诊断汇总 |
| `pose_sequence.csv` | 逐帧×逐关节 Euler 旋转 + 根位移（可直接回放） |
| `keypoints_normalized.csv` / `.json` | 规范化关键点表：根相对坐标、世界坐标、可见/插值/边缘留空标志 |
| `marker_issues.csv` / `.json` | 遮挡清单（帧号/标记名/缺口长度/补全数）与噪声清单（加速度幅值 + 肢段长度偏差双判据） |
| `stage_alignment.json` | 有序阶段、朝向/幅度、三链门控、18 维条件向量分量名与可定位告警 |
| `violations.json` | 越限清单：帧/关节/指标/角度/限位/超量/姿态路径/归因/遮挡交叉引用 |
| `slips.json` | 滑步片段：侧别/帧区间/峰值速度/窗口位移/净位移/接触最低高度/归因/交叉引用 |
| `deviations.json` | 6 类关节类别逐帧 RMS、超阈区间、三类互斥归因与证据、阈值配置 |
| `snapshots/<snapshot_id>.json` | 参数快照：骨架版本/哈希、文本哈希、种子、步数、阈值、文本条件摘要 |
| `rerun_<snapshot_id>.json` | 重跑核对报告：三章节哈希、`match`、逐字段 diff |
| `diagnosis_report.md` | 人读诊断报告 |
| `motion_replay.db`（工作区根） | SQLite：`records / snapshots / pose_frames / root_frames / violations / slips / marker_issues / stage_alignment / alignment_warnings / reruns` |

## 4. 方法与要求对照

1. **骨架与标记（要求 1）**：`motion_replay/skeleton.py` 按父子拓扑建层级并做 Euler FK；
   `markers.py` 将缺失标记按前后可见帧线性插值（双侧）或边缘留空，输出遮挡段
   （`OCC-<marker>-<start>-<end>`，含缺口长度）；噪声判定**同时**要求二阶差分加速度
   `‖P[f+1]-2P[f]+P[f-1]‖ ≥ noise_accel_thr_m` 与所在肢段长度相对静息长度偏差
   `|L-L0|/L0 ≥ noise_seg_len_dev_thr`，且只在原始可见帧判定。
2. **文本对齐与条件向量（要求 2）**：`textparse.py` 只承认显式阶段声明（`第a-b帧为<阶段>`
   或 `<阶段>阶段`/与帧范围共现），从不在文本中出现的阶段绝不补全；抽取朝向（正前/左前/
   侧/后 → yaw）、幅度关键词（充分/大/高=1.0，适中=0.75，轻微=0.45…）与链门控；
   输出 18 维逐步条件向量（阶段 one-hot、进度、朝向、幅度、根/左/右链与四肢门控等）。
   缺失阶段 `STAGE_MISSING`、覆盖缺口 `STAGE_COVERAGE_GAP`、顺序矛盾
   `STAGE_ORDER_CONTRADICTION`、范围颠倒/越界等告警均带行号与字符偏移。
3. **确定性生成（要求 3）**：`generator.py` 用 `np.random.default_rng(seed)` 一次性抽取
   潜变量投影矩阵，随后每步更新 AR(1) 潜变量并输出 `z_mean/z_std/z_norm/dz_norm`；
   旋转增量 = 条件目标趋近增量（限幅）+ 经条件能量与三链门控调制的潜变量增量；
   积分得逐帧 Euler 旋转，根位移向条件根轨迹趋近并叠加种子漂移；`skeleton.FK` 层级解码。
   同输入同种子逐位一致（验收含新进程 CLI 重跑比对）。
4. **限位与滑步归因（要求 4）**：`constraints.py` 同时核验生成旋转的 Euler 活动度表、
   生成 FK 与标记重建的膝/肘几何折角（限值 150°）；滑步按“最低足部关键点高度 ≤
   `contact_height_m` 且水平（X-Z）速度/5→6 帧窗口位移超阈”切片段。每条记录带
   `attribution`：`generation_direct`（生成增量/生成 FK 直接越界，附增量）、
   `gap_interpolation`（帧落在遮挡区间且定义标记被插值，附 `occlusion_refs`）、
   `marker_measurement / marker_trajectory / marker_noise`（标记侧质量问题，附噪声引用）。
   归因字段与 `marker_issues` 的遮挡/噪声记录通过 issue_id 与帧号交叉对应。
5. **偏差比对（要求 5）**：`deviation.py` 把生成关键点（步数网格确定性重采样到标记帧网格）
   与填充后原始轨迹逐帧比较，按 `root/spine/arm_left/arm_right/leg_left/leg_right`
   统计 RMS/峰值；阈值、平滑窗口、最小区间长度均可配置（CLI 或 `--set`）。每个超阈区间
   按固定优先级只赋一个归因：`gap_interpolation` → `condition_semantic_mismatch`
   （与对齐告警帧范围相交）→ `generation_drift`（残差，附标记故障交叉引用证据），
   `mutual_exclusion` 校验计数分区。
6. **快照与重跑（要求 6）**：快照保存骨架版本/规范化哈希、动作文本 SHA-256、种子、
   生成步数、阈值配置与文本条件摘要；`rerun` 前重算当前骨架/文本哈希，不一致即拒绝并返回
   业务错误码 `E_SNAPSHOT_INPUT_HASH_MISMATCH`（CLI 退出码 3）；重跑后对姿态
   （旋转+根+潜变量摘要）、越限清单、滑步清单做规范化哈希与逐字段 diff。
7. **样本生成器（要求 7）**：`sample_gen.py` 用固定种子与 `SeedSequence.spawn` 派生
    corruption 流，构造与文本边界一致的干净跳跃模板（共享 `motion_lib` 语义先验），
   再注入：左膝 23-24（与遮挡重叠）/40-41、右肘 56-57、右膝 86-87 超限角；
   右足 78-85 水平滑步；肘右/膝右/胸脉冲噪声；三段遮挡；全标记微小底噪。同配置重复生成
   文件逐字节一致。
8. **SQLite 版本化（要求 8）**：同一 `record_id` 再次 `run` 时 `version=MAX+1` 追加，
   旧版本全部保留；`query` 默认命中最新版本并在 `version_indicator` 明确
   “本次查询命中…vN（最新版本/指定版本）”；姿态以长表 `pose_frames/root_frames`
   落库，支持 `--frame` 逐帧回读对照。

## 5. 可调参数（`run_config.json` 或 CLI 覆盖）

常用 CLI 覆盖：`--seed --gen-steps --dev-threshold --dev-window --dev-min-run
--noise-accel-thr --noise-len-dev-thr --contact-height --slip-speed --slip-window-disp
--latent-gain --follow-rate --max-step-deg`；任意字段用 `--set key=value`（可重复），
例如：

```bash
python3 run_pipeline.py --data data/sample_jump --record-id DEMO \
  --db /tmp/demo.db --out /tmp/demo_out \
  --dev-threshold 0.05 --slip-speed 0.03 --set latent_gain=0.8
```

## 6. 业务错误码

| 码 | 退出码 | 含义 |
| --- | --- | --- |
| `E_INPUT_LOAD` | 2 | 骨架/标记/文本输入缺失或格式错误 |
| `E_SNAPSHOT_INPUT_HASH_MISMATCH` | 3 | 快照引用的骨架拓扑或动作文本哈希与当前输入不符，拒绝重跑 |
| `E_SNAPSHOT_NOT_FOUND` | 4 | 快照 ID 在库中不存在 |
| `E_RECORD_NOT_FOUND` | 5 | 记录号/版本不存在 |
| `E_VALIDATION` | 6 | 参数/校验失败 |
| 重跑核对不一致 | 7 | 重跑结果与首次结果逐字段比对存在 diff |

## 7. 验收预期（`python3 verify_acceptance.py`）

- 同种子两次生成样本文件逐字节一致；解析阶段边界与 `ground_truth.stage_boundaries` 全等、主文本零告警。
- 遮挡清单覆盖 3 个内嵌区间；噪声清单命中全部注入噪声帧且双判据成立。
- 越限清单 8 行覆盖 4 组注入超限帧（角度 161.6–171.4° > 150° 限位），其中 23/24 帧
  归因 `gap_interpolation` 并交叉 `OCC-knee_l-20-27`。
- 滑步清单包含右足 81-85 片段，与注入区间 78-85 重叠且位移量级一致。
- 同种子新进程 `rerun` 三章节哈希一致、`diff_count=0`；篡改文本/骨架后重跑返回
  `E_SNAPSHOT_INPUT_HASH_MISMATCH` 与退出码 3。
- 同一记录号两次提交得到 v1/v2；`query` 能指明命中版本并逐帧回读一致。
- 缺失/矛盾文本夹具分别触发 `STAGE_MISSING/STAGE_COVERAGE_GAP` 与
  `STAGE_ORDER_CONTRADICTION`，并产生 `condition_semantic_mismatch` 偏差区间；
  高抖动配置产生 `generation_direct` 越限行。

## 8. 代码结构

```
motion_replay/
  cli.py            argparse 子命令入口
  config.py         配置数据类、阈值、规范化哈希
  errors.py         业务错误码
  skeleton.py       骨架拓扑/ROM/FK/几何角
  motion_lib.py     跳跃阶段模板、语义映射、目标轨道与接地修正
  sample_gen.py     固定种子样本 + 真值生成器
  markers.py        标记加载/规范化/插值/遮挡噪声清单/CSV·JSON 导出
  textparse.py      文本阶段切分/语义/条件向量/对齐告警
  generator.py      种子潜变量/增量生成/FK 解码
  constraints.py     限位核验/滑步检测/归因路由
  deviation.py      偏差统计/超阈区间/互斥归因
  snapshot.py       快照/哈希守卫/逐字段比对
  database.py       SQLite 版本化 schema 与读写
  pipeline.py       端到端编排与快照重跑
  report.py         JSON/CSV/Markdown 产物
verify_acceptance.py  独立验收（63 项检查）
data/text_fixtures/   缺失阶段/矛盾顺序对照文本
```
