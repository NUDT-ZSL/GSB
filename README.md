# 运动生物力学表达式折叠内核

这是一个仅依赖 Python 标准库与 NumPy 的本地分析内核。它把动作捕捉、惯性关节角度和参考视频帧组织为列式批次，先对表达式做最大常量子树折叠，再以整列 NumPy 数组执行，并将折叠计划、复用事件、逐节点开销和逐批结果写入 SQLite。

## 环境

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

入口是 `main.py`，也可使用 `python -m mb_analysis`。

## 快速开始

生成可复现的样例数据与 manifest：

```bash
python main.py generate --seed 42 --batches 4 --frames 64 -o sample_dataset.json
```

样例表达式类别包括 `constant_subtree`、`partially_foldable`、`constant_only` 和 `no_constant`，覆盖纯常量子树、部分折叠、整体常量和完全无常量场景。

执行折叠与基线双计划求值，并持久化账目：

```bash
python main.py evaluate --data sample_dataset.json --db analysis.db --report report.json
```

输出逐批逐表达式开销对比：

```bash
python main.py compare --data sample_dataset.json --db analysis.db
```

按表达式和采集批次查询：

```bash
python main.py query --db analysis.db \
  --expression E_KNEE_VELOCITY --batch batch_0002
```

`evaluate`、`eval`、`fold` 是同一子命令的别名；`compare` 会额外返回每一批、每个表达式的折叠前/后检查明细。查询默认选中最新快照，可用 `--snapshot` 指定版本。

## 表达式语言

- 数值：整数与浮点，例如 `2`、`0.017453292519943295`、`1e-3`
- 布尔：`true`、`false`
- 算术：`+`、`-`、`*`、`/`
- 比较：`<`、`<=`、`>`、`>=`、`==`、`!=`
- 逻辑：`and`/`&&`、`or`/`||`、`not`/`!`
- 函数：`abs`、`sqrt`、`sin`、`cos`、`deg2rad`、`rad2deg`、`clamp(x, low, high)`、`min(...)`、`max(...)`

变量名采用数据列名，例如 `marker.head_conf`、`joint.knee_angle`、`video.frame_index`。每个 AST 节点都带有 `dtype`、`const`、`null_semantics` 和源码 `span`；变量节点另有 `variable_type`。

空值语义：

- 算术与函数节点传播空值掩码。
- 比较节点拒绝空值；同一列中存在空值时返回 `E_RUNTIME`，而不是静默丢弃整批。
- 逻辑节点传播空值掩码。

## 折叠与账目

折叠器只替换“至少包含一个运算符或函数、且整棵子树均为常量”的最大子树。单个常量叶节点不产生无意义折叠记录。记录包含：

- 被替换子树的原始节点数与源码位置
- 折叠后的常值与类型
- 整条表达式中未参与折叠的变量节点列表
- 折叠前后节点数与每批节省的常量求值次数
- 每个原始节点的 `folded_by` 与 `node_records`

完全无常量或只有常量叶节点的表达式标记为 `benefit_status = "no_benefit"`，且 `fold_records` 为空。

## 错误码

- `E_EXPR`：未知列、类型不兼容、未闭合括号、非法函数参数数量等静态错误，带 `expression_id`、`node_id`、`position`/`span`
- `E_FOLD`：常量除零、常量 `sqrt` 负实参、常量 `clamp` 上下界倒置、非常量结果等，拒绝整个表达式集合且不持久化半成品计划
- `E_RUNTIME`：运行期除零、空值比较、函数非法实参、非有限结果等，带 `batch_id`、`expression_id`、`node_id` 和折叠计划类型
- `E_DATA`：数据集或表达式文件格式错误
- `E_QUERY`：数据库查询或持久化错误

CLI 把错误以 JSON 写到 stderr，并返回非零退出码。

## 数据格式

数据集是 UTF-8 JSON。`expressions` 可以是对象映射或对象列表；每个批次包含 `batch_id`、帧范围、设备编号和列式数据：

```json
{
  "schema_version": 1,
  "seed": 42,
  "expressions": [
    {"id": "E1", "category": "partially_foldable",
     "text": "joint.knee_angular_velocity * (0.017453292519943295 * 60.0)"}
  ],
  "batches": [
    {
      "batch_id": "batch_0001",
      "frame_start": 0,
      "frame_end": 63,
      "device_id": "CAM-01",
      "columns": {
        "joint.knee_angular_velocity": {
          "dtype": "float64",
          "values": [0.0, 1.25, null]
        }
      }
    }
  ]
}
```

数值列可用 `null` 表示空值，也可额外给出 `mask` 数组。批次的 `frame_start`/`frame_end`/`device_id` 也可放在 `video` 对象中。加载器不依赖生成过程，可读取手工准备的数据集。

## 版本与去重

`snapshot_id` 是以下规范化内容组合的 SHA-256：

- 按表达式标识排序的 `id`、`text`、`category`
- 按批次标识排序的帧范围、设备号、列类型、逐行值与空值位置

生成文件内的 `digest`、manifest 中的 `snapshot_id` 与 SQLite 的版本主键使用同一规则。同一摘要重跑不会新增快照、折叠、事件、结果或对比行。

## SQLite 表

- `snapshots`：内容版本与摘要
- `batches`：帧范围、设备号、批次摘要
- `plans`：折叠前后执行计划树
- `expression_ledger`：每表达式折叠/复用次数、收益状态
- `fold_records`：逐折叠子树记录
- `plan_events`：每次折叠或复用事件及原因
- `execution_nodes`：逐节点求值次数与累计耗时
- `batch_results`：逐批结果列与空值掩码
- `comparisons`：逐批逐表达式一致性、节点求值数和耗时对比

## 测试

```bash
python -m unittest discover -s tests -v
```
