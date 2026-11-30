# MolGen Conditions

一个完全本地、可重复运行的二维分子图 + 自然语言性质约束三维构象生成内核。输入是候选分子的原子/键/芳香标记 JSON 和性质文本，输出是确定性三维坐标、几何合理性报告、逐约束评分排序、冲突裁决日志，以及可按任务标识回读和回放的 SQLite 参数快照。

实现只依赖 Python 标准库和 NumPy，不需要外部数据集、在线服务或数据库服务。

## 快速开始

```bash
python3 -m pip install -r requirements.txt

python3 -m molgen generate \
  --molecules samples/batch.json \
  --properties samples/properties.json \
  --out runs/demo \
  --seed 42 \
  --steps 8
```

等价的单文件路径形式：

```bash
python3 -m molgen generate \
  --molecules samples/molecules/ethanol.json samples/molecules/benzene.json \
  --properties samples/properties.json \
  --out runs/two-molecules
```

`samples/batch.json` 也可以换成目录，CLI 会读取目录中所有 `*.json` 分子文件。性质文件支持 JSON 映射和带 `[candidate_id]` 段头的纯文本，`samples/properties.txt` 是纯文本示例。

## 输入格式

分子 JSON：

```json
{
  "id": "phenol",
  "name": "phenol aromatic graph",
  "atoms": [
    {"id": 1, "element": "C", "aromatic": true},
    {"id": 7, "element": "O", "acceptor": true, "donor": true}
  ],
  "bonds": [
    {"a": 1, "b": 2, "order": 1.5, "aromatic": true},
    {"a": 1, "b": 7, "order": 1}
  ]
}
```

- `atoms[].id` 必须是唯一整数；重复编号返回 `E_INPUT_DUPLICATE_ATOM_ID`。
- `atoms[].element` 支持 H、B、C、N、O、F、Si、P、S、Cl、Br、I、Se，也接受大小写不敏感的元素符号。
- `bonds[].order` 支持 `1`、`1.5`、`2`、`3`，或 `single`、`double`、`triple`、`aromatic`。
- 可选字段：`formal_charge`、`max_valence`、`acceptor`、`donor`、二维坐标 `x`/`y`。
- 为了兼容手写样例，也接受 `atom_id`/`index`、`symbol`、`atom1`/`atom2`、`from`/`to`、`bond_order` 别名。
- 原子价态按键级和计算；芳香稠合原子允许额外的 0.5 芳香键级余量。

性质文本 JSON：

```json
{
  "ethanol": "水溶性偏高、芳香环占比不超过 10%、氢键受体数量接近 1",
  "contradiction_demo": "氢键受体数量至少 3、氢键受体数量不超过 1"
}
```

当前可解析的性质：

| 方向/形式 | 示例 |
| --- | --- |
| 水溶性偏高/偏低 | `水溶性偏高`、`水溶性偏低` |
| 刚性/平面性偏高/偏低 | `刚性偏高`、`平面性偏低` |
| 极性基团舒展 | `极性基团应充分舒展`、`极性基团外展` |
| 芳香环占比上限/下限/区间/目标 | `芳香环占比不超过 40%`、`20%-40%`、`不宜过大` |
| 氢键受体数量 | `接近 3`、`2-4`、`至少 2`、`不超过 4` |
| 氢键供体数量 | `接近 2`、`1 到 3` |
| 可旋转键数量、分子量 | `不超过 8`、`低于 300` |

百分比自动归一到 `0..1`。没有显式数值的“偏高/偏低”使用内部目标值；无法识别任何约束或已识别属性缺少必要数值时返回 `E_PROPERTY_UNPARSABLE`。

## 冲突裁决

预先声明的优先级写入代码常量、生成日志和 SQLite 快照：

```text
rigidity: 100
aromatic_ring_fraction: 90
solubility: 70
polar_extension: 60
hba / hbd: 50
rotatable_bonds / molecular_weight: 40
```

当文本同时要求“刚性/平面性”和“溶解度/极性基团舒展”时，刚性方向获胜；低优先级约束的权重被显式置为 `0.0`，并记录原权重、优先级、被降级约束 ID 和理由。评分不会对被降级约束做隐式平均，也不会把它计入总权重。

若同一性质出现可行区间不相交且优先级相同的约束（例如同时要求 HBA 至少 3 和不超过 1），候选标记为 `constraint_conflict` 并排除出排序，两个约束 ID 和各自区间写入失败原因。

`phenol` 与 `paracetamol` 的样例展示了“刚性 vs 水溶性/极性舒展”的可观察降级；`contradiction_demo` 展示不可裁决冲突。

## 输出

一次生成会在 `--out` 下写出：

```text
conditions/<candidate>.npz          条件向量
conditions/<candidate>.json         向量布局、来源哈希、分子、约束
conformations/<candidate>.xyz       三维坐标
conformers.json                     批量坐标、原子类型、键和坐标哈希
geometry_report.json                每候选键长/键角、类型分桶、越界明细
ranking.json                        仅含通过候选的排序与逐约束明细
ranking.csv                         四小数排序表
generation_log.json                 条件哈希、步进日志、冲突裁决
run_summary.json                    任务标识、快照标识和产物路径
snapshots.sqlite3                   参数快照和结果
```

条件向量编码包含：原子特征、`n_atoms × n_atoms` 邻接矩阵、带键级的键特征，以及每个性质约束的类型、方向、目标/上下界、权重、原始权重、优先级和启用状态。向量维度随分子变化，`conditions/<candidate>.json` 中的 `layout` 给出每段偏移和宽度；`load_condition()` 会校验向量哈希、来源哈希并重新编码比对，确保向量和原始分子/性质一一对应。

评分只使用启用且权重大于零的约束：

```text
normalized_deviation = clamp(raw_deviation / tolerance, 0, 1)
score = sum(applied_weight / total_active_weight * normalized_deviation)
```

每条明细同时给出 `normalized_deviation`、`weighted_contribution`、四小数文本和 `score_check`，排序分数由四位小数的明细贡献相加，可直接核对。

## 几何与失败分类

生成器以条件向量为初始潜变量，使用固定随机种子派生初态，在每个宏观生成步中执行确定性的键长/键角/排斥几何优化，并按启用约束施加平面化或极性基团外展。键长按元素对和键级取目标值及合理区间；键角按中心原子杂化类型取目标值及合理区间。最后按十位小数固定坐标并重复回放。

若几何优化在允许的确定性重启次数内仍越界，报告会给出：

- 具体原子编号（`bond` 为两端原子，`angle` 为中心及两侧原子）；
- 实际值、允许区间和目标值；
- 键长超出 Å 数或键角超出度数；
- 按原子对类型/键级、按 `邻接元素-中心元素:杂化` 分桶的计数、平均偏离、最大偏离和越界数。

失败原因固定分类：

```text
valence_invalid             价态/键级不允许，定位到 atom_id
geometry_out_of_bounds      键长或键角越界，定位到 atom_ids
property_deviation_exceeded 归一化性质偏差超限，定位到 constraint_id
constraint_conflict         同性质约束无解，定位到 constraint_ids
```

失败候选保留诊断信息但不进入 `ranking.json` 的 `ranking` 数组；它们只出现在 `excluded`，且不会参与最终排序。

## 查询与快照回放

```bash
# 查询完整任务
python3 -m molgen query --db runs/demo/snapshots.sqlite3 \
  --task-id <snapshot_id> --what all

# 只读参数快照
python3 -m molgen query --db runs/demo/snapshots.sqlite3 \
  --task-id <snapshot_id> --what snapshot

# 回读种子、步数和条件向量，重新生成并逐坐标比较
python3 -m molgen replay --db runs/demo/snapshots.sqlite3 \
  --task-id <snapshot_id> --out runs/demo-replay
```

SQLite 的 `tasks`、`snapshots`、`conditions`、`results` 表分别保存任务元数据、条件摘要/优先级裁决、完整条件向量与输入快照、逐候选结果。快照包含 `seed`、`steps`、内部迭代数、条件向量摘要/哈希、来源哈希和完整裁决记录。`replay` 使用同一任务记录重新生成，输出每个候选的 `previous_coordinate_sha256`、`replayed_coordinate_sha256`、最大绝对坐标差和 `exact_coordinate_match`。

## 错误响应

业务错误以 JSON 返回，退出码非零，不输出 Python traceback：

```json
{
  "ok": false,
  "error": {
    "code": "E_INPUT_MISSING_FIELD",
    "message": "molecule[bad].atoms[0] 缺少必需字段 element",
    "details": {"field": "element", "location": "molecule[bad].atoms[0]"}
  }
}
```

主要错误码：`E_INPUT_MISSING_FIELD`、`E_INPUT_DUPLICATE_ATOM_ID`、`E_INPUT_DUPLICATE_BOND`、`E_INPUT_UNKNOWN_ATOM_REF`、`E_INPUT_BAD_JSON`、`E_INPUT_BAD_VALUE`、`E_PROPERTY_UNPARSABLE`、`E_PROPERTY_MISSING`、`E_FILE_NOT_FOUND`、`E_DB`、`E_NOT_FOUND`、`E_IO`。

## Python API

```python
from molgen import generate_batch, replay_task
from molgen.conditions import load_condition
from molgen.store import query_task

summary = generate_batch(
    ["samples/molecules/ethanol.json"],
    "samples/properties.json",
    "runs/api",
    seed=42,
    steps=8,
)
task_id = summary["snapshot_id"]
snapshot = query_task("runs/api/snapshots.sqlite3", task_id, "snapshot")
replay = replay_task("runs/api/snapshots.sqlite3", task_id, "runs/api-replay")
bundle = load_condition("runs/api/conditions/ethanol.npz")
```

## 测试

```bash
python3 -m unittest discover -v
```

测试覆盖：已知乙醇/乙酸/苯参考构象的键长键角区间、条件向量落盘回读、同种子同步数坐标哈希一致、SQLite 快照回放逐坐标一致、冲突降级与无解冲突、四小数评分明细对账、四类失败原因定位，以及缺字段/重复原子编号/不可解析性质文本的 CLI 业务错误码。

## 范围说明

这是一个面向筛选前初排的轻量内核：不依赖量子化学或力场数据库，不推断隐式氢，不处理互变异构/立体化学枚举，也不替代正式对接前的力场优化。输入应显式给出需要参与几何核验的重原子；对复杂过渡金属、自由基或特殊价态，可通过 `max_valence` 和显式字段扩展。
