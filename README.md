# BrushDepth · 字帖切片笔画深度场修复与覆压次序内核

面向书法字帖扫描切片的本地可复现内核：从笔画位图、骨架折线、模拟扫描空洞掩码与内嵌真值深度出发，
完成 **空洞分类 → 骨架各向异性扩散修复 → 独立参考核算 → 覆压次序判定 → 逐孔快照审计** 全流程，
并由固定种子生成器产出覆盖关键难点的字形样本。仅依赖 **NumPy + Python 标准库**（可选 `pip install -e .`
获得 `brushdepth` 命令），不访问网络、不依赖数据集或特定硬件。

题目原文见 [`TASK_PROMPT.md`](TASK_PROMPT.md)。

## 一键运行（WSL Ubuntu / Linux，Python 3.10+）

```bash
# 1) 安装 NumPy（环境已自带时可跳过）
bash scripts/setup_env.sh            # 或 python3 -m pip install -r requirements.txt

# 2) 生成固定种子样本 + 运行内核 + 验收（约 5 秒，含快照重跑）
./run.sh all

# 或分步执行
python3 -m brushdepth.cli generate --samples-dir samples
python3 -m brushdepth.cli validate  --samples-dir samples
python3 -m brushdepth.cli run      --samples-dir samples --out outputs/run1
python3 -m brushdepth.cli verify   --samples-dir samples --run-dir outputs/run1

# 测试
bash scripts/run_tests.sh           # 或 python3 -m unittest discover -s tests -v
```

也可 `pip install -e . --no-deps` 后直接使用 `brushdepth all ...`。

退出码约定：`0` 成功；`2` `E_SCHEMA`；`3` `E_IO`；`4` `E_SNAP`；`5` `E_ACCEPT`；`1` 其它错误。

## 实测验收结果（种子 20261202，`outputs/run1/acceptance.json`）

| 样本 | 场景 | 修复最大逐像素误差（空洞） | 容限 | 空洞分类 | 覆压比对 | 交界梯度保持 | 主/参考最大差 |
|---|---|---:|---:|---:|---:|---:|---:|
| `s01_cross_close` | 交界两侧深度接近 + 贴边背景洞 + 截断带 + 交界核心洞 | `3.0e-8` | 0.02 | 5/5（归属 3/3） | 1/1 | 1.000 | `1.1e-9` |
| `s02_touch_edge_bg` | T 字交界 + 紧贴笔画的背景洞 + 截断 | `6.0e-8` | 0.02 | 4/4（2/2） | 1/1 | 1.000 | `1.5e-9` |
| `s03_truncated_long` | 长笔画被两个空洞截断成三段 + 斜贴边洞 | `4.5e-4` | 0.02 | 5/5（3/3） | 1/1 | 1.000 | `4.5e-4` |
| `s04_multi_pairs` | 四笔画 2×2 网格、4 对孤立覆压（含两对接近层级） | `3.0e-8` | 0.02 | 6/6（3/3） | 4/4 | 1.000 | `1.4e-9` |
| `s05_noisy_scan` | 低噪声扫描（σ=0.004）鲁棒性 | `4.0e-3`（全场最大 `1.6e-2`） | 0.03 | 3/3（2/2） | 1/1 | 0.997 | `3.0e-3` |

合计：**覆压对 8/8 与人工标注一致（判反 0）；空洞类别 23/23；笔画归属 13/13；23 份快照重跑哈希完全一致（无 `E_SNAP`）**；
独立参考核算与主流程差异均低于 `reference_max_diff=0.01`，顶部差异位置全部归因到**扩散实现（模板/求解器离散化）**，
主/参考来源归属 13/13 一致，未发现约束设定偏差。14 个单元/端到端测试全部通过。

## 样本目录契约

每个样本一个目录（如 `samples/s01_cross_close/`），包含：

| 文件 | 格式 | 说明 |
|---|---|---|
| `sample.json` | UTF-8 JSON | `sample_id`、`height/width`、`seed`、`depth_tol`、`strokes[]`（`stroke_id`、`polyline=[[x,y],...]` 像素坐标、`half_width`、生成参数）、`overlap_pairs[]`（`pair_id`,`stroke_a`,`stroke_b`,`human_order`）、`holes[]`（生成真值，仅核验用，修复路径不读取类别/深度参数） |
| `stroke_masks.npy` | `uint8 (K,H,W)`，取值 {0,1} | 逐笔画位图，通道顺序与 `strokes` 一致 |
| `hole_mask.npy` | `uint8 (H,W)` 单通道二值 | 模拟扫描空洞（1=缺失） |
| `depth_truth.npy` | `float32 (H,W)` | 内嵌真值深度，仅用于验收比对 |
| `scan_depth.npy` | `float64 (H,W)` | 模拟扫描；空洞位置为 `NaN`，非空洞等于观测深度（可含固定种子噪声）。缺失时用真值在非空洞处兜底 |

坐标约定：折线点为像素 `[x=列, y=行]`，原点左上。`validate` 校验：必填字段与文件、数组维度/尺寸冲突（报
`E_SCHEMA` 并给出 `sample_id` 与冲突字段）、掩码单通道二值、折线点列严格有序（相邻点不重合、弧长严格递增）、
首末点四舍五入后落在对应笔画位图内、栅格化骨架 ≥99% 落于位图、位图像素到折线距离不超过 `half_width+1.5`。

## 输出产物（`outputs/run1/<sample_id>/` 与 `outputs/run1/`）

- `repaired_depth.npy`：逐像素修复深度（非空洞保持观测，空洞由内核填充）。
- `hole_labels.npy`：`int8 (H,W)` 带类别空洞掩码（`0`=非空洞，`1`=背景侧，`2`=笔画内）；`hole_components.npy` 为连通域编号。
- `hole_labels.png` / `depth_repaired.png` / `depth_truth.png`：零依赖 PNG 预览（蓝=背景侧空洞，红=笔画内空洞，灰=笔画）。
- `hole_report.json`：每个空洞的面积/bbox/质心、到各骨架的中位/最小距离与半宽比、组件内覆盖率、
  环状周边笔画覆盖率、邻域深度中位、边缘方向估计、**逐条判定规则与布尔证据**、中文判定依据与候选打分。
- `overlap_judgments.json`：每对覆压的两侧深度均值与像素数、交界法向梯度（深度/像素）、交界对比度、
  边缘采样数、两信号投票、综合评分、与人工标注比对、`reversed_pairs` 证据包（均值/梯度/像素数齐全）。
- `reference_check.json`：主流程 vs 独立参考逐像素统计、差异最大的 12 个位置（坐标、主值、参考值、闭式模型值、
  归属、归因理由）与归因汇总。
- `diagnostics_naive_baseline.json`：对照实验——无来源约束、各向同性、无骨架锚源的朴素扩散及其覆压判定。
- `snapshots/<sample_id>/H<nn>.json`：逐孔快照（类别、归属、核方向、迭代数/残差、骨架锚点像素、
  **扩散来源像素集合（含角色 observed/skeleton_anchor 与深度）**、孔内修复深度）。
- `snapshot_manifest.json`：全部快照的文件 SHA-256 与规范化内容 SHA-256、配置哈希；`run_manifest.json` 记录
  版本/配置/各样本汇总；`acceptance.json` 为总验收报告。

快照检索：
```bash
python3 -m brushdepth.cli snapshot --run-dir outputs/run1 \
  --sample s01_cross_close --hole H02
python3 -m brushdepth.cli snapshot --run-dir outputs/run1 --sample s01_cross_close --list
```

## 算法要点

**前向模型（生成器与修复模型同构）。** 每条笔画的真值深度为线性屋脊场
`u_k(p)=C_k-G_k·dist(p, P_k)`（骨架处最高、向边缘线性降低），交叉处按 `write_order`
（后写=覆压=深度更大）逐笔画合成，背景深度为 0。样本用固定主种子 `20261202` 派生每样本种子，
几何为手工设计的确定性布局，随机量（仅 s05 扫描噪声）来自 `np.random.default_rng(seed)`。

**空洞分类（`classify.py`）。** 4-连通域逐个提取证据：组件像素到各骨架的中位距离/半宽比、
组件落入笔画位图比例、`r=3` 环带的笔画覆盖率、环带观测深度中位（区分背景级/笔画级深度）、
Sobel 边缘方向投票与骨架切向一致性。判为笔画内需同时满足 `inside_fraction≥0.5`、
`median_dist/half_width≤0.85`、`ring_coverage≥0.35`；若“贴边（距离比>0.9 或在图外）且邻域深度
接近背景（≤0.08）”则强制归背景侧（贴边背景洞保护规则）。背景洞扩散只允许背景观测像素作为源；
笔画洞只允许归属笔画位图域 + 骨架锚点，**背景像素在任何情况下都不作为笔画洞的扩散源**。

**各向异性扩散修复（`diffusion.py`）。** 先用仅含独占覆盖像素（排除交界膨胀区）最小二乘拟合
每笔画 `(C,G)`；对每个空洞按环带残差做来源归属（交界核心洞据此识别真正的顶层笔画，如 s01 的 H03 归 B）。
以空洞周边局部边缘方向（Sobel 结构投票，不足时回退骨架切向）确定核主轴 θ，构造 8 邻域中心对称权重
`w∝(λ·平行分量²+垂直分量²)/L²`，`λ=6` 表示沿笔画走向传导强、跨交界法向受抑；骨架 1.5px 带内像素按
拟合剖面值钉为源锚点（覆盖亚像素脊线），红-黑 Gauss-Seidel 向量化迭代至最大更新 `<1e-10`。
关键性质：权重中心对称且真值在脊线单侧为线性场，因此真值是离散更新的精确不动点——干净样本修复误差
达到 float32 真值极限（~1e-8），这保证了“逐像素绝对误差容限”不是靠调参碰巧通过。

**交界梯度与次序判定（`judge.py`）。** 对每对相邻覆压笔画，取重叠区膨胀带内、排除对方位图后的
两侧裸露臂像素计算逐笔画深度均值与像素数；在“某笔画边界且位于对方位图内”的边缘像素上用 Sobel
外法线、δ=2 双线性采样计算跨界面法向梯度（约定正号=B 侧更高=B 后写）。综合评分
`score=(mean_B-mean_A)/0.05 + (contrast_B-contrast_A)/0.05`，并记录均值投票、梯度投票、
梯度是否高于 `0.008 depth/px` 阈值与全部计数。验收层另在真值场上复算同一判定，核对梯度符号与保持率
（实测 ≥0.997），确认扩散未把交界梯度平滑到阈值以下。

**独立参考核算（`reference.py`）。** 用独立代码路径重算：自算折线距离场、自拟合剖面、独立环带归属、
Sobel+盒模糊结构张量稠密方向场、4 邻域 Jacobi 扩散（不同模板与迭代格式），并给出闭式骨架距离剖面
`C-G·d` 作为模型基线。逐像素比对主流程，输出差异最大位置；归因规则区分
`implementation:stencil_or_solver / main_kernel_discretization / reference_solver_discretization`
与 `constraint:orientation_or_source_setting / source_attribution`。本批样本顶部差异全部为实现层离散化。

**快照确定性与 `E_SNAP`（`snapshot.py`/`verify.py`）。** 快照记录不含时间戳/路径等易变量；
`verify` 用同一配置在临时目录完整重跑一次，比较 `snapshot_manifest.json` 中每个快照的规范化 SHA-256
（与文件 SHA-256、配置哈希），任一不一致即输出 `E_SNAP` 并以退出码 4 失败。测试中还包含篡改清单后
`assert_snapshots_consistent` 抛 `SnapshotError(code="E_SNAP")` 的用例。

## 目录结构

```
brushdepth/
  cli.py          # argparse 入口：generate/validate/run/snapshot/verify/all
  config.py       # PipelineConfig 全部阈值与配置哈希
  errors.py       # E_SCHEMA / E_SNAP 等错误类型与退出码
  schema.py       # 样本发现、加载、契约校验
  generator.py    # 固定种子样本生成器（5 个场景样本 + 几何图元）
  geometry.py     # NumPy 距离场/折线栅格化/连通域/形态学/Sobel
  classify.py     # 空洞连通域分类与边缘方向估计
  diffusion.py    # 剖面拟合、来源归属、各向异性 RB-GS 扩散、朴素基线
  reference.py     # 独立参考核算与差异归因
  judge.py        # 覆压次序判定与证据包
  snapshot.py     # 快照写入/检索/哈希一致性
  verify.py       # 验收编排（真值/分类/次序/梯度/参考/快照重跑）
  png.py          # 零依赖 PNG 预览
tests/test_pipeline.py   # 14 个测试（含 E_SCHEMA、E_SNAP、泄漏对抗、端到端验收）
scripts/          # setup_env.sh / acceptance.sh / run_tests.sh
samples/          # 已生成的固定种子样本（可随时用 generate 重建）
outputs/run1/     # 已跑好的全套产物与 acceptance.json
```

## 复现说明

- 所有随机性来自 `MASTER_SEED=20261202` 与每样本 `seed=MASTER_SEED+101/202/...`；修复/核算/判定无随机数。
- 重跑 `./run.sh all` 会重建 `samples/` 与 `outputs/run1/`；`verify` 内部还会在临时目录重跑一次以校验快照。
- 调整阈值可写一个 JSON 配置传给 `run --config cfg.json`（字段见 `brushdepth/config.py` 的 `PipelineConfig`），
  配置哈希会写入 `run_manifest.json` 与快照清单；不同配置的快照哈希自然不同。
- 只依赖 NumPy；在无 NumPy 的环境中 `run.sh` 会提示安装 `requirements.txt`。
