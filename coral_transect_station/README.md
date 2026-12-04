# 珊瑚测线样方校色与拼接核验处理台

本机可反复运行的处理台：从固定种子构造的样方序列出发，完成深度分档、最小二乘
校色、暗像素分位数基线估计、羽化融合、接缝色差/错位核验、诊断视图、测线报告，
以及基于内容哈希的局部重算（受影响结果与从零全量重算逐字节一致）。

## 安装

```bash
python -m pip install -r requirements.txt
```

## 命令行

```bash
# 1. 按固定种子生成样方、深度、白平衡、重叠区与中性板/暗卡标注
python -m coral_station.cli generate demo_project

# 2. 增量运行流水线（首次等价全量）
python -m coral_station.cli run demo_project

# 3. 忽略缓存从零全量重算
python -m coral_station.cli run demo_project --full

# 4. 诊断视图按档位/分级筛选
python -m coral_station.cli run demo_project --bin-filter 3 --grade-filter fail

# 5. 对照造数真值执行验收（在临时副本上做增量/全量对照，不污染项目）
python -m coral_station.cli verify demo_project
```

## 输入与输出

输入位于 `input/`：

- `quadrats_raw/Q##.png`：固定种子构造的样方观测图（含已知水层衰减、散射、
  白平衡、深度突变残雾与 Q10 的 4px 边缘平移）。
- `depths.csv`：深度与采集期声明档位（Q05 注入档位声明冲突，Q11 注入深度缺失）。
- `white_balance.csv`：逐样方相机白平衡乘子。
- `overlap_annotations.json`、`neutral_cards.json`、`background_regions.json`、
  `dark_regions.json`、`bin_edges.json`：重叠区、中性板、低饱和背景、暗参照区
  与分档边界。
- `generation_truth.json`：仅用于验收的造数真值（衰减、基线、理想增益、平移量）。

输出位于 `output/`：

- `quadrats_corrected/`：逐样方校正图；`transect_mosaic.png`：测线连续底图。
- `blend_weights.npz` / `blend_weights.png`：逐像素融合权重分布与可视化。
- `calibration_parameters.csv`：逐样方基线、增益（含未限幅值）、限幅通道与原因。
- `correction_check.json`：中性板收敛、饱和率、通道顺序混叠核验。
- `seam_list.csv` / `.json`：接缝样方对、重叠区坐标、通道色差、亚像素错位与分级。
- `diagnostic_overlay.png`：叠加档位摘要、接缝标记与样方对索引的诊断视图。
- `transect_report.json` / `.md`：档位汇总、超阈值缝、重拍/重校清单。
- `run_summary.json`：本次重算样方集合、相邻接缝、触发原因与未变样方清单。

## 关键方法

- 观测模型：`obs = reflectance * white_balance * attenuation + backscatter`。
- 背向散射基线：暗参照区暗像素分位数（按档池化）。
- 通道增益：中性板（已知反射率）与低饱和背景联立一元线性方程，按档最小二乘
  求解 `k = wb * attenuation`，水层增益为 `1 / (k * wb)`，再按声明上下限限幅。
- 颜色恢复：`clip(obs - baseline, 0, 1) * gain`，按声明位深饱和截断保存。
- 羽化权重：重叠区内按到边界的线性距离从 1→0 / 0→1，权重和恒为 1；
  非重叠区单一样方权重为 1，原值不被融合改动。
- 结构错位：重叠区二维条带的归一化互相关 + 峰值抛物线亚像素细化。
- 增量缓存：样方键包含原图哈希、白平衡、档位号与决定归属的相邻边界哈希；
  档位级池化估计变化时重算该档全部成员，接缝键由两端样方键与重叠标注推导。

## 验收

`python -m pytest -q` 覆盖：已知衰减/基线回收、中性板收敛与通道顺序、
深度突变缝与 4px 平移缝指向、脏数据隔离、权重归一、报告可复算，以及
白平衡改动与分档边界改动两类增量场景相对全量重算的逐像素/逐字节一致性。
