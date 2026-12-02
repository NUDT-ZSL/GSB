# 触觉地图亚像素边缘定位处理台

面向视障读者触觉图制作的本地处理台：从固定种子生成的地图区域灰度图出发，
完成 像素级边缘提取 → 亚像素定位 → 直线/圆弧基元拟合 → 真值偏差核验 →
触觉点阵预览 的全流程，并支持参数/局部补丁变更后的增量重算与逐点一致性比对。

## 环境

- Linux（WSL Ubuntu）+ Python 3.10+
- 依赖：`numpy`、`Pillow`（`pip install numpy pillow`）
- 全部样本由生成器按固定种子本地产出，不依赖外部数据与网络

## 快速开始

```bash
# 1. 生成样本（多分辨率，含真值多边形与配套配置）
python3 main.py generate --config configs/default.json \
    --outdir out/data --resolutions 256x256 192x192

# 2. 全量流水线：校验 -> 边缘 -> 亚像素 -> 基元 -> 偏差 -> 预览
python3 main.py run --config out/data/config_256x256.json \
    --image out/data/map_256x256.png --gt out/data/gt_256x256.json \
    --outdir out/run1

# 3. 增量重算：局部补丁 / 参数变更后与全量重算逐点比对
python3 main.py incremental --config out/data/config_256x256.json \
    --image out/data/map_256x256.png --gt out/data/gt_256x256.json \
    --cache-dir out/run1/cache --outdir out/inc1 \
    --patch 60,60,24,24,255
python3 main.py incremental ... --set residual_threshold=0.5

# 4. 低置信场景：注入模糊与椒盐噪声
python3 main.py generate --config configs/default.json \
    --outdir out/degraded --resolution 256x256 \
    --blur 1.2 --salt-pepper 150,150,80,80,0.15

# 5. 一键验收
bash run_acceptance.sh
```

## 测试

```bash
python3 tests/test_core.py   # 受控单元测试：亚像素精度/对侧偏移/圆弧拟合/确定性/增量一致性
```

## 错误码

- `E_DECODE <文件名>`：图像损坏/无法解码，写 stderr，exit 2
- `E_PARA <字段名>`：参数越界或与图像/真值不一致，写 stderr，exit 3
- `E_CACHE`：增量重算缺少基线缓存（需先 `run`），exit 4

## 输出物

| 文件 | 内容 |
| --- | --- |
| `diagnostic.png` | 亚像素点/拟合基元/真值多边形叠加图，红=超差区段，黄=低置信基元 |
| `braille.png` | 置信度达标轮廓的触觉点阵预览 |
| `deviation_report.json` | 法向偏差中位数/上分位数/最大值 + 超差区域清单 |
| `primitives.json` | 基元几何参数、残差 RMS、置信度与低置信原因 |
| `edges_report.json` | 候选点统计与弱边缘连通关系 |
| `braille_stats.json` | 点阵凸点数与真值边界覆盖率 |
| `incremental_report.json` | 受影响区统计与逐点一致性结论 |

## 模块结构

- `tmap/generator.py` — 确定性样本生成器（矩形建筑/圆弧道路/细线道路/噪声斑点，支持模糊与椒盐注入）
- `tmap/edges.py` — 高斯平滑、中心差分梯度、非极大值抑制、双阈值滞后连接
- `tmap/subpixel.py` — 沿梯度方向二次拟合的亚像素细化（偏移钳制在半像素内）
- `tmap/primitives.py` — 链组织/切分/吸收与直线、圆弧最小二乘拟合、置信度评估
- `tmap/deviation.py` — 真值多边形投影、法向偏差统计与超差区段定位
- `tmap/incremental.py` — 受影响区计算（含滞后传播扩张）、局部重算、逐点比对
- `tmap/preview.py` — 诊断叠加图与触觉点阵预览
- `tmap/pipeline.py` — 流水线编排、输入校验、结果缓存
