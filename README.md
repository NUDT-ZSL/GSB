# 服装网格 UV 展开与纹理接缝核验

本工作区提供一个完全本地、可复现的三维服装网格处理程序：读取版型网格，按接缝切分，执行最小二乘保角映射（LSCM），统计逐面片拉伸/角度畸变，优化接缝，重新展开并把面料纹理采样回接缝两侧，最后以带网格指纹的本地记录持久化结果。

## 环境

```bash
python -m pip install -r requirements.txt
python -m pip install -r requirements-dev.txt
```

运行测试：

```bash
pytest -q
```

## 快速开始

无参数运行会生成三类固定种子样本、完成完整流程，并在 `artifacts/demo` 写入报告与记录：

```bash
python main.py
```

显式运行演示或单项命令：

```bash
python main.py demo --seed 20261205 --output-dir out
python main.py generate --seed 20261205 --output out/samples
python main.py analyze --mesh out/samples/cylinder.mesh.json
python main.py unwrap --mesh out/samples/cylinder.mesh.json --optimize
python main.py run \
  --mesh out/samples/cylinder.mesh.json \
  --texture out/samples/cylinder.texture.png \
  --output out/cylinder.report.json \
  --store out/records --record-id cylinder
python main.py compare \
  --store out/records --mesh out/samples/cylinder.mesh.json \
  --id-a cylinder-initial --id-b cylinder-optimized
```

也可使用模块入口 `python -m garment_uv ...`。

## 网格文件

JSON 版型网格的字段：

```json
{
  "vertices": [[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]],
  "faces": [[0, 1, 2], [0, 1, 3]],
  "seams": [[0, 1]],
  "required_seams": [[0, 1]],
  "candidate_seams": [[0, 1], [1, 2]],
  "constraints": {
    "boundary_strategy": "two_farthest",
    "max_area_distortion": 0.25,
    "max_angle_distortion": 0.035,
    "angle_weight": 1.0,
    "seam_weight": 0.18,
    "optimization_iterations": 12,
    "texture_difference_threshold": 24,
    "texture_samples_per_seam": 11,
    "texture_wrap": "clamp",
    "per_component": {
      "0": {"fixed_vertices": [3, 7]}
    }
  }
}
```

`seams` 是初始切割边；`required_seams` 是优化时不可删除的必需接缝；`candidate_seams` 是允许做单边局部替换的候选集合。边界钉点策略支持 `two_farthest`、`first_two`、`longest_edge`，也可在 `per_component` 中为某块指定两个边界顶点。`max_angle_distortion` 使用弧度。

同时支持简单 OBJ 三角网格读取；OBJ 不携带接缝信息。

## 输出与业务码

完整流程报告包含：

- 初始切分后每块面片集合、边界环、切割环与欧拉示性数；
- 初始 LSCM UV、分块面积归一系数、UV 顶点（自接缝处已拆成楔形顶点）；
- 逐面片面积比、对数面积畸变、最大/平均三角内角偏差、面积加权整体误差；
- 超出角度/面积上限的面片及三维质心；
- 接缝优化逐轮目标、接缝长度、被增删的边；
- 最终 UV、最终接缝与分块拓扑状态；
- 接缝两侧锯齿采样像素差、超阈值边以及 `uv_flip` / `sample_out_of_bounds` 原因分类。

稳定业务码：

| 业务码 | 含义 |
| --- | --- |
| `E_INDEX` | 顶点/面/接缝索引越界或坐标非法 |
| `E_MANIFOLD` | 存在被三个及以上面共享的非流形边 |
| `E_DEGENERATE` | 重复顶点或零面积三角面 |
| `E_SEAM` | 接缝不是网格中的合法边 |
| `E_TOPOLOGY` | 切后分块不是可展开圆盘；不返回该块伪 UV |
| `E_VERSION` | 记录版本或网格指纹不匹配 |
| `E_TEXTURE` | 纹理无法读取或格式非法 |

解析失败时异常对象的 `partial` 保留已经解析的顶点/面副本，输入数组不会被修改。

## 算法要点

1. 校验后按非切割共享边做面片连通分块；自接缝在同一分块内时，用切后角点并查集生成独立 UV 楔形顶点。
2. 每个圆盘分块固定两个边界钉点，组装 Cauchy-Riemann 最小二乘系统并用稀疏 `lsqr` 求解。
3. 每块先缩放到 `UV 面积 = 三维面积`，再用统一全局比例做确定性 shelf 图集排布，因此各块纹理密度一致。
4. 统计用面积畸变为 `log(UV面积/(三维面积 * 全局UV比例²))`，即剔除图集统一缩放后的真实纹理拉伸；报告同时给出最终 UV 的原始面积比 `area_ratio_final_uv`。角度畸变取三角三个内角绝对偏差的最大值，整体统计按三维面片面积加权。
5. 优化目标为 `angle_weight * 面积加权角度误差 + seam_weight * 归一化接缝长度`。每轮评估候选边的单边增删，只接受严格降低目标的替换，必需接缝永不删除；拓扑不可行试验被跳过。
6. 纹理会按逐面片 UV 映射到三维采样点；接缝两侧按相同参数位置、交错内缩量取样，报告像素最大/平均差及原因。

## 内置样本

`generate_sample()` 产出 `cylinder`、`sphere`、`plates`：

- 圆柱：可等距展开成矩形，解析角度畸变为 0；初始故意多切一条经线，用于验证接缝优化；
- 两片相连平板：平面可等距展开，解析角度畸变为 0；初始中心缝可被优化完全移除；
- 球面：带经线切口保证拓扑可展开，但曲面本身无法全局等距平面化，用于高畸变与超限面片定位。

同一随机种子会生成逐字节一致的网格 JSON、纹理 PNG 和清单。纹理内容不是按 UV 岛预对齐的无缝图样，因此正常纹理图案差异会分类为 `texture_content_difference`，而不是误报成 UV 翻转或越界。

## Python API

```python
from garment_uv import (
    generate_sample, run_pipeline, RecordStore, optimize_seams,
)

sample = generate_sample("cylinder", seed=20261205)
report = run_pipeline(sample.mesh, sample.texture)
optimization = optimize_seams(sample.mesh)

store = RecordStore("out/records")
store.save("optimized", sample.mesh, optimization, texture_digest=sample.texture_digest())
record = store.load("optimized", mesh=sample.mesh)
```
