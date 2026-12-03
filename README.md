# 离线纬编布面卷检组件

本组件面向验布机下机卷检：读取逐卷灰度布面图像和米标记录，估计卷内正常线圈纹理基准，以正常纹理字典的重建残差定位断经、破洞和油污，输出像素级异常掩码、按米标排序的复检清单、残差热图摘要和处理参数快照。运行过程只依赖 Python 与 NumPy，图像和 JSON 读写均为本地离线实现。

## 环境准备

```bash
python3 -m pip install -r requirements.txt
```

要求 Python 3.10+、NumPy 1.24+。本工作区已生成样本和结果，可直接重复运行。

## 快速开始

```bash
# 1. 生成固定种子样本（图像、真值掩码、米标记录）
python3 generate_samples.py --config config/generate.json --output data/rolls

# 2. 处理单卷或父目录中的多卷，并做同进程重复一致性核对
python3 analyze.py \
  --roll-dir data/rolls \
  --config config/analysis.json \
  --output results \
  --repeat-check

# 3. 按卷号和米标回查配置与区域
python3 -m gsb.cli lookup \
  --result-dir results \
  --roll-id roll_001 \
  --meter 3.0

# 4. 验收测试
python3 -m unittest discover -s tests -v
```

`python3 -m gsb.cli analyze ...`、`python3 -m gsb --roll-dir ...` 与根目录 `analyze.py` 等价。

## 输入格式

单卷目录示例：

```text
data/rolls/roll_001/
  roll.json              # 卷号与图像/米标/真值文件索引
  fabric.npy             # HxW 灰度数组；仅此图像参与检测
  meters.json            # start_meter、pixels_per_meter、米标刻线
  truth_mask.npy         # 独立真值类别掩码，只在检测完成后评估
  truth_metadata.json    # 疵点位置、类别、米标区间
  fabric.png             # 可视化预览，不参与计算
```

`meters.json` 的最少字段为：

```json
{"start_meter": 0.0, "pixels_per_meter": 75.0}
```

卷长不足一个分块时会以边缘复制补齐；处理结果仍裁剪回原图尺寸。

## 算法流程

1. 按 `block.height/block.width` 沿卷长和幅宽分块，统计块均值、对比度、x/y 方向梯度能量。
2. 对沿幅宽方向的块均值做鲁棒多项式拟合，除法扣除光照渐变；输出逐块基线、光照残差和归一化纹理特征，并将残差超阈值块标记为光照异常块。
3. 以全块中位纹理为初始模板，按残差分布自适应剔除疑似疵点块，再以正常块构建低秩重建字典。重建残差分数超过配置阈值即为候选异常块。
4. 候选块按四邻域连通；用结构张量估计线圈纹理主方向，对主方向相邻且物理间距受限的区域做边界合并。
5. 按面积、长宽比、平均残差过滤明显纹理起伏；细长区域只有在残差足够强时才保留，避免漏掉暗侧断经。
6. 以区域平均残差强度和面积计算置信度，分为 `确认`、`可疑`、`忽略`；复检清单只列出前两类，并严格按米标排序。
7. 在候选块内再以逐像素重建残差细化掩码；细长区域采用块内中位数 + MAD 的自适应阈值，降低暗侧边缘带的整块误报。
8. 检测完成后才读取内嵌真值，计算区域召回率、断经召回率、像素 IoU 和幅宽两侧边缘带误报占比。

## 输出

每卷结果位于 `results/<roll_id>/`：

```text
anomaly_mask.npy / anomaly_mask.png       # 非忽略区域的像素级异常掩码
candidate_block_mask.npy                  # 候选块（检测阶段结果）
block_baseline.npy / block_baseline.png   # 逐块光照基线
normalized_texture_features.npy           # 块级归一化纹理特征
normalized_contrast.npy                   # 归一化对比度
normalized_gradient_energy.npy            # 归一化 x/y 方向梯度能量
illumination_residual.npy                 # 块均值与光照多项式残差
illumination_anomaly_block_mask.npy       # 光照异常块
residual_heatmap.npy / .png               # 重建残差热图
residual_heatmap_summary.json             # 热图分位数、阈值与候选块统计
regions.json                              # 区域、复检清单、分级与丢弃原因
parameter_snapshot.json                   # 分块、光照阶数、阈值、字典、米标回查
metrics.json / validation.json            # 真值召回、IoU、边缘误报
```

`results/index.json` 汇总所有卷，并提供 `lookup`：

```json
{
  "lookup": {
    "roll_001": [
      {"region_id": "R001", "meter_start": 1.92, "meter_end": 3.84, "grade": "确认"}
    ]
  }
}
```

## 错误码

| 码 | 场景 | 退出码 |
| --- | --- | ---: |
| `E_CONF` | 配置路径缺失、JSON 非法、必需字段缺失或类型错误 | 2 |
| `E_PARA` | 参数越界、分块大于图像、字典块数/秩不足 | 2 |
| `E_EMPTY` | 候选异常块为空，`detail` 中包含卷号 | 3 |
| `E_RUN` | 输入卷、米标记录或复跑一致性异常 | 1 |

命令行错误输出为单行 JSON，例如：

```json
{"code": "E_CONF", "field": "block.height", "detail": "缺少必需配置字段", "status": "error"}
```

## 当前样本验收结果

`config/generate.json` 使用固定种子生成两卷、每卷 3 个已知疵点。当前 `results/` 的结果为：

- `roll_001`：3/3 疵点召回，断经召回 100%，整体 IoU 46.49%，边缘带误报占整幅 0.1490%。
- `roll_002`：3/3 疵点召回，断经召回 100%，整体 IoU 46.23%，边缘带误报占整幅 0.0000%。
- 两卷分级均为 `确认 2、可疑 1、忽略 0`；`--repeat-check` 核对掩码、分级和复检清单一致。
- 自动化测试同时验证相同种子生成文件逐字节一致、真值不参与检测、参数快照与米标回查、三种错误码。
