# 季相植物配置展示片选编工具

本项目面向景观设计院的本地方案评审与施工交底，使用固定种子的延时摄影素材库，完成季相分类、种植需求解析、约束选片、转码拼接、覆盖汇总、版本化存储和局部修订。

全部素材、抽帧和标注均由项目内生成器产生，不访问外部素材站点。核心依赖只有 `numpy`、`imageio`、`imageio-ffmpeg`。

命令行可写作 `python3 -m seasonal_studio ...`、`python3 main.py ...` 或 `./seasonal-studio ...`，三者等价。

## 快速开始

```bash
python3 -m pip install -r requirements.txt

# 已随项目提供 sample_data；也可用下列命令重新生成
python3 -m seasonal_studio generate --out sample_data --seed 20261130 --force

# 首次选编
python3 -m seasonal_studio run \
  --assets sample_data/assets \
  --design sample_data/design/planting_design.json \
  --rotation sample_data/design/rotation_v1.json \
  --out runs/v1 \
  --store runs/store

# 季相轮换表局部修订
python3 -m seasonal_studio revise \
  --assets sample_data/assets \
  --design sample_data/design/planting_design.json \
  --rotation sample_data/design/rotation_v2.json \
  --out runs/v2 \
  --store runs/store
```

默认目标为 `480x270`、`12 fps`。可通过 `--width`、`--height`、`--fps`、`--timeline-bitrate-kbps` 调整；每个镜头的转码码率取自素材标注 `bitrate_kbps`。

## 样例数据

`sample_data` 包含：

- 36 段固定种子生成的延时摄影 MP4，每段 16 帧、`4 fps`、整数像素 PNG 抽帧；
- 四季各 9 段，覆盖 `cherry/maple/ginkgo/hydrangea/pine/reed`；
- 拍摄地点、日期、时段、植物种、人工季相档位、画面质量评分和码率标注；
- 4 个设计分区、分区图、种植设计清单；
- `rotation_v1.json` 与局部修订后的 `rotation_v2.json`。

`rotation_v2` 仅把 `ginkgo/autumn` 从 1 个最短镜头改为 2 个，并调整目标时长；依赖闭包因此只包含 `Z02`。`Z01`、`Z03`、`Z04` 的镜头不重选、不重编。

生成故障演示库：

```bash
python3 -m seasonal_studio generate --out /tmp/fault_sample --force --faults
```

会分别注入缺抽帧、缺码率标注、MP4 与抽帧帧数不符三种异常。程序记录错误码、跳过异常素材并继续处理其余分区。

## 输出

每次 `run`/`revise` 在 `--out` 下输出：

| 文件 | 内容 |
| --- | --- |
| `classifications.json` | 每段素材的季相判定、置信度、类别得分、颜色/纹理/元数据特征、分类器校准摘要 |
| `clip_index.json` | 分区需求、入选镜头区间、逐镜头原因、转码参数、转场与时间线 |
| `coverage_summary.csv` | 分区季相覆盖完整度、缺失档位、平均质量、时长与可行性 |
| `coverage_summary.json` | 与 CSV 同源的明细，附逐需求覆盖和质量统计 |
| `diagnostics.jsonl` | 逐条素材错误、设计校验问题、分区冲突 |
| `diagnostics.json` | 结构化诊断汇总、错误码声明、异常素材影响的分区与档位 |
| `transcode_records.json` | 逐镜头源区间、分辨率、帧率、码率、编码参数和文件哈希 |
| `revision_log.json` | 轮换表差异、依赖闭包、分区动作、镜头替换和未受影响镜头核验 |
| `verification.json` | 分类准确率、约束满足、覆盖、时间线与修订核验 |
| `final_timeline.mp4` | 带淡入淡出转场和分区角标的成片 |
| `encoded/*.mp4` | 每个入选镜头的独立转码文件 |

持久化目录 `--store` 下输出：

- `versions/<rotation_version>.json`：按轮换表版本完整保存的索引；
- `index.json`、`latest.json`：最新版本指针与可读副本；
- `asset_catalog.json`：按素材标识查询的标注、分类与特征；
- `clips/*.mp4`：可供修订复用的编码片段。

## 查询

```bash
# 查询某版本的某分区及逐镜头入选理由
python3 -m seasonal_studio query \
  --store runs/store --rotation-version rot-v2 --zone Z02

# 查询某素材的标注、分类及在指定版本中的使用情况
python3 -m seasonal_studio query \
  --store runs/store --rotation-version rot-v1 --asset AU-GINK-02

# 不做筛选时列出最新版本的分区与需求摘要
python3 -m seasonal_studio query --store runs/store
```

## 数据约定

### 素材标注

`assets/annotations.json`：

```json
{
  "assets": [
    {
      "asset_id": "AU-GINK-01",
      "mp4": "AU-GINK-01/source.mp4",
      "frames": "AU-GINK-01/frames",
      "location": "sample-garden-1",
      "capture_date": "2025-10-08",
      "time_slot": "noon",
      "species": ["ginkgo"],
      "annotated_tier": "autumn",
      "quality": 7.3,
      "bitrate_kbps": 508,
      "fps": 4,
      "frame_count": 16
    }
  ]
}
```

`mp4`、`frames` 可相对素材库根目录解析。抽帧文件按文件名排序读取，支持 PNG/JPEG/BMP/TIFF。

### 种植设计清单

`design/planting_design.json`：

```json
{
  "design_id": "sample-garden-seasonal-rotation",
  "design_version": "design-v1",
  "zone_map_path": "zone_map.json",
  "defaults": {
    "total_duration_limit_s": 18.0,
    "min_shot_duration_s": 1.25,
    "transition_duration_s": 0.4
  },
  "zones": [
    {
      "zone_id": "Z01",
      "name": "春樱林缘",
      "total_duration_limit_s": 18.0,
      "min_shot_duration_s": 1.25,
      "preferred_time_slots": ["morning", "noon"],
      "plants": [
        {"species": "cherry", "tiers": ["spring", "summer"]},
        {"species": "maple", "tiers": ["spring", "autumn"]}
      ]
    }
  ]
}
```

分区也可用 `requirements` 显式列出 `species` 与 `tier`。分区图通过 `zone_map_path` 或 CLI `--zone-map` 指定。

### 季相轮换表

```json
{
  "rotation_version": "rot-v1",
  "tier_order": ["spring", "summer", "autumn", "winter"],
  "entries": [
    {
      "entry_id": "rot-ginkgo-autumn",
      "species": "ginkgo",
      "tier": "autumn",
      "priority": 3,
      "min_shots": 1,
      "target_duration_s": 2.9
    }
  ]
}
```

每个分区按轮换表生成 `(季相档位, 植物种)` 需求，输出 `priority`、`min_shots`、`target_duration_s`，并按季相顺序、优先级、植物种排序。

## 实现要点

### 1. 可复算季相分类

每帧计算 RGB 均值/标准差/偏度、HSV 饱和度与色相、亮度、对比度、梯度、边缘密度、直方图熵、绿/暖/黄/褐/白/冷色比例。帧级特征聚合为均值与时间标准差。

分类器同时使用：

- 人工标注季相档位拟合的类别质心；
- 拍摄日期对应的月份先验；
- 颜色与纹理规则得分；
- 时段作为元数据特征。

素材按 `asset_id` 排序后拟合，所有浮点分数保留 9 位小数，类别并列为固定顺序决胜。相同素材、相同标注在重复运行中产生逐位一致的判定、置信度和特征摘要。

### 2. 动态规划选片

每个分区把需求的 `min_shots` 展开为独立槽位。状态为：

```text
(当前槽位, 已用素材位图, 已占用时间)
```

选择镜头时同时满足：

- 分类季相档位和植物种匹配；
- 同一分区不重复使用同一素材；
- 相邻镜头扣除转场后的分区时长不超过上限；
- 每个槽位对应区间在扣除前后转场预留后仍不短于最短镜头时长。

目标首先最大化标注质量总和，其次目标时长贴合度，最后选择更短的总时长和固定字典序决胜。不可行时输出带需求条目的 `C_MISSING_TIER`、`C_MISSING_SPECIES_TIER`、`C_INSUFFICIENT_QUALIFIED_SHOTS`、`C_MIN_SHOT_DURATION_CONFLICT`、`C_TOTAL_DURATION_EXCEEDED` 或 `C_CONSTRAINT_CONFLICT`，不会静默删除需求。

### 3. 转场与时间线

每个入选源区间先单独转码，再通过 FFmpeg `xfade` 串联。相邻镜头边界处转场时长为 `t`，两侧各让出 `t/2`；时间线边界位于转场中心，因此：

- 分区首/尾镜头最多损失半个转场；
- 分区内部镜头最多损失一个转场；
- 选片阶段按 `最短镜头时长 + 转场时长` 预留源区间；
- 成片总时长为 `sum(编码时长) - (镜头数 - 1) * t`。

时间线同时写入每个镜头的有效开始/结束、转场窗口和分区角标窗口，并核验区间连续、转场有序、所有镜头有效时长不短于下限。

分区角标使用分区编号直接烧录到成片左上角，例如 `Z01`、`Z02`。

### 4. 覆盖与质量汇总

每个分区的数值均由 `clip_index.json` 的镜头和素材标注独立复算：

- `coverage_completeness = 已覆盖需求档位数 / 需求档位数`；
- `missing_tiers = 需求档位 - 入选镜头 tier_used`；
- `average_quality = 入选镜头 annotated_quality 的算术平均`；
- `timeline_duration_s = 该分区镜头 effective_duration_s 之和`。

### 5. 局部修订与版本存储

修订时比较新旧分区需求摘要和选片相关约束，形成依赖闭包：

- 需求未变化的分区直接复用原入选条目和编码文件；
- 变化分区重新动态规划，但若某镜头的素材、源区间和编码参数均未变，仍复用该片段；
- 只为真正新增或改变的镜头执行转码；
- 未受影响镜头逐项核验源区间、转码参数、编码文件 SHA-256 和逐帧 RGB SHA-256；
- 最终时间线重新拼接，并核验总时长与转场位置连续。

轮换表版本变化不会直接沿用旧版本结论。只有实际需求闭包未变、且片段完整性复核通过时，条目才标记为复用。

## 错误码与冲突码

素材错误：

- `E_MISSING_FRAMES`：缺抽帧目录或抽帧为空；
- `E_MISSING_MP4`：MP4 不存在；
- `E_MISSING_BITRATE`：码率标注缺失或非法；
- `E_FRAME_COUNT_MISMATCH`：MP4 帧数、声明帧数或抽帧序列帧数不一致；
- `E_INVALID_ANNOTATION`：标注字段缺失、重复或非法；
- `E_DECODE_FAILED`：视频/抽帧无法解码；
- `E_ENCODE_FAILED`：镜头转码失败；
- `E_TIMELINE_FAILED`：成片拼接失败。

设计校验：

- `D_ZONE_NOT_IN_MAP`、`D_ZONE_UNUSED_IN_MAP`；
- `D_SPECIES_MISSING_IN_ROTATION`、`D_TIER_NOT_IN_ROTATION`；
- `D_ROTATION_SPECIES_UNUSED`、`D_DUPLICATE_ROTATION_ENTRY`、`D_INVALID_ROTATION_ENTRY`。

分区冲突：

- `C_NO_REQUIREMENTS`、`C_MISSING_TIER`、`C_MISSING_SPECIES_TIER`；
- `C_INSUFFICIENT_QUALIFIED_SHOTS`、`C_MIN_SHOT_DURATION_CONFLICT`；
- `C_TOTAL_DURATION_EXCEEDED`、`C_CONSTRAINT_CONFLICT`。

## 当前样例验收结果

在随附 `sample_data` 上：

- 季相分类：36/36 与人工标一致，留一验证准确率 100%；
- v1：4 个分区全部可行，季相覆盖完整度均为 100%，15 个镜头，总时长 34.65 秒；
- v2：仅 `Z02` 重选，`Z01`、`Z03`、`Z04` 的 12 个镜头全部逐项一致；总时长 37.25 秒，转场和有效时长连续；
- 相同输入重复运行：分类 JSON、入选区间、编码文件 SHA-256 与逐帧 RGB 哈希一致；
- 故障样例：3 个异常素材分别按声明错误码记录，受影响 `Z02/autumn` 明确报告，其余分区继续产出。

详细结果见 `runs/v1/verification.json` 和 `runs/v2/revision_log.json`。

## 测试

```bash
python3 -m unittest -v tests.test_acceptance
```

测试覆盖分类确定性、设计缺失档位校验、v1 覆盖与约束、v2 局部复用、版本化查询。

## 项目结构

```text
seasonal_studio/
  assets.py       素材标注解析与完整性检查
  classifier.py   颜色矩/纹理/日期/时段季相评分器
  design.py       清单、分区图与轮换表解析和校验
  planner.py      约束动态规划与冲突诊断
  media.py        FFmpeg 探针、转码、逐帧哈希和转场拼接
  timeline.py     时间线、转场、分区窗口与连续性
  pipeline.py     端到端编排、汇总、诊断与修订
  store.py        版本化索引与素材目录
  generator.py    固定种子样例与故障注入
  cli.py          命令行入口
sample_data/      随附素材与标注入库
tests/            验收测试
```
