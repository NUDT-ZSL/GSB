# 彩绘玻璃整窗透射预览组件

本机可集成的 Python 3 组件，只依赖 NumPy 与标准库（SQLite 直接使用
`sqlite3`，无需外部数据库服务）。组件从色片多边形与光谱采样出发，完成
拼接拓扑重建、光谱加权积分着色、视点深度合成、可见性判定、铅条补偿
核算与异常色片标定。

## 运行

```bash
python3 -m pip install -r requirements.txt
python3 run_example.py
python3 -m unittest discover -s tests -v
```

示例在 `output/` 下按轮次输出：

- `stainedglass.db`：轮次参数、面积/亮度账目、视点摘要、冲突、可见性与复核清单；
- `<round>/<view>_diagnostics.npz`：像素亮度、RGB、色片归属、可见层、命中层序列、偏差热力；
- `<round>/<view>_deviation.pgm`、`<round>/<view>_owner.ppm`：无外部依赖的诊断图；
- `<round>/report.txt`、`report.json`：核验报告与结构化汇总。

同一输入重复执行，报告与诊断数组逐字节一致（示例内置哈希自检）。

## 模块组织

| 模块 | 职责 |
| --- | --- |
| `stainedglass/parser.py` | 轮廓/光谱/邻接声明解析，自交、重复编号、邻接矛盾显式报错并跳过 |
| `stainedglass/geometry.py` | 面积、自交校验、点在多边形内、栅格化、共享边检测 |
| `stainedglass/topology.py` | 拓扑图、共享缝铅条占位、叠压归属与面积明细分解 |
| `stainedglass/spectral.py` | 权重积分、Beer–Lambert 厚度衰减、Fresnel 界面损失、RGB 着色 |
| `stainedglass/render.py` | 针孔射线、层平面求交、深度排序/容差裁决、逐像素合成 |
| `stainedglass/visibility.py` | 遮蔽/部分可见判定、可见占比与前方色片序列 |
| `stainedglass/compensation.py` | 铅条宽度补偿、亮度账目、共享缝亮度跳变核验 |
| `stainedglass/audit.py` | 整窗亮度分布、待复核清单与偏差热力 |
| `stainedglass/persistence.py` | SQLite 轮次持久化与跨轮次对照 |
| `stainedglass/report.py` | 文本/JSON 报告、NPZ 与 PGM/PPM 诊断图落盘 |
| `stainedglass/pipeline.py` | 端到端编排 |
| `stainedglass/samplegen.py` | 固定种子样本（含四类异常输入与叠压/近共面情形） |

## 关键口径

- 面积：几何面积用鞋带公式；叠压/铅条核算用确定性栅格（`cell_size` 可配），
  两者同时入报告便于对照。
- 叠压：按安装层号小者优先归属，后层落在前层掩码内的单元格记为被叠压扣减，
  逐对输出 `OverlapRelation` 明细。
- 铅条：共享缝两侧各 `lead_width/2` 的材料单元格标记为铅条占位，铅条像素
  透射亮度强制为 0，不再当作满透射。
- 深度冲突：射线命中多层且实际射线深度差小于 `depth_tolerance` 时，按安装
  层号（再按编号）裁决，并写入遮挡冲突清单；侧视时后层不会整片穿透。
- 光谱：采样光谱线性插值到统一波长网格，按厚度做 Beer–Lambert 折算并扣除
  两个界面 Fresnel 反射，再用给定权重做梯形积分得到亮度与线性/sRGB 颜色。
