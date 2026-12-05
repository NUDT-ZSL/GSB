灯光设计师在联排前审阅一批舞台灯光节目单时发现，若干 cue 引用的图案片已在素材库中被替换，另有两台灯具在同一时刻被来自不同 cue 的指令争用。节目单以拍号与绝对时刻两种来源混排，灯位坐标与素材索引分散在多个台账文件里，设计师既无法确认哪些 cue 仍可按原样执行，也说不清某条 cue 究竟引用了哪一版图案片。设计师需要一套本机可反复执行的解析程序，把 cue 链映射到统一整数时间基，按索引解析灯具与素材引用，逐时刻算出灯位姿态，并把冲突与断链整理成可逐条复核的记录。

任务环境与准备：
准备 Python 3.10 运行环境，并安装 NumPy 用于姿态与光束方向的向量计算。
在 Linux（WSL Ubuntu）本机创建工作目录，样本文件与真值清单由程序按固定种子在本目录生成，不依赖线上资源或真实演出素材。
运行入口为仓库内 Python 程序，可在无图形界面的终端环境中执行解析、比对与诊断视图输出。

业务要求：
1. 读取节目单、灯具台账与素材索引三份文件，按声明时码基准把所有 cue 时刻换算为统一整数时间基（单位 1/100 秒），输出逐 cue 时刻表；拍号来源的 cue 按每拍毫秒数与拍内偏移折算，绝对时刻来源直接取整，结果与手算换算逐一比对。
2. 沿每条 cue 的灯位—图案片—材质引用链逐级解析，命中索引的给出解析版本号，未命中的记为缺失引用、多候选命中的记为歧义引用，并输出缺失引用与歧义引用清单，清单条目指明 cue 名、引用层级与命中候选。
3. 对断链引用与歧义引用不得中断整体解析，应保留该 cue 的未解析状态继续处理后续 cue，并在最终时刻表中以明确标记区分可执行 cue、断链 cue 与歧义 cue；同一灯具被多条 cue 同时占用的情形单独记录争用对而不覆盖。
4. 依据灯位坐标与光束参数，逐采样时刻计算每盏被占用灯具的灯位姿态（方位角、俯仰角）与光束方向单位向量；计算采用与灯位台账一致的坐标轴约定，结果与按同一坐标独立计算的对照值一致，缺坐标的灯具输出可定位的缺参记录而非空值。
5. 检测 cue 的时序冲突：相邻 cue 间隔小于该灯具最小间隔、两 cue 在同一时刻占用同一灯具、以及淡入淡出区间相互重叠三类情形分别判定，输出冲突列表，每条冲突标注冲突类型、涉及 cue 与灯具以及判定所依据的间隔或重叠值。
6. 当某条 cue 或某份索引条目被修订后，按引用依赖闭包筛出受影响的 cue 与灯具，仅重解析该闭包并更新时刻表与冲突列表；与全量重新解析的结果逐 cue 对照，输出局部与全量一致性结论并定位首个出现差异的 cue。
7. 提供固定种子样本生成器，按种子产生覆盖断链引用、歧义引用、同刻争用与淡入淡出重叠的节目单与台账，并同时产出真值清单，供反复运行比对；种子与派生参数写入运行摘要，使同一输入可重复得到相同时刻表。
8. 提供按 cue 展开的诊断视图与解析结果的持久化快照：视图沿任一 cue 显示引用链各层的命中状态、灯位姿态与冲突来源，使设计师能定位断链层级与争用对象；快照在修订前保存、修订后比对，用于支撑局部重解析的覆盖确认。

验收：
以手算时间基与真值清单核对逐 cue 时刻表、断链与冲突清单；核对灯位姿态独立计算一致及局部重解析与全量逐 cue 一致。

---

# 实现说明（GSB 灯光 cue 解析程序）

本仓库在上述任务基础上提供了一套可在无图形界面终端反复执行的本机解析程序：
固定种子生成样本与真值、统一整数时间基换算、引用链逐级解析、NumPy 姿态/光束向量计算、
三类时序冲突检测、依赖闭包局部重解析与全量对照、按 cue 诊断视图与快照持久化。

## 环境准备（Python 3.10 + NumPy）

```bash
bash setup_env.sh            # 优先用 uv 安装 CPython 3.10 到 .venv 并安装 numpy
# 或手动：uv venv --python 3.10 .venv && uv pip install --python .venv/bin/python -r requirements.txt
```

当前环境已验证：Python 3.10.22 + NumPy 2.2.6（`.venv/`）。

## 一键验收

```bash
.venv/bin/python run.py demo
```

该命令按固定种子 `20261206` 依次完成：生成 `data/` 三份台账 + `truth.json` 真值 +
`revision.json` 修订计划 + `run_summary.json`（种子、派生参数、文件 SHA256）；
全量解析并写出 `out/` 报告；与真值/独立 math 姿态复算核对；保存修订前快照；
应用确定性修订（补登 `G-502`、推迟 `C09`）；按依赖闭包只重解析 5 条 cue；
与全量重解析逐 cue 对照；产出 `out/demo_report.md`。退出码 0 表示全部验收通过。

单元/验收测试（18 项，含手算锚点与闭包断言）：

```bash
.venv/bin/python -m unittest discover -s tests -v
```

## 常用命令

```bash
.venv/bin/python run.py generate --seed 20261206 --data data   # 仅生成样本与真值
.venv/bin/python run.py parse                                  # 全量解析 -> out/*.csv, parse_result.json
.venv/bin/python run.py verify                                # 解析 vs data/truth.json 独立核对
.venv/bin/python run.py diagnose C12                           # 单 cue 诊断视图（链/姿态/冲突）
.venv/bin/python run.py diagnose --all                        # out/diagnostic.txt + out/diagnostic/<cue>.txt
.venv/bin/python run.py reparse                               # 应用 data/revision.json 做闭包局部重解析
# 也支持：.venv/bin/python -m lightcue.cli demo
```

## 目录结构

- `run.py`：仓库入口（argparse 子命令）。
- `lightcue/timebase.py`：统一时间基换算（Decimal，ROUND_HALF_UP 到 cs）。
- `lightcue/truth.py`：独立真值 oracle（Fraction 精确时间 + 纯 math 姿态），生成 `truth.json`。
- `lightcue/generator.py`：固定种子样本/真值/修订计划/运行摘要生成器。
- `lightcue/registry.py`：灯具/素材索引与“灯位→图案片→材质”链解析（resolved/missing/ambiguous/blocked）。
- `lightcue/pose.py`：NumPy 方位角/俯仰角/光束单位向量（坐标轴约定与台账一致）。
- `lightcue/conflicts.py`：三类冲突判定（同刻争用、相邻间隔过短、淡窗重叠），逐条记录。
- `lightcue/analyzer.py`：全量解析管线、采样时刻与姿态采样。
- `lightcue/incremental.py`：修订应用、反向依赖+共占闭包、闭包局部合并、局部/全量逐 cue 比对。
- `lightcue/snapshot.py`、`diagnose.py`、`report.py`、`verify.py`、`cli.py`：快照、诊断视图、CSV/JSON 报告、验收核对、命令行。
- `tests/test_lightcue.py`：手算锚点、场景清单、确定性、闭包与差异定位、CLI 冒烟测试。
- `data/`：生成的样本台账与真值；`out/`：解析报告、诊断视图、快照与增量对照；`out/revised/`：修订后结果。

## 关键约定

- 统一时间基：`1 cs = 1/100 秒`，时刻为非负整数。拍号 cue：
  `t_cs = round_half_up((beat * 60000/bpm + beat_offset_ms) / 10)`；
  绝对时刻（秒数值或 `HH:MM:SS[.fff]`）：`t_cs = round_half_up(seconds * 100)`。
  边界锚点：`3×(60000/96)+300 = 2175ms = 217.5cs → 218`；`7.125s → 712.5cs → 713`。
- 坐标轴（右手系，米）：`+X` 舞台右侧、`+Y` 朝向观众、`+Z` 向上；
  `az = atan2(dy,dx) mod 360`（零位 +X，向 +Y 为正），`el = asin(dz/|d|)`。
  手算锚点：`F06 (0,0,8)→(0,0,0)` 得 `az=0, el=-90, u=(0,0,-1)`；
  `F05 (0,-4,6)→(0,2,6)` 得 `az=90, el=0, u=(0,1,0)`。
- cue 标记：`executable`（全链唯一命中）/ `broken`（任一层级零命中）/ `ambiguous`（任一索引多候选）；
  缺坐标灯具另出 `param_issues` 可定位记录，不产生空姿态。
- 冲突三类分别成条、不覆盖：`same_time_occupancy`（同 t_cs 共占，成对记录）、
  `adjacent_too_close`（同灯具相邻 cue 起点间隔 `< min_interval_ms/10` cs）、
  `fade_overlap`（淡入/淡出窗口正长度重叠，记录具体窗口与 overlap_cs）。
- 增量闭包：沿“引用反向依赖”（修订材质→图案片→cue；修订图案片→cue；修订 cue→自身）
  并按同灯具共占扩展；闭包外结果沿用修订前快照，闭包内重解析后与全量结果逐 cue 比对，
  `out/incremental_compare.json` 给出 `consistent` 与 `first_diff_cue_id`。

## 本次固定种子（20261206）样本的预期结果

- 20 条 cue：可执行 15、断链 3（`C13/G-502`、`C14/M-9999`、`C17/F99`）、歧义 2（`C12/G-501` 双版本、`C15/F09` 重复台账）。
- 缺参记录 1 条：`C16/F07 position=null`。
- 冲突 5 条：同刻争用 2（`F01 C04|C05@500cs`、`F02 C06|C07@500cs`）；
  间隔过短 1（`F03 C08@800-C09@860`，间隔 60cs < 200cs）；
  淡窗重叠 2（`F04 C10/C11` 两处各重叠 50cs）。
- 修订后：`C13` 恢复可执行、`C09` 移到 1000cs 后 F03 冲突消除；闭包 `{C08,C09,C12,C13,C14}` / 灯具 `{F03,F05}`，
  局部与全量 20 条 cue 及全部清单/姿态/统计完全一致；18 项测试全部通过；姿态 NumPy 与独立 math 最大偏差为 0。
