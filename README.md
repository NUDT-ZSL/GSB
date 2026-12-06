# 陶瓷釉面试制离线工具（glaze-tool）

这是一个完全离线、可复现的陶瓷釉面纹理实验工具。它把釉料配比与分段烧制曲线转成条件向量，把三角网格与逐顶点曲率/厚度转成形状约束场，用固定种子逐步生成纹理潜变量并解码为顶点颜色，导出 Pillow 纹理图，检查形状与纹理连续性，排序候选试片，支持依赖闭包内的局部重生成，以及 SQLite 版本快照查询与同种子重跑核验。

运行过程只读写本地 JSON、JSONL、PNG 与 SQLite 文件，不访问网络或外部服务。

## 环境

```bash
python3 -m pip install -r requirements.txt
```

依赖只有 `numpy` 与 `Pillow`；SQLite 使用 Python 标准库 `sqlite3`。

## 快速开始

仓库已经带有 `samples/`。从零重建并跑完整验收演示：

```bash
./glazelab init-samples --root samples --force
./glazelab demo --samples samples --out output/demo --texture-size 96
```

也可以使用模块入口：

```bash
python3 -m glaze_tool demo --samples samples --out output/demo --texture-size 96
```

`demo` 会完成：试片 A 全量生成、内嵌真值验收、三试片排序、Fe2O3 配比局部重生成、烧制曲线局部重生成、SQLite 快照插入/查询/重跑比对。全部通过时 stdout 顶层 `ok` 为 `true`。

## 样本

`samples/` 由固定种子 `20261207` 和固定步数 `12` 生成，主要文件：

```text
samples/
  manifest.json                     # 三候选试片与局部编辑示例
  formulas/glaze_a.json             # 原始氧化物质量份
  curves/curve_a.json               # 分段时刻-温度点
  meshes/bowl_a.json                # 三角网格顶点与面片
  shapes/bowl_a_params.json         # 逐顶点曲率、厚度与限制
  truth/formula_truth.json          # 内嵌配比-釉色映射真值摘要
  truth/shape_truth.json            # 注入缺陷的形状约束真值
  invalid/                          # 非正份量、时间回退的错误输入
```

`bowl_a` 故意包含一个零厚度顶点、一个薄厚度顶点与一个曲率突变区域，用于验收约束标记。

## CLI

所有命令成功时输出 JSON 并把结果写入指定本地路径；业务错误输出 `{"ok":false,"error":{"code":...}}` 并以退出码 `2` 拒绝继续。

### 1. 条件向量

```bash
./glazelab condition \
  --formula samples/formulas/glaze_a.json \
  --curve samples/curves/curve_a.json \
  --out output/condition.json
```

条件向量固定由以下部分组成：

1. 按输入顺序排列的氧化物质量比例 `mass_parts / total_mass_parts`；
2. 在首末时刻之间等间隔插值的温度序列。

输出保留 `raw_mass_parts`、`normalization_factor`、`normalization_scale`、`field_sources`。`field_sources` 对每个向量元素给出源文件、源字段、变换方式和原始份量。

业务错误码：

- `E_FORMULA_EMPTY`：配比为空或格式不支持；
- `E_FORMULA_NONPOSITIVE`：任一份量非正；
- `E_FORMULA_NONFINITE`：份量非有限数；
- `E_FORMULA_DUPLICATE_OXIDE`：氧化物重复；
- `E_CURVE_TIME_NOT_MONOTONIC`：时刻不是严格递增；
- `E_CURVE_TOO_FEW_POINTS`、`E_CURVE_NONFINITE`、`E_CURVE_INVALID_SAMPLES`：曲线点数、数值或采样数非法。

### 2. 形状约束场

```bash
./glazelab shape \
  --mesh samples/meshes/bowl_a.json \
  --params samples/shapes/bowl_a_params.json \
  --out output/shape_constraints.json
```

约束场使用面积加权顶点法向、邻边曲率变化率和厚度计算对称约束张量，并输出每个顶点的：

- `normal`、`curvature`、`curvature_rate`、`thickness`；
- `constraint_tensor`、`constraint_value`、`allowed_interval`；
- `violating`、`reasons`。

`zero_thickness` 无条件标记；`curvature_jump` 在曲率变化率超过限制时标记；厚度、曲率、约束值越界也会标记。`summary.violating_vertex_indices` 给出越界顶点索引。

### 3. 全量生成

```bash
./glazelab generate \
  --formula samples/formulas/glaze_a.json \
  --curve samples/curves/curve_a.json \
  --mesh samples/meshes/bowl_a.json \
  --params samples/shapes/bowl_a_params.json \
  --seed 20261207 \
  --steps 12 \
  --out output/trial_a \
  --texture-size 128 \
  --candidate-id trial-A \
  --formula-truth samples/truth/formula_truth.json \
  --shape-truth samples/truth/shape_truth.json
```

噪声不使用进程随机状态，而由 `sha256(seed|step|vertex|channel)` 派生。每个顶点独立迭代更新潜变量，解码时映射到该顶点的局部条件釉色区间，并在整数化后再次夹到区间内。因此同组输入、同种子、同步数重复运行，逐顶点颜色逐位一致。

输出目录包含：

```text
condition.json             # 条件向量、原始份量、来源清单
shape_constraints.json     # 每顶点约束值/允许区间/违反标记
generation_log.json        # 每步颜色均值、粗糙度均值、潜变量均值
colors.json                # 逐顶点 RGB
vertices.json              # 位置、颜色、法向、潜变量、曲率、厚度、约束
violations.json            # 形状约束 + 纹理连续性违反清单
texture.png                # Pillow 导出的 RGBA 纹理图
texture_map.json           # 包围盒、像素映射、顶点 UV、采样公式
texture_samples.jsonl      # 每个覆盖像素对应的面片、重心权重、顶点颜色
run_manifest.json          # 输入哈希、种子、步数、输出索引与摘要
```

纹理图长边分辨率由 `--texture-size` 指定，另一边的像素数由网格包围盒长宽比确定。每个覆盖像素都可经 `face + barycentric + vertices` 回查其采样来源。

### 4. 约束与连续性校验

```bash
./glazelab validate --run output/trial_a
```

也可直接指定：

```bash
./glazelab validate \
  --mesh samples/meshes/bowl_a.json \
  --params samples/shapes/bowl_a_params.json \
  --colors output/trial_a/colors.json \
  --out output/validation.json
```

连续性按边检查颜色差、颜色梯度和曲率/厚度加权后的允许连续性。每条违反项附：

- `curvature`、`curvature_rate`、`thickness`；
- `color_delta`、`gradient`、`allowed_continuity`；
- `cause`：`formula_only`、`shape_only` 或 `both`。

只要边端存在显式形状约束标记才归入形状原因；无形状标记但颜色差越限的边归入仅配比原因，因此两类条目不混淆。

### 5. 候选排序

```bash
./glazelab rank \
  --manifest samples/manifest.json \
  --out output/ranking.json
```

候选两两计算：

- 8×8×8 RGB 直方图的 L1/2 距离；
- 曲率加权纹理梯度直方图的 L1/2 距离；
- 加权合成一致性分数 `1 - (0.55 * 颜色距离 + 0.45 * 梯度距离)`。

每个候选取与其余候选的均值分数；稳定降序，分数保留 6 位小数。分数相同时按 `generation_order`、再按 ID 决胜。低于 manifest 的 `low_score_threshold` 时写入 `degraded=true`、最差配对和降级说明。

### 6. 局部重生成

只调整 Fe2O3 份量：

```bash
./glazelab partial-regenerate \
  --base-formula samples/formulas/glaze_a.json \
  --new-formula samples/formulas/glaze_a_fe_plus.json \
  --base-curve samples/curves/curve_a.json \
  --new-curve samples/curves/curve_a.json \
  --mesh samples/meshes/bowl_a.json \
  --params samples/shapes/bowl_a_params.json \
  --seed 20261207 --steps 12 \
  --out output/partial_formula
```

只调整某段保温温度：

```bash
./glazelab partial-regenerate \
  --base-formula samples/formulas/glaze_a.json \
  --new-formula samples/formulas/glaze_a.json \
  --base-curve samples/curves/curve_a.json \
  --new-curve samples/curves/curve_a_hold_plus.json \
  --mesh samples/meshes/bowl_a.json \
  --params samples/shapes/bowl_a_params.json \
  --seed 20261207 --steps 12 \
  --out output/partial_curve
```

局部重生成流程：

1. 对比原始配比份量与插值温度序列，找出实际变化字段；
2. 氧化物按角向敏感区、温度样本按高度窄带得到零权重严格为零的顶点依赖；
3. 求变化字段的依赖闭包；`--topology-radius` 可额外做网格邻接扩张，默认 `0`；
4. 只计算闭包内顶点，闭包外复用基础颜色；
5. 同时做全量新条件生成，逐顶点比较。

输出 `partial_regeneration.json`，包含 `changed_fields`、`dependency_closure.seed_vertices`、`regenerated_vertices/faces`、`boundary_vertices`，以及 `difference_report.outside_bitwise_equal`、`outside_mismatch_vertices`、`max_outside_channel_delta`。验收要求闭包外与全量重生成逐位一致。

### 7. SQLite 快照

```bash
./glazelab snapshot-save \
  --run output/trial_a \
  --db output/snapshots.sqlite \
  --version v1

./glazelab snapshot-query \
  --db output/snapshots.sqlite \
  --version v1 \
  --out output/snapshot_v1.json

./glazelab snapshot-rerun \
  --db output/snapshots.sqlite \
  --version v1 \
  --out output/snapshot_rerun.json
```

快照整行存储在 `snapshots` 表中，包含条件向量、约束场摘要/详情、逐点颜色、违反清单、网格、形状参数、生成日志与运行元数据。保存使用单个 SQLite 事务；同版本内容变化时整行 `ON CONFLICT` 替换并写 `snapshot_events` 事件：

- `action=insert/replace/unchanged`；
- `version_changed`；
- 替换前后 `config_hash` 与 `payload_hash`；
- 事件历史。

`snapshot-rerun` 不依赖原始配方文件，直接从快照内条件、网格、形状参数和种子重跑，逐位比较颜色与完整违反清单。

### 8. 真值验收

```bash
./glazelab verify \
  --run output/trial_a \
  --formula-truth samples/truth/formula_truth.json \
  --shape-truth samples/truth/shape_truth.json
```

验证项：

- 条件从原始文件重建后逐字段一致；
- 同种子重跑颜色逐位一致；
- 约束场与违反清单逐字段一致；
- 所有顶点颜色落在内嵌配比-釉色映射的逐顶点区间内；
- 全局基础釉色中心/区间与 `formula_truth.json` 一致；
- `shape_truth.json` 的 `must_violate` 全部被标记，`must_pass` 不被误标。

内嵌映射实现位于 `glaze_tool/truth.py`，映射名为 `embedded-oxide-pigment-v1`。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖条件归一化、业务错误码、确定性重跑、约束真值、纹理像素回查、违反原因区分、局部/全量逐位一致、排序平局决胜、快照替换与重跑核验。

## 代码布局

```text
glaze_tool/
  condition.py     # 配比/曲线校验、归一化、等间隔插值、来源清单
  shape.py         # 网格、法向、曲率变化率、约束张量、违反标记
  dependency.py    # 条件到顶点的紧支撑依赖与逐顶点局部条件
  truth.py         # 内嵌釉色映射与无状态噪声
  generation.py    # 逐时间步潜变量、解码、日志
  texture.py       # 包围盒投影、Pillow 导出、像素追溯
  validation.py    # 形状约束与纹理连续性合并违反清单
  ranking.py       # 候选一致性分数与稳定排序
  partial.py       # 变化字段、依赖闭包、局部/全量比对
  snapshots.py     # SQLite 替换、查询、重跑
  pipeline.py      # 全量运行目录输出契约
  verify.py        # 真值与复现验收
  sample_factory.py# 固定种子样本生成器
  cli.py           # 命令行入口
```

