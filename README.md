# 醒发阶段离线分析组件

面向固定机位醒发柜的本地离线分析工具。输入连续帧清单、帧时间戳、温湿度记录和人工阶段标注，完成：

- 批次/帧序号时间索引、异常告警与统一时间网格对齐；
- 背景差分变化区域、逐帧二值掩码、面积比例和外接框扩散速率；
- 干裂、湿润反光、塌陷表面特征与纹理方向一致性判别；
- 未醒发/醒发中/完成/过发四阶段标签、置信度和转换清单；
- 低置信度及特征冲突帧的人工复核清单；
- 固定种子合成数据、变化区域真值和阶段转折真值；
- SQLite 逐帧判定留存、按批次/帧回读和温湿度记录版本不一致标记。

整个流程只使用 Python 标准库、NumPy 和 Pillow，不需要数据库服务或网络。

## 环境与安装

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
```

也可安装为命令行工具：

```bash
python3 -m pip install -e .
proofing-analyzer --help
```

未安装包时，等价入口是 `python3 -m proofing_analyzer`。

## 快速运行

```bash
# 1. 生成确定性合成序列、manifest、温湿度记录和真值
python3 -m proofing_analyzer generate \
  --out demo_data \
  --seed 20261208 \
  --frames 140 \
  --batch B001

# 2. 执行装载、变化检测、表面特征、阶段判定并写入 SQLite
python3 -m proofing_analyzer analyze \
  --input demo_data/manifest.json \
  --out demo_analysis \
  --db demo_analysis/proofing.sqlite3

# 3. 用生成器真值核对阶段、转换时刻和掩码重叠度
python3 -m proofing_analyzer verify \
  --analysis demo_analysis/analysis.json \
  --truth demo_data/truth.json \
  --out demo_analysis/verification.json

# 4. 回看指定批次某帧为何被判为过发
python3 -m proofing_analyzer query \
  --db demo_analysis/proofing.sqlite3 \
  --batch B001 \
  --frame 112

# 5. 固定种子生成两次、分析两次、核对结果一致
python3 -m proofing_analyzer selftest --out demo_analysis/selftest.json
```

默认合成配置的阶段转折在帧 `24`、`84`、`112`，对应相对时刻 `480s`、`1680s`、`2240s`。默认输出目录和数据库已加入 `.gitignore`。

## 输入格式

分析命令接受 `manifest.json` 或其所在目录。最小结构如下：

```json
{
  "batch_id": "B001",
  "environment_version": "env-2026-12-08-v1",
  "frames": [
    {
      "batch_id": "B001",
      "frame_index": 0,
      "timestamp": "2026-12-08T05:00:00+08:00",
      "path": "frames/frame_000000.png"
    }
  ],
  "environment": [
    {
      "frame_index": 0,
      "timestamp": "2026-12-08T05:00:00+08:00",
      "temperature_c": 34.4,
      "humidity_pct": 78.2,
      "version": "env-2026-12-08-v1"
    }
  ]
}
```

- `frames` 可按批次组织；一个 manifest 可含多个批次。
- `timestamp` 推荐 ISO 8601 且带时区；也支持纯数字秒或只提供 `timestamp_s`。
- `path` 相对于 manifest 所在目录。
- `environment_version` 和每条记录的 `version` 用于回读时的版本一致性检查。
- 同一帧序号重复时保留最早记录；时间戳回退帧不参与有效网格；网格点选最近有效帧，并记录偏移。

可通过以下命令演示异常装载：

```bash
python3 -m proofing_analyzer generate \
  --out demo_anomalies \
  --inject-loader-anomalies
python3 -m proofing_analyzer analyze \
  --input demo_anomalies/manifest.json \
  --out demo_anomaly_analysis
```

## 输出

```text
demo_analysis/
├── analysis.json                 # 装载摘要、逐帧结果、阶段段、转换、复核
├── transitions.json              # 按批次阶段转换清单
├── reviews.json                  # 按批次人工复核清单
├── batches/B001/
│   ├── stages.csv                # 逐帧阶段、特征、面积、温湿度
│   ├── transitions.json
│   └── reviews.json
├── masks/B001/
│   └── frame_000xxx.png          # 逐帧二值变化掩码，255 为变化区域
└── proofing.sqlite3              # 指定 --db 时生成
```

`analysis.json` 每个帧包含两类关键字段：

- 装载：`grid_index`、`source_frame_index`、`alignment`、`fill_distance_s`、`is_filled`；
- 变化检测：`area_ratio`、`bbox_expansion_rate`、`bbox`、`mask_pixels`；
- 排除统计：`exclusions.by_reason`、`exclusions.spatial_distribution`；
- 表面特征：`texture_roughness`、`edge_fragmentation`、`dark_crack_fraction`、`reflection_fraction`、`collapse_score`、`texture_direction_coherence`；
- 状态与阶段：`primary_surface_state`、`stage`、`stage_zh`、`stage_confidence`；
- 复核：`conflict_features`、`review_reasons`、`needs_review`。

阶段转换记录包含 `condition`：

- `underproof_onset`：从未醒发进入醒发中，附面积、扩散速率和纹理数值；
- `proofing_complete`：进入完成；
- `overproof`：进入过发，附面积、扩散速率、粗糙度和干裂数值；
- `insufficient_evidence`：该转换证据不足，应人工比对。

## 判定逻辑

1. **装载清洗**：逐批检测缺帧、重复帧序号、时间戳回退和异常间隔，输出带 `record_index`、`frame_index` 的告警。以首个有效帧为锚点建立期望间隔网格，每个网格点取最近有效帧。
2. **背景与变化区域**：以前若干个稳定帧的中值建立背景，做 RGB 最大通道差分、开闭运算和连通域清理。固定边框、长直线结构边缘和镜面高光不参与变化掩码，同时统计被排除像素的空间九宫格分布。
3. **表面特征**：在变化环带及推断出的面团表面区域计算高频粗糙度、边缘破碎度、暗色裂缝比例、反光比例、皱褶能量和结构张量方向一致性。干裂与反光同时出现时，若纹理方向一致性高则判为干裂，否则判为湿润反光。
4. **阶段判定**：面积增长、外接框扩散、粗糙度和干裂趋势共同进入时间窗口规则。完成后必须同时满足面积达到阈值、轮廓近似停滞且表面纹理稳定；若面积停滞但粗糙度明显上升，则提升过发证据，禁止仅凭面积判为完成。
5. **复核**：低置信度、面积与轮廓冲突、面积停滞但纹理变糙、干裂与反光并存等会写入复核清单，并给出前后若干帧的人工比对时间窗。

## SQLite 回读

数据库包含：

- `analysis_runs`：每次分析、批次、配置、检测器版本、温湿度版本快照；
- `frame_results`：逐帧阶段、置信度、面积、扩散速率、表面特征和判定证据；
- `stage_transitions`：阶段转换及证据不足标记；
- `reviews`：冲突特征和建议人工比对时间窗；
- `environment_readings`：分析时使用的温湿度记录及其版本。

```bash
# 查询单帧判定，包含过发依据、最近的阶段转换和复核结论
python3 -m proofing_analyzer query \
  --db demo_analysis/proofing.sqlite3 \
  --batch B001 --frame 112

# 当前温湿度记录版本已变化时，回读会标记 environment_version_mismatch
python3 -m proofing_analyzer query \
  --db demo_analysis/proofing.sqlite3 \
  --batch B001 --frame 112 \
  --current-environment-version env-2027-v2

# 列出所有批次及版本一致性
python3 -m proofing_analyzer batches \
  --db demo_analysis/proofing.sqlite3 \
  --current-environment-version env-2027-v2
```

## 验收

`verify` 以 `truth.json` 中的逐帧 `stage_truth`、阶段转折时刻、变化区域真值掩码和真值面积做核对，并输出：

- 阶段准确率与混淆矩阵；
- 每个真实转换的匹配帧、时间误差和漏检；
- 逐帧掩码 IoU 的平均/最小值；
- 变化面积比例 MAE；
- 提供 `--baseline` 时的重跑一致性。

默认通过条件为阶段准确率 `>= 0.85`、转换匹配率 `>= 0.75`、平均掩码 IoU `>= 0.50`、面积 MAE `<= 0.06`。

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖装载异常、固定种子图像/真值一致性、阶段与转换核对、掩码重叠、SQLite 回读和温湿度版本不一致。
