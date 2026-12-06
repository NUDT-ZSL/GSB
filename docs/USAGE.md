# Papercraft 离线纸模核验工具使用说明

本工具完全在本地运行，不访问网络、不依赖外部数据文件。它完成：展开图校验、固定种子样本生成、面-边-连接关系表、绕折线的三维折叠、闭合误差与最小二乘调整、纹理生成与接缝连续性检测、角度超限核验、Markdown/JSON 报告以及 SQLite 版本化持久化。

## 1. 环境

- Python 3.10 或更高版本（当前环境验证使用 Python 3.14 与 NumPy 2.5）。
- 唯一运行期第三方依赖：NumPy。
- PNG 使用 Python 标准库 `zlib/struct` 写出；SQLite 使用标准库 `sqlite3`。

```bash
python3 -m pip install -r requirements.txt
python3 -m papercraft.cli --version
```

如需独立虚拟环境，可执行：

```bash
./scripts/setup_env.sh
```

## 2. 一键演示与验收

```bash
./run_demo.sh
```

该脚本依次执行：

1. 用固定种子 `20261207` 生成 `samples/*.plan.json`。
2. 批量运行六类样本，写入 `papercraft.sqlite` 与 `output/runs/`。
3. 查询 `PC-NORMAL-001` 的版本和运行历史。
4. 生成同一 `plan_id` 的标题修订探针并运行，在默认数据库中形成 `v1/v2` 版本记录。
5. 运行内置验收器，输出 `output/acceptance_report.md` 与 `output/acceptance_report.json`。

也可以单独运行自动化测试：

```bash
python3 -m pytest -q
python3 -m papercraft.cli acceptance --workdir .
```

当前内置验收包含 91 项检查，覆盖六类样本真值、报告定位、重跑字节级一致性、SQLite 报告一致性和同编号版本变化保留。

## 3. 命令行

### 生成样本

```bash
python3 -m papercraft.cli generate-samples --out samples --seed 20261207
```

生成样本：

| 展开图编号 | 类别 | 预期结果 | 关键定位元素 |
| --- | --- | --- | --- |
| `PC-NORMAL-001` | 闭合正常十字立方体 | 通过 | 12 条连接边全部闭合、角度均为 90° |
| `PC-REF-002` | 连接边引用越界 | 拒绝生成 | `E-HL` 引用折面下标 `9` |
| `PC-ANGLE-003` | 折叠角度超限 | 生成并报告 | `E-A1` 实际 120°，区间 `[70,100]`，偏差 20° |
| `PC-TEXTURE-004` | 纹理断裂 | 生成并报告 | `E-S-FT`、`F5` 及 F5 的其余接缝 |
| `PC-CLOSURE-005` | 连接边闭合失败 | 生成并报告 | `E-S-RB` 端点交叉错配，原始误差 1 mm |
| `PC-SCHEMA-006` | 编号重复/区间颠倒/退化 | 拒绝生成 | `E-HL`、`E-HR`、`E-HT` |

每个样本的 `ground_truth` 字段内嵌生成器真值，包括真实折叠角、预期错误码、预期闭合失败、角度偏差和纹理断裂边；主流水线不读取该字段来“伪造”结果，验收器用它核对输出。

### 只校验

```bash
python3 -m papercraft.cli validate samples/PC-SCHEMA-006.plan.json
python3 -m papercraft.cli validate samples/PC-SCHEMA-006.plan.json --json
```

存在 error 时退出码为 `2`，并输出带 `V-001` 编号、代码、元素类型、元素编号和原因的清单。校验通过才允许进入生成流程。

### 运行单个展开图

```bash
python3 -m papercraft.cli run samples/PC-NORMAL-001.plan.json \
  --db papercraft.sqlite \
  --output-root output/runs \
  --closure-tol 0.0001 \
  --texture-threshold 0.42
```

常用退出码：

- `0`：流水线执行完成；若核验发现业务问题，报告仍会生成。
- `2`：结构校验失败，已写出错误清单并写入 `rejected` 运行记录。
- `3`：使用 `--strict` 且核验报告存在闭合/角度/纹理问题。

### 批量运行

```bash
python3 -m papercraft.cli batch samples --db papercraft.sqlite --output-root output/runs
```

批量命令会继续处理校验失败样本，摘要写入 `output/batch_summary.json`。

### 查询 SQLite 历史

```bash
python3 -m papercraft.cli query --db papercraft.sqlite
python3 -m papercraft.cli query --plan-id PC-NORMAL-001 --db papercraft.sqlite
python3 -m papercraft.cli query --plan-id PC-NORMAL-001 --db papercraft.sqlite --json
python3 -m papercraft.cli query --run-id <run_id> --db papercraft.sqlite --json
```

## 4. 输入 JSON 约定

角度统一采用“两个折面变换后法向量夹角”的无符号折叠角，范围 `[0,180]` 度。铰链连接的 `target_angle` 是绕共享折线旋转的角度幅值；未提供时使用角度区间中点。`fold_sign` 为 `+1/-1`，用于明确绕折线端点顺序的旋转方向；省略时工具根据子面重心相对父面法向自动选择。

核心结构：

```json
{
  "plan_id": "PC-NORMAL-001",
  "seed": 20261207,
  "vertices": [{"id": "V1_1", "x": 1.0, "y": 1.0}],
  "faces": [
    {
      "id": "F0",
      "vertex_ids": ["V1_1", "V2_1", "V2_2", "V1_2"],
      "color": "#f6ecd6",
      "texture": {"kind": "grid", "scale": 4.0, "phase": 0.0, "seed": 123}
    }
  ],
  "creases": [
    {"id": "C-HL", "vertex_a": "V1_1", "vertex_b": "V1_2", "face_a": 0, "face_b": 1, "connection_id": "E-HL"}
  ],
  "connections": [
    {
      "id": "E-HL",
      "type": "hinge",
      "face_a": 0,
      "face_b": 1,
      "crease_id": "C-HL",
      "edge_a": ["V1_1", "V1_2"],
      "edge_b": ["V1_1", "V1_2"],
      "endpoint_pairs": [["V1_1", "V1_1"], ["V1_2", "V1_2"]],
      "angle_range": [85.0, 95.0],
      "target_angle": 90.0,
      "fold_sign": 1
    }
  ]
}
```

说明：

- `face_a`、`face_b` 是 `faces` 数组的零基下标；工具会检查越界。
- `connection.id` 必须唯一。
- `angle_range` 必须是 `[下限, 上限]`，满足 `0 <= 下限 < 上限 <= 180`。
- `type="hinge"` 表示展开图中的共享折线；`type="glue"` 表示展开图中分离、折叠后应重合的边界连接边。
- `endpoint_pairs` 明确给出三维中应当重合的端点配对，是闭合核验的权威依据。
- 纹理支持 `solid`、`grid`、`stripes`、`dots`、`checker`、`wave`。

## 5. 输出文件

每次有效运行写入：

```text
output/runs/<plan_id>/v<version>/
├── input.plan.json
├── relation_table.csv / relation_table.json
├── geometry.json
├── texture_mapping.json
├── textures/
│   ├── face_00_F0.png ...
│   ├── raw/face_00_F0.png ...
│   └── texture_contact_sheet.png
├── connection_verification.csv
├── verification_report.json
├── verification_report.md
└── run_summary.json
```

校验失败时写入：

```text
output/runs/<plan_id>/v<version>/validation_errors.json
output/runs/<plan_id>/v<version>/validation_report.md
```

`geometry.json` 包含每个折面的 4×4 位姿矩阵、法向量、展开坐标、生成三维坐标、刚性平移 LS 坐标和逐顶点闭合 LS 坐标，以及每条连接边的端点误差、实际角度和两类 LS 残余误差。

## 6. 核心算法

1. **校验**：收集全部结构错误，而不是遇到第一个错误即退出；检查顶点/折面/折线/连接编号唯一、下标存在、端点引用、多边形边归属、角度区间有序非退化、折叠图连通性和双向引用一致性。
2. **关系表**：建立 `connection -> face_a/face_b -> crease -> endpoints -> angle interval` 的扁平表，CSV 可直接用表格软件打开。
3. **逐级折叠**：以 `faces[0]` 为根，在铰链图上 BFS；父面位姿乘以绕世界空间折线轴的 Rodrigues 旋转，得到子面 4×4 刚性变换。
4. **闭合核验**：按 `endpoint_pairs` 变换端点，计算逐端点距离、最大误差和 RMS；默认容差 `1e-4 mm`。
5. **最小二乘调整**：先构建所有闭合配对的 3D 等式残差和极小正则项，求解保持折面朝向的整体平移 LS；再以生成坐标为软先验、闭合配对为高权重等式，求解逐面顶点出现点的加权 LS 坐标平差。报告同时保留原始超差量、顶点 LS 残余和刚性平移 LS 残余。
6. **纹理**：NumPy 生成 128×128 RGBA 纹理；按连接边端点 UV 采样两侧边界剖面，用归一化亮度剖面和梯度剖面计算断裂分数；随后对边界条带做共享剖面融合，输出原始图、连续处理图和接触表。
7. **角度核验**：由相邻折面位姿的法向量夹角计算实际折叠角，与区间比较；超限记录包含编号、折面、实际值、区间、方向和偏差。
8. **报告与入库**：Markdown/JSON 报告按 `RPT-001...` 编号列出问题，并给出 `connection/crease/face` 可修改元素；SQLite 保存版本、运行、关系行、问题、纹理 PNG BLOB 和全部产物元数据/文本。

## 7. 版本与历史

数据库默认是工作目录下的 `papercraft.sqlite`。

- `plan_versions` 以 `(plan_id, version)` 为主键，并对 `(plan_id, content_hash)` 建唯一约束。
- 同一文件内容重跑复用同一版本，但每次执行生成独立 `runs.run_id` 和历史记录。
- 同一 `plan_id` 的 JSON 内容哈希变化时，版本号递增，并创建 `v2/` 输出目录；旧版本目录、数据库版本、运行和问题记录均保留。
- `query --plan-id <id>` 可查看版本哈希、运行时间、状态、是否通过和输出目录；`query --run-id <id> --json` 可读取完整报告、关系行和问题。

## 8. 验收结论

运行 `python3 -m papercraft.cli acceptance --workdir .` 后查看：

- `output/acceptance_report.md`：91 项检查明细表。
- `output/acceptance_report.json`：机器可读结果。

验收直接使用生成器内嵌真值核对：

- 正常立方体 12 条连接边闭合误差为机器精度，实际角度均为 90°。
- `PC-REF-002` 报告 `E-HL` 越界并拒绝生成。
- `PC-SCHEMA-006` 同时定位重复编号 `E-HL`、颠倒区间 `E-HR`、退化区间 `E-HT`。
- `PC-ANGLE-003` 定位 `E-A1=120°`、区间 `[70,100]`、偏差 20°。
- `PC-CLOSURE-005` 定位 `E-S-RB` 的 1 mm 端点闭合失败。
- `PC-TEXTURE-004` 定位 `E-S-FT` 与 `F5`，并列出 F5 的其余异常接缝。
- 同一正常样本在两个独立输出根目录重跑时，几何、报告、关系表、摘要和全部 PNG 的 SHA-256 完全一致。
- 修改同编号样本后，SQLite 中出现 `v1/v2`，旧运行和旧产物仍可查询。
