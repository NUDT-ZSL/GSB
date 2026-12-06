# 复合材料铺层检测内核

本机可反复运行的复合材料曲面/铺层检查内核。输入是按固定种子生成的 Bezier 构件曲面、铺层边界、五层展平位移图样、损伤标记以及相机/光照配置；输出自适应三角网格、逐层位移与色带、损伤层位清单、弦高报告、SQLite 检查点和多视角核验图。

## 快速运行

```bash
# WSL Ubuntu：安装 NumPy、Matplotlib 与 Pillow（Matplotlib 的图像后端依赖）
bash setup_env.sh

# 重新生成固定种子样本与编辑场景
python generate_sample.py

# 完整运行：解析、细分、位移、损伤、弦高、SQLite、局部增量、3 个相机视图
python main.py run

# 独立验收：从样本真值重新计算 31 项检查
python run_acceptance.py
```

一键执行：

```bash
bash run_demo.sh
```

也可直接运行已验证的系统 Python：`python main.py run`。当前环境为 Python 3.14.4、NumPy 2.5.5、Matplotlib 3.11.2、SQLite 3.46.1。

## 目录约定

```text
assets/
  sample_config.json          # 固定种子曲面/层栈/容差/相机配置
  boundaries_seed.json        # 五条有效边界参数折线
samples/
  composite/
    config.json               # 样本主配置与嵌入真值索引
    boundaries.json           # 有效 B01-B05 + 拒绝 B06-B08
    damage_markers.json       # 损伤标记及其层/面/曲率/跳变真值
    surface_truth.npz         # 33×21 规则采样曲面、法线与主曲率真值
    patterns.npz              # 129×81 五层展平位移图样真值
    manifest.json             # 文件 SHA-256 与样本目录指纹
  edits/                      # 三类局部编辑场景
artifacts/
  run/                        # 默认流水线输出
  verify/                     # 独立验收报告
```

## 算法要点

1. **曲面与边界**：5×5 张量 Bezier 曲面给出解析位置、法线与主曲率。边界在参数域检查首尾闭合与非相邻线段自交；B06/B08 返回 `E_BOUNDARY_NOT_CLOSED`，B07 返回 `E_BOUNDARY_SELF_INTERSECTION`。
2. **自适应细分**：每个 8×5 宏单元取 3×3 曲率采样最大值和 5×5 边界参数距离最小值；级别阈值来自 `boundary_distance_levels`。边界穿过的单元提升到最高级，并保证不粗于相邻单元。细分后逐面 10 点重心采样弦高，超出 0.02 mm 时按单元闭合重分。
3. **铺层位移**：UV 先按仿射展平映射到毫米坐标，再在 129×81 图样网格上做双线性采样；顶点沿基础曲面解析法线偏移 `nominal + pattern`。相邻层图样差大于 0.12 mm 时写入跳变点，跳变按绝对量降序编号。
4. **损伤检查**：世界点投影到最近细分三角面，计算重心坐标、投影距离与局部曲率；按投影点的法向坐标与各层预测法向偏移选择最近层，残差超过 0.48 mm 或超出层栈时单独报为未归属。
5. **弦高**：每个最终面用 66 个重心采样点比较真实曲面点与三角平面点，输出逐面误差、逐级统计和违规面；所有自适应面必须满足配置容差。
6. **检查点**：`sqlite3` 单事务写入版本、逐面级别、弦高、五层数组、跳变与损伤。提交后重开数据库恢复全部数组；另做一次模拟中断回滚，未提交版本/批次不可见。
7. **局部重算**：图样编辑只更新受影响块和下游层；损伤编辑只重算投影与半径内跳变；边界编辑重建级别变化块及依赖块。每条编辑都与同输入的全量重算逐顶点比较，输出首个不一致顶点与受影响面集合。
8. **核验图**：三组样本相机视角叠加五层位移色带、对应层边界线、损伤点和投影点；参数域图同时展示每层边界落在对应色带上。

## 主要输出

- `artifacts/run/regular_sampling_grid.csv`
- `artifacts/run/boundary_curves.json` / `boundary_curve_samples.csv`
- `artifacts/run/face_levels.csv`
- `artifacts/run/subdivided_mesh.npz` / `base_surface_mesh.obj` / `deformed_L03_mesh.obj`
- `artifacts/run/layer_displacements.csv` / `layer_displacement_summary.json`
- `artifacts/run/jump_points.csv`
- `artifacts/run/face_chord_errors.csv` / `chord_error_report.json`
- `artifacts/run/damage_findings.json` / `damage_findings.csv` / `unassigned_damage_markers.json`
- `artifacts/run/composite_checkpoint.db` / `checkpoint_report.json` / `restored_checkpoint_arrays.npz`
- `artifacts/run/incremental/incremental_report.json`
- `artifacts/run/verification_cam-01.png` 至 `verification_cam-03.png`、`parameter_layer_bands.png`
- `artifacts/run/pipeline_summary.json`

独立验收结果位于 `artifacts/verify/acceptance_report.json` 与 `.md`。脚本会核对样本清单哈希、解析曲面/曲率、边界拒绝码、自适应级别与面数、图样双线性真值、法向偏移、跳变完整性、损伤层/面归属、密集弦高、SQLite 恢复、局部/全量一致性和图像可解码性。
