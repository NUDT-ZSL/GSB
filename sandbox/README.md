# 确定性地形沙盘连通拓扑处理台

本机可反复运行的沙盘栅格处理流水线，仅依赖 NumPy 与 Pillow，样本由固定种子
生成，无需任何外部数据。

## 环境准备（WSL Ubuntu）

```bash
sudo apt-get update && sudo apt-get install -y python3 python3-pip
python3 -m pip install --user numpy pillow
```

## 运行

```bash
python3 run_demo.py
python3 -m unittest discover -s tests -v
```

`run_demo.py` 会把快照与 JSON 报告写入 `outputs/`：

- `outputs/full/`：全量处理的修复前/后四类快照（底图、拼接缝、分量、修复区）与 `report.json`
- `outputs/incremental_revised/`：控制点修订后局部重算的快照
- `outputs/incremental_consistency.json`：局部重算与全量重算的一致性核验

## 模块结构

| 模块 | 职责（对应业务要求） |
| --- | --- |
| `sandbox/generator.py` | 固定种子生成高程/四类地物/控制点/拉伸系数，内嵌关键区域真值与伪连接、断裂（要求 1） |
| `sandbox/rectification.py` | 控制点最小二乘仿射解算、分块重采样拼接、残差与拼接缝记录（要求 2） |
| `sandbox/graph.py` | 4-连通分量标注、面积/外接框/邻接关系、跨缝分量对标注（要求 3） |
| `sandbox/detection.py` | 基于高程连续性与类别相容规则识别伪连接/断裂并与注入真值匹配（要求 4） |
| `sandbox/repair.py` | 伪连接最小代价割（最大流）、断裂最小代价补（Dijkstra），记录代价与像素数（要求 5） |
| `sandbox/verify.py` | 以关键区域真值核验分量完整性、伪连接断开并输出超限区段（要求 6） |
| `sandbox/pipeline.py` | 全量/局部重算编排与一致性比较（要求 7） |
| `sandbox/visualize.py` | Pillow 诊断视图与修复前后快照持久化（要求 8） |

## 验收口径

- 控制点残差最大值不超过 `CP_RESIDUAL_TOL`（0.6 像素）。
- 人工注入的 1 个伪连接与 1 个断裂命中率 100%、无误报。
- 修复后关键水系/道路分量不被切断，跨缝道路-水系伪连接断开。
- 控制点修订后局部重算与全量重算在分量表、邻接表、类别栅格上完全一致。
