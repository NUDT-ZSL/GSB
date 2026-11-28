# 矿山巷道轴线重建与分层描边工具

本项目是一个可离线反复运行的 Python 3 组件，用确定性的断面轮廓点与中心线测点重建巷道轴线网络，并把相邻断面镶嵌为连续表面、生成分层描边带、QC 检测清单、真值对照报告和 SVG/GeoJSON 展示结果。

## 快速开始

```bash
python3 -m pip install -r requirements.txt

# 一键生成样本、执行全量重建、检查非法输入、做增量/全量逐字节对比
python3 main.py demo --out workspace

# 运行仓库内验收测试
python3 -m unittest discover -s tests -v
```

`demo` 成功时退出码为 0，并生成 `workspace/acceptance.json`，其中包含：

- 标准样本全量运行状态；
- 三类非法输入是否返回预期业务错误码；
- 局部里程调整后的增量结果是否与干净全量重算逐字节一致。

也可以直接使用模块入口：

```bash
python3 -m mine_survey --help
python3 -m mine_survey demo --out workspace
```

## 常用命令

```bash
# 生成固定种子样本与解析真值
python3 main.py generate \
  --out workspace/sample \
  --seed 20261129 \
  --profile standard

# 仅校验输入
python3 main.py validate --input workspace/sample/project.json

# 全量重建
python3 main.py run \
  --input workspace/sample/project.json \
  --truth workspace/sample/truth.json \
  --out workspace/full

# 移动一个断面的里程
python3 main.py adjust \
  --input workspace/sample/project.json \
  --output workspace/adjusted/project.json \
  --section SEC-M-06 \
  --chainage 48.8

# 从旧缓存增量重建，并与全量参考目录比较
python3 main.py run \
  --input workspace/adjusted/project.json \
  --truth workspace/sample/truth.json \
  --out workspace/incremental \
  --cache-from workspace/full \
  --previous-input workspace/sample/project.json \
  --reference-out workspace/full_adjusted

python3 main.py compare \
  --left workspace/incremental \
  --right workspace/full_adjusted
```

样本 profile：

- `standard`：非均匀断面点、变测站间距、Y 形分叉、低置信度离群测点；应通过全部容差。
- `degraded`：极低置信度、稀疏断面；不抛未处理异常，输出稳定的加权降级轴线，并在报告中明确标记超差项。
- `critical`：故意留下两处描边覆盖缺口，用于验证 QC 不漏报。

## 输出文件

`run` 在输出目录写入：

| 文件 | 内容 |
|---|---|
| `axis.json` | 各分支拟合轴线、断面中心/朝向角、锚点与接合方式 |
| `mesh.json` | 断面环重采样、连续三角镶嵌、闭合缝与拓扑翻面检查 |
| `strokes.json` | 分层描边多边形、左右偏移线、每段接合方式、分叉圆角 |
| `checks.json` | 自交、层间穿插、宽度误差、宽度跳变、覆盖缺口等检测清单 |
| `report.json` | 对照解析真值的逐段轴线、宽度、拐角与容差报告 |
| `report.md` | 面向人工审查的 Markdown 报告 |
| `survey_display.svg` | 不含时间戳的确定性勘察展示图 |
| `survey_map.geojson` | 轴线、断面轮廓、描边带与分叉点汇总 |
| `incremental.json` | 复用/重算段落、缓存统计和几何哈希 |
| `run_summary.json` | 命令行运行摘要 |
| `cache/` | 内容寻址的环、镶嵌段、描边层缓存 |

同一工程重复运行时，`axis.json`、`mesh.json`、`strokes.json` 字节一致。`compare` 直接比较这三个文件的 SHA-256。

## 输入契约

工程输入是 `mine-survey/v1` JSON。核心字段：

```json
{
  "schema": "mine-survey/v1",
  "project_id": "Y-MINE-20261129-standard",
  "seed": 20261129,
  "config": {
    "confidence_threshold": 0.55,
    "design_width": 8.0,
    "resample_count": 32,
    "axis_step": 0.5,
    "miter_limit": 2.5,
    "stroke_layers": [
      {
        "id": "clearance",
        "name": "净空带",
        "inner_ratio": 0.0,
        "outer_ratio": 0.30,
        "color": "#f6c85f"
      }
    ],
    "tolerances": {
      "axis": 0.25,
      "orientation_deg": 2.5,
      "stroke_width": 0.12,
      "width_jump": 0.06,
      "corner_angle_deg": 3.0,
      "corner_radius": 0.25,
      "coverage": 0.03,
      "increment": 1e-9
    }
  },
  "centerline_points": [
    {
      "id": "CL-M-000",
      "chainage": 0.0,
      "x": 0.0,
      "y": 0.0,
      "confidence": 0.98
    },
    {
      "id": "CL-M-001",
      "chainage": 2.0,
      "x": 2.0,
      "y": 0.1,
      "confidence": 0.91
    }
  ],
  "branches": [
    {
      "id": "main",
      "parent_id": null,
      "junction_ref": null,
      "point_ids": ["CL-M-000", "CL-M-001"]
    }
  ],
  "connections": [],
  "sections": [
    {
      "id": "SEC-M-01",
      "branch_id": "main",
      "centerline_ref": "CL-M-000",
      "chainage": 0.0,
      "closed": true,
      "points": [[0.1, 3.2], [0.4, 3.8], [0.2, -3.4]]
    }
  ]
}
```

约束：

- 每个分支内的中心线里程严格递增；子分支首点必须是父分支上的分叉节点。
- `confidence` 必须在 `[0, 1]`。
- 里程必须有限；断面里程必须等于所引用中心线点的里程。
- 断面引用、分支引用、父分支和分叉节点必须完整且自洽。
- 闭合断面点数至少 3 且面积非零；所有点有限。首尾按环处理；若输入重复末尾首点，只移除该显式缝点并在归一化结果中标记。
- 描边层按 `inner_ratio < outer_ratio <= 1` 描述设计半宽上的径向分层；层不得重叠，但允许留缝并由 QC 报告。
- 校验失败时不创建任何轴线或描边输出。

## 业务错误码

CLI 错误以 JSON 写到 stderr，校验错误退出码为 2，处理错误退出码为 3。

| 错误码 | 含义 |
|---|---|
| `E001_IO` | 文件读取失败 |
| `E100_SCHEMA` | JSON/字段结构错误 |
| `E101_DUPLICATE_ID` | 重复 id |
| `E102_CHAINAGE_MONOTONIC` | 分支里程非严格递增或断面里程重复 |
| `E103_CHAINAGE_REFERENCE` | 断面里程与引用中心线点不一致 |
| `E104_CONFIDENCE_RANGE` | 置信度越界 |
| `E105_SECTION_REFERENCE` | 断面引用不存在或重复 |
| `E106_CONNECTION` | 分叉/父子关系矛盾或成环 |
| `E107_PARAMETER` | 设计宽度、分层或容差参数非法 |
| `E108_SECTION_GEOMETRY` | 断面点数、重复点或面积非法 |
| `E109_TRUTH_MISMATCH` | 真值工程 id 不匹配 |
| `E200_GEOMETRY_PROCESSING` | 几何处理失败 |
| `E300_DETERMINISM` | 增量与全量结果不一致 |
| `E900_INTERNAL` | 未预期异常的统一边界 |

## 模型与算法

1. 校验并排序断面；按分支中心线测点置信度构造权重。
2. 在每个断面中心建立带符号横截方向，用断面 PCA 主方向校正轴线切向；低置信度点按置信度立方降权。
3. 以断面中心、端点和分叉节点为硬锚点，以局部置信度加权方向和相邻锚点割线混合切向，构造分段三次 Hermite 轴线。
4. 闭合断面统一为逆时针，按横截方向独立确定重采样起点，再按弧长等分；非闭合断面按长度等分。首尾缝使用模索引，不复制重复缝点。
5. 相邻断面用相同环序建立参数化四边形带，生成无拓扑翻面的三角面；`plan_projection_negative_area_triangles` 单独记录平面投影折叠，不作为拓扑翻面误报。
6. 描边层以设计半宽比例为径向内/外边界，分支转弯使用斜接并由 `miter_limit` 限制尖刺；分叉节点使用圆角环，网络层通过并集消除分支互相穿插。
7. 独立 QC 用 Shapely 检查几何合法性、边界自交、偏移线自交、层间穿插；沿轴线法向射线采样实际描边厚度，检测宽度误差、相邻跳变和覆盖缺口。
8. 轴线、断面和描边对照 `truth.json` 逐段报告；超差段落在 `report.json`、`report.md` 和运行摘要中明确标记。
9. 几何结果以 8 位小数量化输出。缓存键使用 15 位数值指纹，避免“近似命中”导致增量末位漂移。

## 增量缓存

缓存按内容寻址，不依赖运行时间：

- 断面环以断面点、重采样数和量化横截方向为键；
- 镶嵌段以两端环的量化顶点为键；
- 描边分支层以轴线采样、设计宽度、层参数和接合参数为键；
- 网络层以全部分支轴线和层参数为键。

移动一个断面里程时，未变化的环和跨段直接复用；只重算相关轴线区间和受影响分支的描边层。`incremental.json` 列出复用与重算段，几何文件与干净全量重算保持字节一致。

## 测试

```bash
python3 -m unittest discover -s tests -v
python3 main.py selftest
```

测试覆盖标准样本、三类业务错误码、重复运行字节一致、增量/全量一致、低置信度退化稳定性和临界覆盖缺口检测。
