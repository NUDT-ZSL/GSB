# 离线后期资产合成内核

这是一个只使用 Python 标准库的本地资产合成系统。它把原始素材、加工配方与场记需求建成带属性约束的合成图，并提供稳定组合搜索、首次发现记录、缺失归因、复用统计、事件增量重发现和本地交互式演示。

系统不依赖网络、第三方包、真实素材或账号。Python 3.10+ 可直接运行，本仓库已用 Python 3.14 验证。

## 快速开始

```bash
# 生成固定种子样本、非法边界样本与解析真值
python3 generate_sample.py

# 全量分析
python3 -m asset_composer run artifacts/generated/sample_project.json \
  --output artifacts/run.json --no-project

# 启动本地演示，浏览器访问 http://127.0.0.1:8000/
python3 demo.py

# 运行验收测试
python3 -m unittest discover -s tests -v
```

端口被占用时可以指定其他端口：

```bash
python3 demo.py --port 8899
```

WSL 中如果浏览器没有自动打开，直接访问终端打印的本地地址即可。

## 目录

```text
asset_composer/
  parser.py            # JSON 全量校验与不可变领域模型
  graph.py             # 合成图节点/边/约束清单
  semantics.py         # 属性聚合、约束检查、步骤效果
  engine.py            # 组合搜索、发现、缺失归因、统计
  incremental.py       # 事件原子应用、依赖闭包、增量/全量比对
  sample_generator.py  # 固定种子合法/非法工程与解析真值
  web.py               # 标准库 HTTP 服务与 JSON API
  cli.py               # generate/validate/run/search/event/serve
web/                   # 无外部依赖的本地交互界面
tests/                 # 标准库 unittest 验收测试
artifacts/generated/   # 已生成的样本与真值
```

## 工程格式

工程是一个 JSON 对象：

```json
{
  "schema_version": 1,
  "project_id": "doc-assets-20261129",
  "name": "纪录片后期资产合成样本",
  "attribute_bounds": {
    "quality": {"min": 0, "max": 100},
    "color": {"min": 0, "max": 1}
  },
  "materials": [
    {
      "id": "M001",
      "type": "video",
      "duration": 14,
      "scene": "S01",
      "attributes": {"quality": 78, "color": 0.8, "stability": 0.9},
      "available": 3
    }
  ],
  "recipes": [
    {
      "id": "R01",
      "name": "基础调色混音",
      "required_materials": [
        {
          "key": "main_video",
          "types": ["video"],
          "quantity": 1,
          "constraints": {"quality": {"min": 55}}
        }
      ],
      "prerequisites": [],
      "steps": [
        {
          "id": "grade",
          "name": "调色",
          "process": "color_grade",
          "params": {"contrast": 1.08},
          "input_constraints": {"quality": {"min": 50}},
          "effects": {"quality": {"add": 2}, "color": {"add": 0.04}}
        }
      ],
      "output": {
        "asset_type": "clip",
        "quantity": 1,
        "attribute_effects": {"quality": {"add": 3}}
      }
    }
  ],
  "demands": [
    {
      "id": "D01",
      "name": "主纪录片成片",
      "quantity": 1,
      "requirements": {
        "asset_type": "clip",
        "attributes": {"quality": {"min": 80}, "color": {"min": 0.8}},
        "required_processes": ["color_grade"]
      }
    }
  ]
}
```

约束支持 `min`、`max`、`eq`、`in`、`not_in`。加工效果支持直接数字（加法）、`{"add": n}`、`{"mul": n}` 和 `{"set": n}`。

### 装载校验

解析器先收集整份文档的所有错误，只有零错误时才构造内核对象，因此不会部分装载。错误包含稳定 `code` 和 JSON 路径，例如：

```json
{
  "code": "attribute_out_of_range",
  "path": "$.materials[0].attributes.quality",
  "message": "material quality=120 is outside [0.0, 100.0]"
}
```

内置非法样本覆盖：

- 循环配方引用：`$.recipes[1].prerequisites[0]`
- 空必需素材槽：`$.recipes[0].required_materials`
- 重复素材编号：`$.materials[1].id`
- 属性越界：`$.materials[0].attributes.quality`
- 需求数量为零：`$.demands[0].quantity`

### 合成图

图中有四类节点：

- `material`：原始素材
- `recipe`：加工配方
- `intermediate`：步骤产生的中间产物
- `demand`：资产需求目标

边保留 `slot`、`quantity_per_run`、属性约束、步骤顺序、`process` 与完整 `params`。输出还包含按边索引的 `constraint_manifest`。

### 组合搜索口径

- 对每个需求，只考虑 `output.asset_type` 匹配的顶层配方。
- 配方运行次数为 `ceil(需求数量 / output.quantity)`。
- 每次运行使用同一素材选用；`available` 是库存单位，顶层配方、前置配方共享库存上限。
- 非时长属性按数量加权均值聚合，`duration` 默认求和；配方可用 `aggregation` 覆盖单属性聚合方式。
- 先聚合素材与前置配方产物，再顺序执行步骤效果，最后应用输出属性效果。
- 稳定排序键为：素材使用单位数、总步骤执行数、配方编号、规范化素材签名。同一输入多次运行逐条一致。
- 每条组合包含具体素材、配方运行、前置配方、逐步骤账目、输出属性，以及素材/步骤/库存/数量/过程覆盖的完整执行依据。

### 发现、缺失与统计

- 发现顺序按需求顺序、需求内稳定组合顺序、依赖路径顺序推进。
- 每种配方首次出现记录为 `first` 并获得 `FD###` 与触发路径；后续记录为 `duplicate` 并关联首次记录。
- 没有任何可行组合触达的配方列入 `unreachable_recipes`。
- 只有需求没有可行组合时才生成缺失归因。归因分为 `missing_material`、`missing_step`、`attribute_gap`，并给出最多 5 条按属性差距排序的最接近候选。
- 复用统计只从可行组合、配方计划和发现事件计算。素材引用单位总和与组合账目一致。

## 事件与增量重算

素材替换要求沿用原素材编号，避免隐式改写配方引用：

```json
{
  "type": "replace_material",
  "material_id": "M001",
  "replacement": {
    "id": "M001",
    "type": "video",
    "duration": 14,
    "scene": "S01",
    "attributes": {"quality": 52, "color": 0.62, "stability": 0.8},
    "available": 3
  }
}
```

配方步骤参数变更：

```json
{
  "type": "update_recipe",
  "recipe_id": "R01",
  "step_id": "grade",
  "params": {"contrast": 1.18, "saturation": 1.12},
  "effects": {"quality": {"add": 9}, "color": {"add": 0.08}}
}
```

也支持完整 `replacement` 配方对象、`changes` 浅合并和数组形式的 `step_updates`。

事件处理顺序：

1. 在副本上应用事件并全量校验；失败时内核状态完全不变。
2. 用新旧合成图求素材/配方到需求的反向依赖闭包。
3. 只重跑闭包内需求的组合搜索与缺失归因，其余需求复用缓存。
4. 用当前完整工程再做一次全量分析。
5. 逐需求比较可行组合、缺失归因，并比较发现表、统计和图，输出一致性报告。

示例事件后通常出现“重算需求少于全部需求、复用需求大于零”，且所有逐需求比对为 `PASS`。

## 命令

```bash
python3 -m asset_composer generate --seed 20261129 --out artifacts/generated
python3 -m asset_composer validate PROJECT.json --output graph.json
python3 -m asset_composer run PROJECT.json --output result.json
python3 -m asset_composer search PROJECT.json --material-type video --attr quality=80 --query S04
python3 -m asset_composer event PROJECT.json EVENT.json --report-only
python3 -m asset_composer serve --project PROJECT.json --port 8000
```

## 本地 Web API

演示服务由标准库 `ThreadingHTTPServer` 提供：

- `GET /api/state`：当前工程与完整内核结果
- `GET /api/project`：当前工程 JSON
- `POST /api/validate`：只校验，不装载
- `POST /api/load`：校验并装载
- `POST /api/event`：应用事件并返回增量结果与一致性报告
- `POST /api/reset`：重载启动时指定的磁盘样本
- `GET /api/search?type=video&attr=quality:80&q=S04`：复用资产检索
- `GET /api/event-examples`：生成器提供的示例事件

前端只渲染这些 API 返回的数据，不在浏览器端复制搜索或统计逻辑。

## 确定性样本与真值

`artifacts/generated/sample_project.json` 由固定种子 `20261129` 生成，包含：

- 10 份素材、7 个配方、6 条需求
- 多配方竞争与前缀配方链
- 批量需求与库存限制
- 不可达配方
- 缺少素材、缺少步骤、属性不足三类缺失

`sample_truth.json` 记录工程 SHA-256、对象计数、图节点/边计数、逐需求组合编号、首次发现顺序、不可达配方和非法样本的精确错误路径。相同种子重复生成的文件逐字节一致。

## 验收

`tests/test_kernel.py` 覆盖：

- 固定种子逐字节确定性与非法样本路径
- 合成图节点类型、约束清单与步骤参数
- 组合稳定排序、数量/库存/属性/步骤账目一致性
- 首次发现顺序、重复关联与不可达配方
- 三类缺失归因和最接近候选
- 复用统计与组合账目口径一致
- 素材替换/配方变更后的增量结果逐需求等于全量重算
- 非法事件不部分应用
- CLI 和 HTTP 演示状态入口

运行：

```bash
python3 -m unittest discover -s tests -v
```
