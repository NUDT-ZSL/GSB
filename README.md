# 夜间站点面光源照度与软阴影评估组件

本组件在本地以固定整数种子生成站点光照工程，按矩形 Lambertian 面光源做 Hammersley 低差异面积采样，输出逐面片直接照度、可见性权重、视角热力图、半影评值、空间格辐照度缓存，以及灯具调整后的局部更新一致性结论。

## 环境与快速运行

```bash
python3 -m pip install -r requirements.txt
python3 -m station_illumination demo --seed 20261206 --scale medium --outdir artifacts
```

`demo` 会先生成工程与参考采样，再运行完整评审。结果位于 `artifacts/audit/`。

也可分步运行：

```bash
python3 generate_project.py --seed 20261206 --scale medium --outdir artifacts
python3 run_audit.py \
  --project artifacts/station_project.json \
  --references artifacts/analytic_reference_samples.json \
  --outdir artifacts/audit \
  --light-id L0 --adjust-z -0.10 --adjust-y 0.06
```

`--scale` 可选 `small`、`medium`、`large`。同一 `seed` 与 `scale` 生成的两个工程文件逐字节一致；`project_manifest.json` 记录 SHA-256。

## 计算口径

- 直接光照：对每块面片、每个矩形面光源在光源面上用 Hammersley 序列采样，按 `L * cos(接收面) * cos(光源面) / r^2 * dA` 求和。
- 解析参照：无遮挡矩形光源采用 Lambert 多边形边积分封闭形式；参考文件另含高分辨率投影立体角可见性，用于得到部分遮挡参考照度。
- 软阴影可见性：分为 `fully_visible`、`fully_occluded`、`partially_occluded`；部分遮挡权重为可见投影辐照度占比，即遮挡后照度与无遮挡照度之比。
- 采样误差：对无遮挡部分与封闭形式结果比较；对部分遮挡面片比较全采样与半采样可见性、照度差。掠射或部分遮挡面片标记 `flagged`。
- 半影宽度：固定使用立柱中心所在地面行上、可见性落在 `[0.02, 0.95]` 的连续格带最大 x 跨度，再对光源尺度与立柱取规定聚合值。具体口径写入工程的 `analysis_config.penumbra`。
- 热力图：从骑行者眼位以针孔射线与地面求交，再用双线性地面照度生成观察平面图；低于上车阈值的连通区段输出等值边界像素边、世界坐标包围盒、归因类别与证据。
- 缓存：按三维空间格键 `cx|cy|cz` 保存稀疏探针，条目记录中心、法线、依赖光源/遮挡体、可见性、直接照度与间接漫反射近似。未命中像素用最近 4 个缓存探针的逆平方距离加权重建，不留空值。
- 局部更新：灯具中心变化时不改动缓存回收站锚点，按缓存条目记录的光源依赖推导失效单元；仅重算失效探针与使用这些探针的视点查询，其余条目逐字段复用。

## 输出文件

- `station_project.json`：站台地面/棚顶面片网格、立柱、面光源、骑行者视点、配置。
- `analytic_reference_samples.json`：解析/高分辨率参考点及期望照度、可见性权重。
- `audit/direct_illuminance.json`：逐面片照度初值、可见性权重、完全遮挡清单、采样误差估计。
- `audit/reference_comparison.json`：参考点逐点直接照度与可见性偏差。
- `audit/penumbra_assessment.json`：不同面光源尺度下的半影宽度、面积、逐立柱评值和趋势。
- `audit/heatmaps.json`：逐视点照度矩阵、阈值掩膜、等值边界、不足区段与归因依据。
- `audit/irradiance_cache.json`：缓存条目、依赖标识、逐视点近似结果、命中/回退计数及误差分布。
- `audit/local_update_consistency.json`：失效单元、实际变化单元、受影响视点、最大偏差及局部/全量一致性。
- `audit/recommendations.json`：绑定不足区段、归因类别和受影响视点范围的灯具调整建议，以及上车区覆盖结论。
- `audit/audit_summary.json`：验收检查项、关键指标与总体结论。

## 自检

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖工程字节稳定性、解析参考偏差、缓存回退、局部更新单元集合一致性、未受影响视点逐像素复用和三类热力图归因。
