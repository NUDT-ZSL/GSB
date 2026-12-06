# 海岸线演变与地貌冲突复核工具

这是一个完全离线的 Python 海岸带监测工具。它从本地固定种子生成的历史岸线草图与当日观测样本中读取折点、地貌标注、潮位和波浪方向，先识别几何/数据缺口，再按固定随机种子生成岸线演变图、地貌变化图和偏移量栅格，最后输出逐岸段分级、冲突记录与可追溯复核清单。

程序同时提供命令行入口和 Tkinter 本地窗口。样本、真值和所有轮次结果都保存在当前工作目录，不访问网络，也不依赖外部数据集。

## 环境

- Python 3.10+
- NumPy
- Pillow
- Tkinter（Linux 通常由 `python3-tk` 系统包提供）

本机已可直接使用 NumPy、Pillow 与 Tkinter 时，无需额外安装。需要重新安装时：

```bash
python3 -m pip install -r requirements.txt
# Debian/Ubuntu 的窗口组件：
sudo apt-get install python3-tk
```

## 快速开始

```bash
# 1. 生成三个本地固定种子样本：normal / conflict / invalid
python3 main.py generate --out samples --seed 20261207

# 2. 运行全有效基准样本，生成 round_0001
python3 main.py run --sample samples/normal.json --rounds-dir rounds

# 3. 运行冲突/缺标样本，生成 round_0002
python3 main.py run --sample samples/conflict.json --rounds-dir rounds

# 4. 修改浪向后再运行，生成 round_0003
python3 main.py run --sample samples/normal.json --rounds-dir rounds --wave 250

# 5. 查看轮次、完整性、逐岸段报告
python3 main.py list --rounds-dir rounds
python3 main.py verify --rounds-dir rounds
python3 main.py report --rounds-dir rounds

# 6. 比较两轮同一岸段的分类与偏移依据
python3 main.py compare \
  --earlier rounds/round_0001 \
  --later rounds/round_0003 \
  --out rounds/round_0001_vs_0003_comparison.json

# 7. 本地窗口
python3 main.py gui --samples-dir samples --rounds-dir rounds
```

`python3 main.py demo` 会生成样本并依次跑基准、冲突和变更浪向三轮，适合快速验收。

## 业务实现

### 1. 折点与地貌区段

- 保留输入的原始折点和点号；不生成不存在的折点。
- 读取 `role=control` 的控制点；`role=trace` 的加密描摹点按相邻间距和转折角判定，被省略时登记为 `trace_vertex_omitted`，而不是静默删除。
- 相邻折点间距超过 `140px` 时登记 `sparse_segment`，但真实折点与岸段仍保留。
- 地貌标注按 `start_vertex` / `end_vertex` 映射到相邻岸段；未覆盖的相邻折点区段自动建立数据缺口区段并登记 `missing_morphology`。
- 地貌类别约定集合为 `tidal_flat`、`salt_marsh`、`beach`、`mudflat`。缺失或未知类别登记为 `missing_morphology` / `unknown_morphology`，不补全虚拟类别，也不进入地貌生成。

### 2. 轮廓约束与无效区段

- 以控制点为节点，用 Catmull-Rom 插值得到经过控制点的连续开放轮廓。
- 每个区段保存 `horizontal_band` 与 `vertical_band`，并据此换算沿法向的允许偏移范围。
- 同一区段内相邻折点间距为零时登记 `zero_spacing`。
- 同一区段内非相邻折点连线相交时登记 `self_intersection`。
- 几何无效区段标记 `geometry_valid=false`、禁止进入生成，并保留原始坐标供复核。

### 3. 观测条件与确定性生成

观测条件编码为条件向量：

`[潮位, 归一化潮位, 最低潮位, 最高潮位, 浪向, sin(浪向), cos(浪向), 浪能, 周期]`

浪向采用图像平面内顺时针角度，0° 指向图像右侧、90° 指向图像下方。海侧法向由岸线切线旋转得到，波浪入射角按当日浪向与当地向岸方向之差计算。

生成步骤：

1. 按区段响应通道 `response_channels` 合并潮位/波浪条件。
2. 以 `seed + 区段编号` 稳定派生局部随机数，生成岸线法向偏移潜变量。
3. 将潜变量裁剪到该区段水平/垂直允许带。
4. 解码为 RGB 岸线演变图与地貌变化图。
5. 从演变图中的专用岸线颜色读取像素，反投影回草图法向，得到实际偏移。

因此：

- 相同草图、观测和种子重复运行，图像、栅格逐像素一致。
- 只改潮位或浪向时，仅有 `response_channels` 包含该通道的岸段被更新；其他岸段像素保持不变。
- 每个轮次的 `conditions.json` 会记录变化通道和受影响岸段，`zone_masks.npz` 保存逐岸段及潮/浪影响掩膜，便于像素级审计。

### 4. 偏移与分级

岸段偏移按生成图像中的岸线像素相对草图法向投影的中位数计算。输出同时包含：

- 正负号：正值为向海侧（`seaward`），负值为向陆侧（`landward`）。
- 幅度：`offset_magnitude_px`。
- 偏离方向与幅度按固定阈值分级：

  - `stable`：`|offset| < 2.0px`
  - `accretion`：`offset >= +2.0px`
  - `slight_erosion`：`-7.0px < offset <= -2.0px`
  - `significant_erosion`：`offset <= -7.0px`

- `offset_raster.npy` 为精确 `float32` 栅格，`offset_raster.png` 为 16 位可视化栅格。
- `class_raster.npy` / `class_raster.png` 的每个区段与 `segments.json` 使用同一分类编码。
- 回读时会检查每段栅格类别和清单类别是否一致，并检查分类连通域没有单像素孤岛。
- 当日观测与样本真值一致时，逐项核对控制点编号、岸段分类和偏移量；不使用平均值掩盖超差区段。超差岸段进入 `failed_segment_ids`，分类不符岸段进入 `class_mismatch_segment_ids`。修改观测或种子后，旧真值自动标记为“不适用”，不误判新结果。

### 5. 冲突归因与复核清单

对每个生成岸段检查：

- **轮廓偏离**：局部岸线法向与当日波浪入射方向明显不符，按关键边入射角、受影响长度比例判定。
- **地貌类别不一致**：给定潮位区间、浪能与地貌类别后，生成偏移方向与预期方向相反或应为侵蚀却保持稳定。

每条冲突记录包含：

- `conflict_id`
- 岸段编号、起止折点、关键折点编号
- 归因 `cause`：`contour_deviation` 或 `morphology_class_inconsistent`
- 冲突依据：潮位、浪向、入射角、预期/实际方向与偏移
- 可复核的观测值

`review_list.json` 由冲突记录生成，按受影响岸段长度降序排序；每项通过 `conflict_id` 可回溯到冲突，且所有折点编号都经过存在性校验。

## 样本格式

样本为单文件 JSON，主要结构如下：

```json
{
  "format_version": 1,
  "sample_id": "normal",
  "seed": 20261207,
  "sketch": {
    "image_size": [640, 400],
    "points": [
      {"id": "V01", "x": 45, "y": 235, "role": "control"},
      {"id": "V02", "x": 140, "y": 205, "role": "control"}
    ],
    "annotations": [
      {
        "segment_id": "S01",
        "start_vertex": "V01",
        "end_vertex": "V02",
        "morphology": "tidal_flat",
        "horizontal_band": [-22, 22],
        "vertical_band": [-22, 22],
        "response_channels": ["tide", "wave"],
        "process_bias_px": 0.0
      }
    ]
  },
  "observations": {
    "tide_level_m": 3.0,
    "tide_range_m": [0.5, 4.2],
    "wave_direction_deg": 272.0,
    "wave_energy": 0.78,
    "wave_period_s": 8.4,
    "observed_at": "2026-12-07T09:20:00+08:00"
  },
  "truth": {
    "seed": 20261207,
    "observations": {
      "tide_level_m": 3.0,
      "tide_range_m": [0.5, 4.2],
      "wave_direction_deg": 272.0,
      "wave_energy": 0.78,
      "wave_period_s": 8.4
    },
    "control_vertex_ids": ["V01", "V02"],
    "segments": [
      {
        "segment_id": "S01",
        "offset_px": -4.224409,
        "class": "slight_erosion",
        "generated": true
      }
    ]
  }
}
```

说明：

- `annotations` 可覆盖多个折点；未覆盖的相邻折点会自动建立缺标区段。
- `response_channels` 只能包含 `tide` / `wave`。
- `process_bias_px` 是样本地貌过程的附加偏移参数，基准样本为 0；冲突样本用正值构造一个“标注为盐沼但生成方向与观测不符”的地貌类别冲突。
- `truth` 由本地生成器写入，用于验收比较；主程序生成时不会把真值用于图像解码。

## 轮次目录

每次运行写入新的 `rounds/round_XXXX/`，目录内包含：

| 文件 | 内容 |
|---|---|
| `round_meta.json` | 轮次、样本、种子、输入哈希、图像尺寸 |
| `sample_snapshot.json` | 本轮使用的完整样本快照 |
| `parsed_sketch.json` | 识别后的折点、区段、几何/数据问题 |
| `conditions.json` | 观测、条件向量、变化通道、受影响岸段 |
| `constraint_field.npz` | 连续轮廓、法向、允许偏移带、入射角 |
| `latent_field.npz` | 岸线偏移潜变量、地貌潜变量、区段掩膜 |
| `zone_masks.npz` | 区段掩膜、潮/浪影响掩膜、岸线像素掩膜 |
| `coastline_evolution.png` | 岸线演变图像 |
| `geomorphic_change.png` | 地貌变化图像 |
| `offset_raster.npy` | 精确浮点偏移量栅格 |
| `offset_raster.png` | 16 位偏移量可视化栅格 |
| `class_raster.npy` | 分类编码栅格（-1 为无数据） |
| `class_raster.png` | 分类调色板图像 |
| `segments.json` | 逐岸段偏移、方向、分级、真值核验与问题 |
| `conflicts.json` | 冲突记录与观测依据 |
| `review_list.json` | 低置信复核清单及回溯信息 |
| `quality_report.json` | 真值容差、类别一致性、连通性、回溯性 |
| `manifest.json` | 完整性清单：每个文件的 SHA-256 与大小 |

落盘采用“临时目录写入 → 提交前回读校验 → 原子重命名”的方式：

- 新轮次不会覆盖旧轮次。
- 中途失败只清理临时目录，不会留下半个正式轮次。
- `verify` 会检查 manifest、必填文件、哈希/大小、图像与栅格尺寸、栅格与清单类别、偏移一致性、冲突回溯和折点合法性。

## Tkinter 窗口

窗口提供：

- 样本选择与样本重新生成
- 潮位、浪向、浪能、周期和随机种子编辑
- 运行并整体落盘
- 上一轮/下一轮回看
- 当前轮与上一轮的同岸段分类、偏移变化比较
- 两幅生成图、逐岸段分级和复核清单展示

无图形显示环境时，GUI 入口会给出 `python3-tk` / `DISPLAY` 提示；所有核心功能仍可通过命令行使用。

## 验收命令

```bash
# 自动化测试
python3 -m unittest discover -s tests -v

# 检查冲突样本的归因与复核清单
python3 main.py run --sample samples/conflict.json --rounds-dir /tmp/coastline-demo
python3 main.py report --rounds-dir /tmp/coastline-demo

# 检查无效几何样本只生成 S01，其余区段均登记且被排除
python3 main.py run --sample samples/invalid.json --rounds-dir /tmp/coastline-invalid
python3 main.py report --rounds-dir /tmp/coastline-invalid

# 检查改动观测后同岸段的变化依据
python3 main.py run --sample samples/normal.json --rounds-dir /tmp/coastline-compare --wave 250
python3 main.py compare --rounds-dir /tmp/coastline-compare --json
```
