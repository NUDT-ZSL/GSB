# 可摘局部义齿设计推演内核

这是一个仅使用 Python 标准库、可在本机反复运行的可摘局部义齿（RPD）设计教学内核。它把固定种子工程读入、逐步骤操作、规则裁决、失败归因、修复区间反推、修订增量重算、撤销回放和诊断视图连接成一条可复核链路。

运行数据全部来自仓库内的固定种子工程与冻结标注文件，不访问网络、外部服务或真实临床数据。

## 快速开始

环境要求：Linux / WSL Ubuntu、Python 3.10+。不需要安装任何第三方包。

```bash
# 完整验收：冻结标注、两个修订、撤销复核，并重新生成诊断 HTML
python3 -m rpd_kernel verify

# 标准库单元测试
python3 -m unittest discover -s tests -t . -v

# 校验工程
python3 -m rpd_kernel validate --project data/project.json

# 逐步骤摘要
python3 -m rpd_kernel run --project data/project.json

# 修订增量与全量逐部件比对
python3 -m rpd_kernel revise --project data/project.json \
  --revision REV-01-LIGHTER-PREP

# 撤销最近一步并回放核对
python3 -m rpd_kernel undo --project data/project.json \
  --scenario UNDO-01-LAST-STEP

# 生成本地静态诊断视图
python3 -m rpd_kernel diagnose \
  --project data/project.json \
  --out reports/diagnostic.html
```

打开 `reports/diagnostic.html` 即可查看逐步骤测量、固位力、干涉量、规则裁决、失败归因、修复区间、修订增量/全量并排差异和撤销审计。页面内嵌的完整 JSON 与页面表格来自同一个内核结果对象。

## 仓库结构

```text
data/project.json          固定种子 424242 的 RPD 工程
data/annotations.json      冻结的逐步骤、修订与撤销标注真值
reports/diagnostic.html    由内核结果生成的本地诊断视图
rpd_kernel/
  model.py                 工程 schema 解析、引用/范围校验
  geometry.py              就位道投影、倒凹、聚合度、固位力
  evaluator.py             干涉、规则裁决、归因、修复区间
  kernel.py                确定性逐步推演与状态快照
  incremental.py           依赖闭包、增量重算、全量比对
  session.py               撤销、漂移检测、回放复核
  diagnostics.py           与内核同源的静态诊断视图
  sample.py                固定种子样本与标注真值生成器
  verification.py          冻结真值验收
  cli.py                   `python3 -m rpd_kernel` 入口
tests/                     标准库 unittest 验收测试
```

## 工程数据

`data/project.json` 由 `python3 -m rpd_kernel generate --seed 424242 --out data --force` 确定性生成并提交。主要字段：

- `teeth`：基牙冠高、牙位类型、8 个轴面的轮廓采样点、预备参数上下限。
- `components`：卡环、基托、人工牙的初始状态、允许范围；基托还包含配合间隙与内径几何。
- `edges`：基牙—部件—约束边。引擎也会自动把 `component.tooth_id` 看作依赖边。
- `operations`：学员逐步执行的操作序列。
- `rules`：带 `priority` 的规则表；同部件匹配多条规则时选择最高优先级，同优先级按规则 ID 排序，并在结果中列出冲突匹配。
- `revisions`：局部替换某一步操作，用于依赖闭包增量重算。
- `undo_scenarios`：撤销与全量回放场景。
- `seed`：固定种子；生成器用它产生牙冠轮廓差异，运行内核本身不再使用随机数。

## 计算定义

长度一律以整数微米 `um` 输出，角度以度输出，固位力以整数毫牛 `mN` 输出。

### 就位道投影

就位道向量为 `d=(dx,dy,dz)`。对轴面角度 `theta` 的轮廓采样：

```text
r_eff(h, theta) = r(h, theta)
                  - h * (dx*cos(theta) + dy*sin(theta)) / dz
```

预备会改变轴面轮廓：轴面预备量在高度轮廓处作用最强，聚合度增量通过增加冠向线性收缩实现。所有派生量都在修改后的轮廓上重新计算。

### 倒凹与聚合度

- 高度轮廓：每个轴面投影轮廓的最大半径位置。
- 倒凹深度：高度轮廓半径与该轴面高度轮廓以下采样半径之差的最大正值。
- 轴面聚合度：`2*atan(max(0, -(r_top-r_base)/crown_height))`，逐轴面计算，基牙汇总取最大值。
- 卡环实际倒凹：卡环尖高度处至该轴面高度轮廓的径向差；卡环尖高于高度轮廓时为 0。

每步骤均输出逐轴面测量、控制轴面、高度轮廓、投影公式和汇总依据。

### 固位力

```text
F_mN = floor(L_um * U_um * round(1000*cos(theta)) * k / 1_000_000)
```

其中 `L_um` 为卡环臂长，`U_um` 为卡环尖实际倒凹深度，`theta` 为聚合度，`k` 为规则表中的 `retention_coefficient`。

### 基托干涉

```text
配合面间隙不足 = max(0, required_gap_um - fit_gap_um)
几何重叠       = max(0, tooth_radius_um - (inner_radius_um - |offset_um|))
总干涉量       = round(配合面间隙不足 + 几何重叠)
```

两个分量和总量分别输出。投影半径按基托 `seat_height_um` 所在轴面插值。

## 失败归因与修复区间

部件级标签：

- `UNDERCUT_LOW`：卡环实际倒凹低于规则下限。
- `RETENTION_LOW`：倒凹达标但固位力低于规则区间。
- `RETENTION_HIGH`：固位力高于规则上限。
- `INTERFERENCE_EXCEEDED`：基托总干涉量高于规则阈值。
- `MULTIPLE_FAILURES`：同一部件或同一步骤同时存在多项失败。
- `OPERATION_REJECTED`：操作参数越界，状态未改变。

失败步骤同时给出：

- 倒凹深度缺口（`um`）。
- 干涉超出量（`um`）。
- 固位力超上限量和低于下限量（`mN`）。
- 每个候选操作参数的可行区间；区间值通过逐整数重算筛选，而非线性猜测。
- 单一失败时给出单个参数区间；多项失败时给出每个失败部件各取一个独立调整量的联合修复方案，并对端点/中点执行完整步骤复核。

## 增量、撤销与诊断

修订时，从新旧操作目标出发，沿 `edges` 和隐式“部件—基牙”边求依赖闭包。修订点之前的步骤复用；闭包内部件逐步骤重算，闭包外部件复用基线结果。随后与从修订序列开头全量回放的每个部件比较固位力、干涉量、倒凹和判定标签，输出差异位置。

撤销前检查当前状态与最后一步 `after_state` 以及历史快照是否一致。若发现漂移，返回 `INCONSISTENT_BEFORE_UNDO` 和字段差异，不覆盖当前状态。一致时恢复上一步状态，并重新执行闭内部件增量求值、逐快照与剩余序列全量回放比对。

## 业务错误码

入口校验使用稳定错误码和 JSONPath 位置：

- `E_MISSING_FIELD`：必填字段缺失。
- `E_INVALID_TYPE`：字段类型错误。
- `E_PARAM_OUT_OF_RANGE`：工程参数越界。
- `E_UNKNOWN_REF`：连接边、操作目标或轴面引用不存在。
- `E_DUPLICATE_ID` / `E_DUPLICATE_ASPECT` / `E_DUPLICATE_STATION`：重复标识或采样。
- `E_INVALID_GEOMETRY`：轮廓未覆盖牙龈端与冠端等几何错误。
- `E_INVALID_INSERTION_DIRECTION`：就位道为零向量或缺少冠向分量。
- `E_NO_APPLICABLE_RULE`：卡环或基托没有匹配规则。
- `E_UNSUPPORTED_SCHEMA` / `E_UNIT_MISMATCH`：schema 或单位不匹配。

运行期非法操作不污染状态，记录为步骤级 `E_OPERATION_PARAM_OUT_OF_RANGE`、`E_OPERATION_INVALID_TYPE`、`E_OPERATION_UNKNOWN_PARAM` 或 `E_OPERATION_TARGET_KIND` 等归因。

## 验收结果

当前固定种子工程包含 3 颗基牙、9 个部件、15 条依赖边、12 步操作、6 条冲突规则、2 个修订和 1 个撤销场景。冻结标注覆盖每一步的逐基牙倒凹/聚合度、逐部件固位力、干涉量、规则选择、归因和快照哈希。

`python3 -m rpd_kernel verify` 应输出：

```text
status: PASS
- fixed_seed_annotation_truth: PASS
- revision_incremental_equals_full: PASS
- undo_replay_equals_full: PASS
- diagnostic_view: PASS
truth differences: 0
```

测试只使用 `unittest`、`json`、`math`、`random` 等标准库模块。
