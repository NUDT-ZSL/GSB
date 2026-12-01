# 房间声学计算图：图变换与梯度核对离线审计工具

本目录是一个**完全离线**的 NumPy 实现，面向“对数功率谱 + 相邻逐元素算子
融合后低频误差上升”的归因问题：从固定种子生成房间声学计算图，完成校验、
前向记录、反向梯度账本、独立中心差分核对、安全融合与激进合并对比、
三类偏差归因、融合等价判定、参数变化增量重算，并把全部结果持久化为
确定性 JSON/Markdown。

## 1. 环境准备（Linux / WSL Ubuntu）

需要 Python 3.10+（开发验证使用 Python 3.14 + NumPy 2.5.5）。

```bash
# 方式 A：使用 uv（推荐，本机已装 uv）
uv venv --clear .venv --python python3
uv pip install --python .venv/bin/python -r requirements.txt

# 方式 B：标准 venv + pip
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt

# 一键脚本（自动选择上述方式）
bash run_audit.sh
```

`.venv/` 与 `__pycache__/` 已在 `.gitignore` 中。运行不访问网络、不依赖
声学测量设备或任何线上服务。

## 2. 一键运行

```bash
.venv/bin/python run_audit.py                 # 重新生成样例图并跑完整审计
.venv/bin/python run_audit.py generate        # 只（重新）生成 data/graphs 样例
.venv/bin/python run_audit.py --out /tmp/audit
.venv/bin/python tests/acceptance_check.py    # 验收脚本（含两次重复运行一致性）
```

## 3. 目录与产物

```
acoustic_audit/            # 工具包
  config.py                # 固定种子 20261202、容差策略、业务错误码
  generator.py             # 固定种子房间几何/材料吸声/麦克风 + 全部样例图
  validate.py              # 引用闭合、形状为正、对数定义域静态校验
  ops.py                   # 算子注册表：前向 + VJP 局部导数 + 定义域钩子
  forward.py               # 拓扑序前向求值与逐节点值域记录
  autodiff.py              # 反向链式法则梯度账本与求导路径溯源
  fd_reference.py          # 独立中心差分参考梯度（自适应步长/固定步长）
  fusion.py                # 保守融合计划/映射 + 设计师激进合并候选映射
  equivalence.py           # 融合前后输出/梯度一致性与等价判定
  compare.py               # 解析梯度 vs 中心差分（逐节点、逐频段、容差）
  attribution.py           # 三类归因 + h 扫掠证据 + 参数敏感性
  incremental.py           # 参数变化后的受影响闭包增量重算与来源标注
  pipeline.py / cli.py     # 端到端编排与命令行
data/graphs/               # 生成的本地样例输入（9 张图）
  room_graph_seed.json                 # 主固定种子房间声学图（26 节点）
  manual_log_boundary.json             # 对数定义域边界人工样本（原始合法链）
  manual_log_boundary_naive_fused.json  # 设计师式激进融合候选（错误改写）
  manual_fp_accum.json                  # 有限精度累积/粗步长 FD 样本
  invalid_log_domain.json / invalid_bad_reference.json / invalid_zero_shape.json
  room_graph_material_changed.json / room_graph_mic_changed.json
data/reference/             # 主图中心差分参考梯度副本
outputs/                   # 全部账本、映射、报告（固定种子逐字段可复现）
  validation_report.json
  forward_records.json
  gradient_ledger.json
  fd_reference_gradients.json
  gradient_comparison.json
  fusion_mapping.json / fused_graph.json / equivalence_report.json
  attribution_report.json / attribution_report.md
  incremental_report.json + incremental/
  index.json
  scenarios/manual_log_boundary*/       # 边界样本全套对照
  scenarios/manual_fp_accum/           # 有限精度样本
tests/acceptance_check.py  # 验收脚本（断言全部业务要求）
```

## 4. 主图计算链（算子覆盖）

`p_alpha(材料吸声 3×6) + 表面积 → area_weighted_absorption → reduce_mean →
1-α → sqrt(反射系数)；p_room_dims/p_src_pos/p_mic_pos → room_image_paths
（镜像源 7 条路径长度）→ path_reflection_gain → rir_gaussian_synthesize
（可微 RIR 核）→ element_scale 归一化 → conv1d_full（卷积）→
linear_map（cos/sin DFT 矩阵）→ power_spectrum(Re²+Im²，功率谱) →
element_scale（频段标定）→ element_add_const（对数地板 1e-10）→
element_log（对数功率谱，定义域敏感）→ element_scale（×10/ln10 转 dB）→
element_add_const（标定偏置）→ element_scale（输出增益）→ weighted_sum
（标量目标 L）。`

频段：6 个声学带（63/125/250/500/1k/2k Hz），12 个频率 bin 两两归带；
`low` 带范围 [20,180] Hz 覆盖 63/125 Hz 两个低频 bin。

## 5. 容差与归因规则

- 主图账本核对声明容差：`rtol=1e-5, atol=1e-7`，中心差分 `h=1e-6`
  （自适应阶梯选步，选择器最小化“截断跳跃 + 浮点舍入”估计误差）。
  实测所有节点最大相对偏差约 `1.8e-6`，零超限。
- 边界人工样本使用 `rtol=1e-5, atol=1e-9`；有限精度样本故意使用
  `h=1e-2` 固定步长与 `rtol=1e-7`，其超限项经 `h∈{1e-2,1e-4,1e-6}`
  扫掠确认误差按 O(h²) 收敛，归类为 `finite_precision_accumulation`。
- 三类归因：
  - `finite_precision_accumulation`：解析梯度稳定，FD 偏差随 h 二次收敛；
  - `log_domain_boundary`：对数输入存在 ≤0 元素或贴近 0（`|x|≤1e-6`），
    `1/x` 局部导数放大，并按频段/坐标定位；
  - `operator_fusion_order`：融合候选与原图在链输出/边界梯度上超容差，
    且映射显示算子顺序/代数改写改变。
- 同一节点多候选时，报告给出判定依据与所依据的频段/中间量。边界样本中
  激进合并把 `log(power(x)+eps)` 错误改写为 `scale*(2*log(x))+bias`，
  在低频 bin `x=[0.0, -2.5e-9]` 处破坏对数定义域；等价性判定
  `semantic_change_detected`，受影响原始节点为
  `n_power,n_floor,n_log,n_db_scale,n_cal_bias,n_re,n_loss`，
  频段 [20,180] Hz；根因归类为融合顺序，对数边界是触发机制。

## 6. 融合策略

- 工具自身的保守融合只合并**相邻一元逐元素、静态参数、非定义域敏感**的
  算子链，且严格保持原算子顺序与定义域守卫（融合产物 `fused_chain` 的
  前向按原顺序组合原语，VJP 按同一套局部导数反向复合）。主图得到两个
  融合产物：`F1={n_band_cal,n_floor}`、`F2={n_db_scale,n_cal_bias,
  n_out_gain}`；`n_logspec`（log，定义域敏感）、`n_conv`/`linear_map`/
  归约/几何/RIR 等非逐元素算子均保持独立并在 `fusion_mapping.json` 的
  `kept_unfused` 中说明原因。
- 融合前后所有未覆盖节点的前向值与上游梯度、链边界梯度均在
  `rtol=1e-9/atol=1e-12`（梯度放宽 100×）内一致，判定 `equivalent`。
- 设计师式激进合并作为**外部候选图**单独核对（`manual_log_boundary_naive_fused.json`），
  不与安全融合混同。

## 7. 增量重算与确定性

- 修改 `p_alpha`（地毯低频 +0.15）时，仅 19 个闭包节点重算、7 个节点
  复用缓存且逐字节相等；修改 `p_mic_pos`（mic_1 位移）时 16 个重算、
  10 个复用。`incremental/*_change_report.json` 逐节点标注
  `recomputed/reused_from_cache`、`recompute_source` 与依赖路径。
- 所有报告使用固定键序、`indent=2`、无时间戳/绝对路径；验收脚本会连续
  两次 `run_all` 到临时目录并逐文件比较字节，要求完全一致。

## 8. 业务结论（对调参决策）

主固定种子图上，梯度账本与独立中心差分逐节点一致、保守融合保持可微语义，
因此“合并后低频误差上升”在本工具的核对范围内**不能归因于工具自身的
安全融合**；账本中 `p_alpha`（材料吸声系数）与 `p_mic_pos` 的梯度/
敏感性可直接用于材料参数反演与拟合校准。若设计师实际采用的是边界样本
所示的 `log(power)`→`2 log(x)` 式激进合并，则低频零穿越 bin 的对数
定义域破坏会真实改变可微语义，应回退该融合或保留功率平方与地板守卫。
