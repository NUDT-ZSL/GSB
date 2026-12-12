# 海岸岸段运镜延展与年度复核内核

本仓库提供一套可在 Linux/WSL 单机离线运行的确定性内核：读取单幅岸段观察图像、拍摄视点与画幅参数、文本运镜描述、岸线控制点和延展区真值草图，输出连续帧、逐帧位姿与延展范围、逐帧控制点依据、接缝与跨帧一致性结论、低置信退回帧清单，以及按岸段和年度归集的 SQLite/JSON 账目。

核心做法是**整段序列只建立一张世界坐标岸线与一张延展世界画布**。每一帧都是同一画布按相机轨迹裁出的视图，因此岸线、海侧、陆侧植被和硬质护岸不会在帧与帧之间互相漂移或互换；接缝只在世界画布的原始航片边界处修正一次，而不是逐帧各自猜测。

## 快速开始

```bash
# 1. 生成确定性的多年度演示输入
python3 run.py demo \
  --path /data/coast/input/batch.json \
  --sequences 6 --width 1024 --height 768 --frames 90

# 2. 生成帧序列与账目
python3 run.py generate \
  --input /data/coast/input/batch.json \
  --out /data/coast/out

# 3. 独立复算接缝、跨帧、位姿、退回帧和归集指标
python3 run.py verify \
  --input /data/coast/input/batch.json \
  --out /data/coast/out \
  --report /data/coast/out/verify.json
```

也可以使用模块入口：

```bash
python3 -m coastmotion generate --input batch.json --out out
python3 -m coastmotion verify --input batch.json --out out
```

## 输入格式

`--input` 可以是一个批处理 JSON、单序列 JSON、包含 `batch.json`/`manifest.json` 的目录，或一叠带同名 sidecar 的岸段图像。

批处理 JSON 示例：

```json
{
  "schema_version": "coastmotion-batch/1.0",
  "sequences": [
    {
      "sequence_id": "SEG-01-2024",
      "segment_id": "SEG-01",
      "year": 2024,
      "image": "images/SEG-01-2024.png",
      "camera": {
        "width_px": 2048,
        "height_px": 1536,
        "focal_px": 1100.0,
        "gsd_m_per_px": 0.18,
        "sea_side": "top",
        "position": [121.31, 31.18, 220.0]
      },
      "motion": {
        "text": "镜头向右平移 120 像素，轻微上仰 2 度，共 90 帧，30 fps。",
        "direction": "right",
        "translation_px": 120,
        "frames": 90,
        "fps": 30,
        "pitch_start_deg": 0,
        "pitch_end_deg": 2
      },
      "shoreline_control_points": [
        {"id": "S01", "x": 8, "y": 642},
        {"id": "S02", "x": 260, "y": 648},
        {"id": "S03", "x": 520, "y": 632},
        {"id": "S04", "x": 780, "y": 651},
        {"id": "S05", "x": 1040, "y": 638},
        {"id": "S06", "x": 1300, "y": 655},
        {"id": "S07", "x": 1560, "y": 640},
        {"id": "S08", "x": 1820, "y": 650},
        {"id": "S09", "x": 2040, "y": 636}
      ],
      "extrapolation_sketch": {
        "image": "sketches/SEG-01-2024_sketch.png",
        "bbox": [2046, 0, 2168, 1536],
        "legend": {
          "#226391": "sea",
          "#396637": "vegetation",
          "#76746c": "revetment"
        },
        "shoreline_extension": [
          {"id": "E01", "x": 2052, "y": 641}
        ]
      },
      "revetment_width_px": 16
    }
  ]
}
```

解析器兼容常见别名，例如 `image_path`、`observation_image`、`viewport`、`frame_params`、`translation`、`frame_count`、`heading_deg`、`ground_sample_distance_m` 等。`sea_side` 可取 `top/bottom/left/right`，也接受“上/下/左/右”“海在上”等中文写法。

### sidecar 目录

若 `--input` 指向目录且没有 `batch.json`，内核按图像文件名寻找同名资料：

```text
SEG-01-2024.png
SEG-01-2024.json          # camera/motion/control points/sketch 的任意组合
SEG-01-2024.camera.txt    # width_px=2048 / height_px=1536 等 key=value 行
SEG-01-2024.motion.txt    # 纯文本运镜描述
SEG-01-2024.shoreline.csv # id,x,y 或 x,y 行
SEG-01-2024.sketch.png    # 延展区真值草图
```

控制点也可以是 JSON 数组、`{"S01": [x, y]}` 映射，或带 `id,x,y` 表头的 CSV。

### 文本运镜

支持的运镜方向：左/右/上/下平移，右上/右下/左上/左下对角平移；英文 `pan/move/shift left/right/up/down`。解析器会从同一段文字中读取帧数、帧率、持续时间、平移像素或米、俯仰角度与方向。米制平移通过 `camera.gsd_m_per_px` 换算为像素。

示例：

```text
镜头向右平移 120 像素，轻微上仰 2 度，共 90 帧，30 fps。
镜头向左平移 12 米，共 120 帧，24 帧/秒。
```

结构化的 `direction/translation_px/frames/fps/pitch_start_deg/pitch_end_deg` 字段优先于文本；文本给出而结构化字段缺失时自动补全。

## 输出结构

```text
out/
├── manifest.json                 # 最近一批的完整交付清单与资源结论
├── last_run.json                 # 同 manifest.json
├── catalog.json                  # 按岸段 -> 年度 -> 运行/序列归集
├── review.sqlite                 # 逐批、逐序列、逐帧、逐退回理由账目
├── verify.json                   # verify 命令的独立复算报告
├── runs/<run_id>/manifest.json   # 每次运行都保留的批次清单（不覆盖旧运行）
└── segments/
    └── <segment_id>/
        └── <year>/
            ├── index.json
            └── <run_id>/
                └── <sequence_id>/
                    ├── manifest.json
                    ├── provenance.json
                    ├── frames.jsonl
                    ├── seams.jsonl
                    ├── pose.jsonl
                    ├── low_confidence.json
                    └── frames/
                        ├── frame_0000.png
                        └── ...
```

每次运行使用新的 `run_id`，同一岸段同一年度重跑也不会覆盖旧目录；旧年度结果始终可按 `segment_id/year/run_id/sequence_id` 取回。`catalog.json` 与 `segments/<segment>/<year>/index.json` 同时保留各次运行。

每帧记录包含：

- `crop_origin_px`、`frame_size_px`、`source_bbox_px`：相机位姿与原始航片在当前帧中的覆盖范围；
- `translation_x_px/translation_y_px`、`cumulative_pan_px`、`yaw_deg`、`pitch_deg`、`pitch_sign`：逐帧位姿和累积推移；
- `extension_regions`、`extension_bbox_px`：画幅外延补全范围（帧坐标与世界坐标）；
- `seams`：接缝线、比对带、两侧亮度均值、亮度差、岸线偏移与是否通过；
- `shoreline_points_px/world`：控制点连线在当前帧上的岸线位置；
- `class_zones`、`class_pixel_counts`、`basis_control_points`：海侧/陆侧植被/硬质护岸的归属及其控制点编号依据；
- `adjacent_shift_median_px/max_px`、`sea_preserved_ratio`、`class_swap_sample_count`：跨帧一致性；
- `status` 与 `reasons`：`ok` 或 `rejected`，退回理由只取 `seam_break/接缝断裂`、`shoreline_jump/岸线跳变`、`element_misplacement/要素错置` 三类。

默认小于 150 万像素的帧写 PNG，较大的帧写 JPEG（可用 `--frame-format png|jpg` 覆盖）。两种格式都会在 `manifest.json` 中记录，并由 `verify` 直接读回像素复算。

## 一致性设计

1. **单一岸线真值**：所有控制点（以及草图给出的延展段控制点）按参数轴排序后形成一条连续世界岸线；每帧岸线位置、海陆掩膜和接缝岸线偏移都从这条线导出。
2. **单一世界画布**：按整段轨迹的最小/最大位姿一次性建立世界画布；原始航片像素原样嵌入，画幅外按最近边缘颜色、类别纹理和羽化坡度延展。每帧只是世界画布的裁剪，因此海侧不会在下一帧变成植被。
3. **接缝修正一次完成**：在原始航片四条世界边界上，对延展侧与原始侧比对带的逐行/逐列亮度均值求差，并用随距离衰减的修正量消除亮度断层；纹理在接缝处衰减到零。
4. **受约束轨迹**：累积推移量与描述一致；帧间位移经过整数调度，保证中位数不超过 1.5 像素、最大跳变不超过 4 像素。若俯仰的切线位移会破坏约束，则只保留其符号并压缩幅度，位姿记录仍给出实际俯仰角。
5. **类别不互换**：海侧、陆侧植被、硬质护岸来自同一世界类别图；草图只用于延展区真值覆盖，不改变世界岸线的连通性。
6. **退回帧闭环**：生成时逐帧复算接缝亮度、岸线偏移、相邻帧岸线跳变和类别保持率；只有实测越界才写入退回清单，`verify` 会独立找出所有未标注越界和误退回。
7. **年度归集**：SQLite 的 `sequences` 表按 `segment_id/year/run_id/sequence_id` 保留全部运行；`catalog.json` 按岸段和年度索引，`compare` 命令直接给出趋势视图。

## 分析员取用

查看某一帧的位姿、延展范围和控制点依据：

```bash
python3 run.py frame \
  --db /data/coast/out/review.sqlite \
  --segment SEG-01 --year 2024 --frame 42
```

追问画幅外某个像素属于哪一侧、依据哪些控制点、当时推移了多少：

```bash
python3 run.py trace \
  --db /data/coast/out/review.sqlite \
  --segment SEG-01 --year 2024 --frame 42 \
  --x 1900 --y 700
```

同一岸段跨年度比较：

```bash
python3 run.py compare \
  --db /data/coast/out/review.sqlite \
  --segment SEG-01
```

查阅年度归集目录：

```bash
python3 run.py catalog --out /data/coast/out
```

## 独立验收

`verify` 不读取生成时的汇总结论作为唯一依据，而是：

- 从输出帧重新读取像素，按运镜方向、画幅边界和实际 `crop_origin_px` 推导接缝比对带，复算两侧亮度差；
- 用输入控制点独立构造岸线曲线，复算接缝岸线偏移；
- 用相邻帧共同可见的控制点复算岸线走向位移的中位数与最大值；
- 在相邻帧共同延展区采样，复算海侧保持率与三类要素互换；
- 对照文本解析结果检查帧数、帧率、累积推移误差和俯仰符号；
- 检查每个实测越界帧是否出现在退回清单、每个退回帧是否确有问题，以及退回比例是否不超过 10%；
- 检查每帧延展范围和控制点依据可追溯，检查 `frame`/`trace`/`compare` 查询路径与年度归集。

命令行输出逐项 `PASS/FAIL`，同时写入 `verify.json`。

## 资源实测

在同一台 Linux/WSL 机器、单进程、默认 `balanced` 档位下实测（生成命令本身，不含输入合成）：

| 负载 | 端到端耗时 | 峰值 RSS |
|---|---:|---:|
| 6 序列 × 1024×768 × 24 帧 | 13.0 s | 87 MiB |
| 1 序列 × 2048×1536 × 90 帧 | 3.3 s | 143 MiB |
| 1 序列 × 4096×2048 × 90 帧 | 8.8 s | 275 MiB |
| 18 序列 × 2048×1536 × 90 帧 | 69.9 s | 493 MiB |

18 序列满载的 1620 帧、接缝/跨帧复算与 SQLite/年度归集同时在 `run.py benchmark` 中完成，满足单图两种耗时—内存组合、整批 15 分钟/768 MiB 和轻负载界限。

## 测试与基准

```bash
python3 -m pytest -q

# 载入式基准：合成输入、生成、独立验收、输出资源摘要
python3 run.py benchmark \
  --out /data/coast/bench \
  --sequences 18 --width 2048 --height 1536 --frames 90
```

回归测试覆盖中文运镜解析、米制 GSD 换算、轨迹中位数/最大跳变、左/上/对角运动、正常批次全指标、注入接缝缺陷的退回完备性、逐帧依据可追溯、多年份不覆盖和轻负载界限。

## 依赖

- Python 3.10+
- NumPy
- Pillow
- Python 标准库 `sqlite3`、`json`、`resource`

无需网络、GPU、外部模型或容器化服务。
