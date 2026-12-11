# 山地救援离线参照画面生成器

该仓库实现一套可在 WSL/Linux 单机离线运行的批处理流程：读取呼救信息、360° 地形分段摘要、地标清单和终端环视方向，输出按方位角排序的 PNG 参照帧、导航帧清单以及 SQLite 复核记录。

核心约束是**同一任务只建立一次 360° 地形真值**。所有方向都从该真值按绝对方位角裁帧，因此相邻方向的重叠区共用同一脊线、同一组转折点和同一地标方位，不依赖逐帧独立推测。画幅尺寸严格采用输入声明，不会为提速降低分辨率或减少方向。

## 快速开始

```bash
# 生成 3 个任务、每任务 8 个方向的演示输入
python3 run.py demo --path /tmp/gsb/input.json --tasks 3 --directions 8

# 生成参照帧和 SQLite 复核库
python3 run.py generate \
  --input /tmp/gsb/input.json \
  --out /tmp/gsb/out

# 独立计算全部验收指标
python3 run.py verify \
  --input /tmp/gsb/input.json \
  --out /tmp/gsb/out \
  --report /tmp/gsb/out/verify.json
```

也可以直接运行模块：

```bash
python3 -m mountain_rescue generate --input input.json --out out
```

最大规模基准（12 任务 × 36 方向，1600×900）：

```bash
python3 run.py benchmark \
  --out /tmp/gsb-max \
  --tasks 12 \
  --directions 36
```

本环境实测为 **432 帧、43.9 秒、峰值常驻内存 178 MiB、输出约 85 MiB**，验收报告全部通过。资源档位为：耗时 ≤600 秒时峰值 RSS ≤512 MiB；耗时 600–1200 秒时峰值 RSS ≤768 MiB。

## 输入格式

`--input` 可指向一个批量 JSON、单任务 JSON，或包含多个 JSON 的目录。一个批量文件如下：

```json
{
  "schema_version": "1.0",
  "tasks": [
    {
      "task_id": "RESCUE-001",
      "rescue": {
        "summary": "呼救内容要点",
        "point": {"lat": 29.4, "lon": 102.1, "elevation_m": 2260.0}
      },
      "observer": {"lat": 29.395, "lon": 102.096, "elevation_m": 2480.0},
      "crs": "WGS84",
      "terrain": {
        "version": "dem-2026.12",
        "segments": [
          {
            "segment_id": "T001",
            "azimuth_start_deg": 0.0,
            "azimuth_end_deg": 30.0,
            "heights_m": [1450, 1490, 1515],
            "slope_aspects": ["E", "SE", "S"],
            "pitch_min_deg": -12.0,
            "pitch_max_deg": 32.0
          }
        ]
      },
      "landmarks": {
        "version": "landmarks-2026.12",
        "items": [
          {
            "landmark_id": "L001",
            "name": "主脊鞍部",
            "lat": 29.41,
            "lon": 102.12,
            "elevation_m": 1810.0,
            "visibility": "主梁可见，轮廓清晰"
          }
        ]
      },
      "directions": [
        {
          "direction_id": "D001",
          "azimuth_deg": 0.0,
          "pitch_deg": 3.0,
          "pitch_band": "mid",
          "environment_text": "方位角0度附近为连续山脊；方位角20度附近为下切沟谷。",
          "captured_at": "2026-12-12T00:00:00Z",
          "crs": "WGS84",
          "frame": {
            "width_px": 1600,
            "height_px": 900,
            "horizontal_fov_deg": 105.0
          }
        }
      ]
    }
  ]
}
```

解析器兼容常见字段别名，例如 `heading_deg`、`heights`、`aspects`、`frame_width_px`、`timestamp` 等。`pitch_band` 为 `low/mid/high`（或中文“低/中/高”）且无数字俯仰时，会映射为 `-10/0/20` 度。

方向级可选字段 `landmark_visibility` 可写成：

```json
{"landmark_visibility": {"L001": "可见，位于主脊左侧"}}
```

## 输出结构

```text
out/
├── frames/<task_id>/<seq>_<direction_id>.png
├── manifests/<task_id>/task_manifest.json
├── manifest.json
├── verify.json                 # 使用 verify 命令时生成
└── review.sqlite
```

每帧包含：

- 橙色脊线、蓝色沟谷、等高参考线和方位刻度；
- 菱形地标投影，遮挡地标用空心标记并保留方位；
- 红色呼救点标注：在画幅内时按真实方位投影，在画幅外时在边缘给出方位和相对角；
- 顶部方向/方位角/视场/俯仰/导航序号和状态；
- 底部地形版本、地标版本、拍摄时刻、CRS、文本条目数与矛盾数；
- 异常帧在清单和数据库中标为 `alternative`，不会被导航序列省略。

`task_manifest.json` 的 `navigation_frames` 是以方位角排序的权威导航序列，每帧均有 `status`；异常帧还有 `substitute_source`。`directions` 保存逐帧山脊控制点、地标投影、呼救点投影、文本条目审计和依据类别。

## SQLite 复核

主要表：

- `runs`：批次耗时、峰值 RSS、目标档位与是否达标；
- `tasks`：任务、呼救点、观察点及本轮版本；
- `terrain_segments`、`landmarks`：本轮地形分段与地标清单；
- `directions`：逐方向环境文本、版本、状态、类别、引用、替代来源、复核要点、投影与山脊控制点；
- `text_entries`：拆分后的环境描述条目，含字符偏移、对应方位、地形分段、文本类别、地形类别及是否矛盾；
- `navigation_frames`：完整排序导航帧与状态；
- `reviews`：须复核方向清单。

按方向回看本轮输入和替代参照：

```bash
python3 run.py direction \
  --db /tmp/gsb/out/review.sqlite \
  --task RESCUE-001 \
  --direction D001
```

查询复核清单：

```bash
python3 run.py review \
  --db /tmp/gsb/out/review.sqlite \
  --task RESCUE-001
```

当环境描述与地形矛盾时，`text_entries` 会给出具体条目文本、`char_start/char_end`、对应方位和 `terrain_segment_id`，可直接定位到原描述和地形分段。

## 一致性设计

1. **统一地形真值**：输入分段在 0.05° 分辨率上栅格化为完整 360° 高度场；覆盖缺口用相邻有效样本插值，但缺口仍保留为 `outline_break` 依据。
2. **统一角向投影**：任意画幅的横坐标只由 `(目标方位角 - 画幅中心方位角) / 水平视场` 决定。相邻画幅共享相同控制点 ID，所以重叠区对应比例可验证为 1.0。
3. **脊线/沟谷分类**：平滑高度相对 60° 长窗口的起伏用于分类；橙色只画脊线，蓝色只画沟谷，沟谷不会被提升成脊线。
4. **地标与呼救点**：经纬度经 WGS84 球面方位角投影，遮挡/可见性只改变样式，不删除投影；缺失可见性进入替代参照。
5. **异常不中断**：字段缺失、俯仰越界、重复/乱序方位角、地形缺口等会生成替代帧和复核记录，其他方向继续处理。

## 依据类别

每个异常方向只有一个主类别：

| 类别 | 典型来源 |
|---|---|
| `condition_conflict` 条件冲突 | 文本与地形矛盾、地标可见性缺失、俯仰越界、重复或乱序方位角 |
| `outline_break` 轮廓断裂 | 地形分段覆盖缺口、无地形摘要、相邻画幅重叠不足 |
| `landmark_misplacement` 地标错位 | 地标坐标无效、引用不存在的地标、呼救点坐标无效 |

原始发现仍全部保存在 `findings_json`；`reason_category` 是按固定优先级选择的唯一主依据。替代参照优先选择角距最近的一致帧；若没有一致帧，则给出地形版本级 `terrain_reference`。

## 验证与测试

`verify` 直接读取任务清单、PNG 尺寸和 SQLite，独立计算：

- 逐方向脊线横向误差、沟谷误画为脊线比例；
- 相邻重叠区控制点对应率与地标方位偏差；
- 呼救点跨方向相对方位偏差；
- 异常归类完整性和重新生成上限；
- 导航排序、方向覆盖、状态与替代来源缺失；
- 版本回看、文本矛盾定位和资源档位。

运行回归测试：

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖正常批次、缺失可见性、俯仰越界、文本矛盾、重复/乱序方位，以及删除地形分段后的轮廓断裂替代路径。

## 运行依赖

- Python 3.10+
- NumPy
- Pillow
- SQLite（Python 标准库）

无需网络或外部模型服务。
