# 陶壶修复与数字化记录

这是一个完全本地、确定性的陶质文物修复演示。它从解析曲面生成一件带口沿缺口与腹部剥落的陶壶扫描网格，自动提取孔洞边界、构造对称映射补片、法线约束缝合、多来源位移层合成、四视角渲染，并把每个补片与位移来源发布到 SQLite 快照中。

项目只依赖 `NumPy` 和 `Flask`。SQLite、PNG 编码、二进制网格读写、法线计算与软件光栅化均使用 Python 标准库或项目内实现，不需要外部扫描服务、GPU、OpenEXR 或图像库。

## 快速开始

```bash
python3 -m pip install -r requirements.txt

# 1. 生成固定种子的扫描网格、位移贴图、相机与解析真值
python3 generate_sample.py

# 2. 运行完整修复并发布第一个 SQLite 快照
python3 -m ceramic_restoration run --label "baseline restoration"

# 3. 启动演示服务，浏览 http://127.0.0.1:5000
python3 app.py

# 4. 运行验收核对
python3 -m ceramic_restoration verify --out artifacts/verification.json

# 5. 单元测试
python3 -m unittest discover -s tests -v
```

也可以直接安装为命令：

```bash
python3 -m pip install -e .
ceramic-restoration generate
ceramic-restoration run
ceramic-restoration serve
```

## 确定性样本

`generate_sample.py` / `ceramic_restoration.generator` 使用固定种子 `20261129`，生成：

- `artifacts/sample/scan_vertices.f32`：小端 `float32`，`N × 3`。
- `artifacts/sample/scan_faces.i32`：小端 `int32`，`M × 3`。
- `artifacts/sample/complete_vertices.f32`、`complete_faces.i32`：修复前解析真值壳体。
- `artifacts/sample/symmetry.json`：竖直对称轴、镜像平面与 `4 × 4` 映射矩阵。
- `artifacts/sample/displacement_128.f32` 等：多分辨率方形位移场，`[-1, 1]`。
- `artifacts/sample/cameras.json`：四视角相机与两盏灯参数。
- `artifacts/sample/truth.json`：孔洞移除面、解析边界环、面积和位移公式真值。
- `artifacts/sample/manifest.json`：所有文件的 SHA-256 与内容摘要。

网格是绕竖直轴的闭合解析曲面，包含顶部、底部端盖。口沿缺口与腹部剥落通过确定性面片移除形成；解析真值保存了每个孔洞的有序顶点环，可直接用于核对。

位移贴图采样约定：

- `u`：绕竖直轴的归一化方位角，周期边界。
- `v`：归一化高度。
- 像素中心位于 `(i + 0.5) / resolution`。
- 采样使用 u 方向环绕、v 方向夹取的双线性插值。

## 修复流水线

核心模块：

| 模块 | 职责 |
|---|---|
| `holes.py` | 半边边界提取、有序环、面积、法线与真值匹配 |
| `patches.py` | 竖直平面镜像候选、源区域、变换矩阵与覆盖面积 |
| `stitching.py` | 共享边界缝合、过渡环顶点、法线约束、逐边报告 |
| `displacement.py` | 多分辨率采样、按操作顺序合成来源层、逐区域位移 |
| `diagnostics.py` | 法线不连续、位移跳变、阈值判断与报告冲突 |
| `rendering.py` | NumPy z-buffer 透视光栅化、光照、过渡带叠加 |
| `storage.py` | SQLite 发布快照、暂存工作区、恢复与重算历史 |
| `service.py` | 暂存、发布、局部重算和全量参考核对 |
| `verification.py` | 解析真值与端到端验收 |

补片构造使用孔洞边界顶点作为共享缝合边；内部顶点通过镜像变换投到完整侧曲面，再映回缺失区域。缝合阶段在边界邻域插入过渡环，使用原扫描边界法线与补片法线按约束强度加权。缝合后的网格应为水密网格，残存边界环数为 0。

每处边界边报告包括：

- 位置、起止顶点、所属区域与补片。
- 原始补片法线与原网格法线夹角。
- 法线约束后的报告夹角。
- 阈值、超限标记、约束强度与过渡带宽度。

## 位移来源与操作顺序

每个位移区域可以包含多条来源，来源标记为：

- `symmetry_mapping`：对称映射
- `texture_reference`：纹样参考
- `manual_adjust`：手工微调

配置中的 `displacement_sources` 列表顺序就是操作序列。合成规则：

1. `symmetry_mapping`、`texture_reference`：按 `alpha` 混合到当前层。
2. `manual_adjust`：把 `alpha × scale × map` 加到当前层。

同一区域的所有来源参数、顺序、每层校验值、统计量和最终位移都会写入 SQLite 与 `displacement/regions.json`。原始区域也统一采样基准颗粒层，使补片与原始区域在渲染时使用同一套位移和重算法线流程。

## 输出目录

完整快照位于：

```text
artifacts/runs/<snapshot_id>/
  analysis/holes.json
  analysis/patch_candidates.json
  patches/*.f32, *.i32, *_record.json
  stitch/stitched_vertices.f32
  stitch/stitched_faces.i32
  stitch/boundary_angle_report.json
  displacement/displaced_vertices.f32
  displacement/final_displacement.f32
  displacement/normals.f32
  displacement/regions.json
  diagnostics/continuity.json
  renders/render_view_*.png
  renders/render_view_*_depth.npy
  renders/render_view_*_normal.npy
  renders/render_view_*_band_mask.png
  summary.json
  summary.md
```

`*_depth.npy` 为相机空间 `float32` 深度，`*_normal.npy` 为世界空间 `float32` 单位法线。PNG 由项目内编码器写出，不使用 Pillow。

过渡带宽度为：

```text
transition_width = transition_width_base × normal_constraint_strength
```

因此调整法线约束强度会直接改变缝合报告的过渡带宽度、渲染叠加标记和诊断采样位置。

## SQLite 快照

数据库默认是 `artifacts/restoration.db`。主要表：

- `snapshots`：已发布快照、完整配置、摘要与内容校验值。
- `patch_records`：补片来源、映射矩阵、源区域、参数与覆盖面积。
- `displacement_regions`：区域操作序列、统计与字段文件。
- `displacement_sources`：逐来源类型、分辨率、参数、图层文件与哈希。
- `stitch_edges`：逐边法线报告。
- `diagnostics`、`report_conflicts`：连续性诊断与冲突。
- `renders`：视角、文件、哈希、可见区域与复用来源。
- `recompute_history`：局部重算影响范围、复用范围、局部/全量误差。
- `snapshot_files`：归档文件清单与 SHA-256。
- `working_state`：未发布编辑，独立于快照。
- `operation_events`：发布与恢复事件。

发布是事务性的。恢复只读取 `snapshots` 及其子表内容，再清空工作区暂存，因此未提交的临时编辑不会出现在恢复结果中。

## 局部重算

示例：只把腹部纹理参考层降到 256：

```bash
python3 -m ceramic_restoration recompute \
  '{"kind":"displacement_resolution","region_id":"belly_spall","operation_id":"belly-op-02","resolution":256}'
```

示例：调整口沿补片的镜像平面角度：

```bash
python3 -m ceramic_restoration recompute \
  '{"kind":"symmetry_mapping","region_id":"rim_notch","parameters":{"mirror_angle_deg":3.75}}'
```

局部重算会：

1. 只重建受影响的补片与位移层。
2. 复用其他区域的已提交补片、位移和法线数组。
3. 重算依赖该区域的渲染视角，其余视角直接复制上一快照的文件。
4. 在内存中运行一次全量参考计算，逐顶点比较位移与法线。
5. 将影响范围、复用范围、最大误差与通过状态写入 `recompute_history`。

默认容差在 `DEFAULT_CONFIG["incremental"]`：位移 `1e-9`、法线分量 `1e-9`、法线夹角 `1e-6°`。

暂存与恢复：

```bash
python3 -m ceramic_restoration stage \
  '{"kind":"displacement_resolution","region_id":"rim_notch","operation_id":"rim-op-02","resolution":64}'
python3 -m ceramic_restoration recover
python3 -m ceramic_restoration publish
```

`stage` 不发布快照。`recover` 会丢弃暂存编辑。`publish` 才会把已暂存操作按顺序发布。

## Flask API

启动后：

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/` | 修复记录台 UI |
| `GET` | `/api/health` | 服务信息 |
| `GET` | `/api/state` | 当前快照、配置、暂存状态与摘要 |
| `GET` | `/api/summary` | 已发布摘要 |
| `GET` | `/api/holes` | 有序孔洞边界 |
| `GET` | `/api/patch-candidates` | 对称候选清单、源区域、变换和面积 |
| `GET` | `/api/stitch-report` | 逐边缝合法线报告 |
| `GET` | `/api/displacement` | 逐区域来源、操作顺序和位移统计 |
| `GET` | `/api/diagnostics` | 连续性诊断与报告冲突 |
| `GET` | `/api/renders` | 渲染记录 |
| `GET` | `/api/history` | 重算历史 |
| `POST` | `/api/stage` | 暂存编辑 |
| `POST` | `/api/publish` | 发布暂存编辑或指定 changes |
| `POST` | `/api/recompute` | 局部重算并发布 |
| `POST` | `/api/recover` | 恢复最后一次已发布状态 |
| `POST` | `/api/full-recompute` | 全量重算并发布 |
| `GET` | `/api/verify` | 运行验收核对 |
| `GET` | `/api/artifact/<path>` | 获取快照内文件 |

## 验收项

`ceramic_restoration verify` 会执行并返回逐项结果：

- 孔洞有序边界与 `truth.json` 一致。
- 缝合后网格水密，逐边法线夹角不超过阈值。
- 诊断接缝夹角与缝合报告在重叠边逐项一致，冲突单独列出。
- 多分辨率位移贴图网格中心采样与原始数组一致。
- 每个视角的渲染文件、深度、法线和 SHA-256 有效；边界法线与重算结果一致。
- SQLite 记录数量、来源顺序、分辨率与摘要逐项对应。
- 归档文件 SHA-256 与数据库清单一致。
- 恢复后的补片来源、参数和操作顺序与发布前逐条一致。
- 现场执行一次局部重算，并与全量参考逐顶点比较。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试使用临时目录和 `128 × 128` 渲染，覆盖生成真值、边界提取、水密缝合、报告一致性、局部重算、恢复隔离和全部验收项。
