# GemTrace 使用指南

面向“多焦面切割宝石镶口方案评估”的本地确定性路径追踪内核。全程只依赖
Python 3 + NumPy（PNG 视图可选 matplotlib；SVG 视图零额外依赖），不访问网络。

## 一键运行

```bash
./setup_env.sh        # 校验/安装 NumPy（matplotlib 可选，用于 PNG 仪表盘）
./run.sh              # 生成样本 -> 主追踪 -> 局部更新 -> 双次回放 -> 全量验收
```

`run.sh` 等价于：

```bash
python3 -m gemtrace.cli all --data data --out out
```

也可以分步执行：

```bash
python3 -m gemtrace.cli generate --data data            # 固定种子生成样本与解析真值
python3 -m gemtrace.cli run      --data data --out out  # 单次完整追踪+间隙+视图
python3 -m gemtrace.cli local    --data data --out out  # 单切面局部 vs 全量重算
python3 -m gemtrace.cli replay    --data data --out out  # 两次完整回放并逐字节比对
python3 -m gemtrace.cli verify   --data data --out out  # 10 项独立验收检查
python3 -m gemtrace.cli validate --mesh tests/bad_mesh.json   # E_GEOM 业务码演示
```

## 输入样本（`data/`，由固定整数种子 `20261206` 生成）

- `params.json`：种子、单位约定、MC 采样数（192×192=36864）、容差、间隙扫描、局部更新参数。
- `gem_mesh.json`：120 个三角形切面的多焦面宝石（台面/冠星/冠腰/腰棱/亭主/亭尖），
  每切面独立顶点（三角形汤），稳定编号 `F0001..F0120`，含绕向外法线。
- `setting.json`：环形金属座（内径=5.0+名义间隙 0.22 mm）+ 6 个金属爪的三角网格与盒参数。
- `materials.json`：空气/宝石（IOR 1.762，归一化吸收 κ=0.016）/18K 金（复折射率、不透明）。
- `scene.json`：固定入射方向 `L=(0.55,0.15,-0.82)` 归一化、相机与镜头、5 条规范光线。
- `truth.json`：独立真值——指定入射方向的斯涅尔折射方向、临界角判定清单、
  26 个 TIR 逃逸面、160×160 确定性极坐标分层积分的逐切面辐照度与热点。
- `gap_fixture_w1.json` / `gap_fixture_w2.json`：人工构造的两组间隙宽度
  （0.12 / 0.40 mm）遮挡夹具；`gap_fixture_truth.json` 为三维板区间手工推导结果。

## 输出（`out/`）

- `out/run/reports/irradiance.json` / `.csv`：逐切面出射功率、辐照度、功率占比、质心/法线与集中度统计。
- `out/run/reports/hotspots.json` / `.csv`：焦散热点 `H01..H08` 的位置、强度、所属切面。
- `out/run/reports/ray_paths.json` / `ray_intersections.csv`：每条规范光线按序的交点切面、
  入射/出射方向、入射角/临界角、TIR 标记、Fresnel/吸收权重。
- `out/run/reports/escape_faces.json`：内核 TIR 逃逸面清单、逐光线逃逸面、TIR/逸出事件与判定依据。
- `out/run/reports/gap_leak.json` / `gap_cells.csv` / `gap_width_curve.csv`：
  72×28 间隙格点可见性/漏光强度、宽度-漏光对应曲线（7 个宽度）、夹具比对结果。
- `out/run/reports/fixture_gap_fixture_w1_result.json`、`..._w2_result.json`：
  内核遮挡射线结果与手工板区间推导的逐格比对。
- `out/run/reports/local_update.json` + `out/local/reports/local_compare.npz`：
  单切面 `F0115` 平移+旋转 1.5° 后的受影响路径/切面/下游集合、增量与全量逐切面比对、
  一致性结论与首个不一致切面。
- `out/replay_check.json`：两次回放 `replay_a/`、`replay_b/` 下 16 个报告文件的 SHA-256 与逐字节一致性。
- `out/verify_report.json` / `verify_report.txt`：R1–R8 共 10 项检查的通过情况与证据。
- `out/run/views/diagnostic_view.svg`（含 `data-*` 编号/强度属性）与 `diagnostic_view.png`
  （3D 叠加 + 间隙方位-高度热图 + Top15 切面辐照度条形图）。
- `out/run/reports/diagnosis.json` / `summary.txt`：面向设计师的主因判断与修改建议。

## 验收判据（`out/verify_report.json`）

| 检查 | 独立依据 | 通过阈值（本次实测） |
| --- | --- | --- |
| R1 几何/E_GEOM | 退化面积、法线点积、索引范围 | 坏网格 3 个面片全部带编号并以 `E_GEOM` 拒绝，CLI 退出码 4 |
| R2 折射方向 | `truth.json` 角-切向 Snell + `verify` 内联第三实现 | 最大方向偏差 ≤1e-7（实测 ~0 / 4.6e-13） |
| R3 逃逸面集合 | 临界角 `θc=asin(n_air/n_gem)` 独立判定 | 26=26 集合相等，差异项为空，角度标志一致 |
| R4 辐照度/热点 | 160×160 确定性积分真值 | 强切面(E≥1e-2)相对误差 ≤5%（实测 ≤1.8%）；中频 ≤8%（实测 ≤3.8%）；暗切面绝对 ≤5e-5；热点位置 ≤0.25 mm（实测 ≤0.009） |
| R5 间隙漏光 | 手工三维板区间推导 | 两组夹具逐格可见性/阻挡体完全一致；宽度曲线单调 |
| R6 局部更新 | 全量重算 + 负向对照 | 增量 vs 全量最大功率差 3.0e-4 ≤ 2e-3，`consistent=true`、首个不一致为 null；篡改对照正确报 `F0004` |
| R7 回放 | 两次完整运行报告 SHA-256 | 16/16 文件逐字节一致；AST 扫描无 `random`/`np.random` |
| R8 视图 | SVG `data-*` 与报告交叉解析 | 120 切面、8 热点、2016 间隙格点编号与强度一致（相对误差 ≤4e-10），PNG 非空 |

`./run.sh` 成功时退出码为 0；任一验收失败时 `gemtrace.cli all` 与 `verify` 返回非零。
