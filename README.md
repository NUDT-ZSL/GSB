# 浮标姿态观测与诊断工作台

本工作区是一套可在 WSL Ubuntu 上反复运行的本机处理台。它从固定种子生成带姿态真值的浮标监控序列，完成镜头畸变校正、抗反光/雨雾的特征跟踪、横摇/纵摇/艏向解算、滑动窗口趋势分析、阈值告警归因，并通过 Flask 时间轴页面与 SQLite 上轮对照辅助判断海况和是否出动巡检。

## 快速开始

```bash
cd /home/liang/feedback/uid42a8691e-default-793
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt

# 初始化本地 SQLite（文件会自动创建）
python3 -m buoy_diag.cli init-db --db var/buoy_monitor.sqlite3

# 一键生成两轮同浮标、同帧数批次并处理、持久化、上轮对照
python3 -m buoy_diag.cli demo --root . --frames 36 --db var/demo.sqlite3

# 启动诊断页面
python3 -m buoy_diag.cli serve --db var/demo.sqlite3 --host 127.0.0.1 --port 5055
```

打开 <http://127.0.0.1:5055>。也可以在项目根目录直接运行 `python3 app.py`；它默认读取 `var/buoy_monitor.sqlite3`，可用 `BUOY_DB`、`BUOY_RESULTS`、`BUOY_DATA` 环境变量覆盖。

仓库已包含一套生成的演示数据与 `var/demo.sqlite3`。运行 `./scripts/run_demo.sh` 可重新生成并直接启动页面；已有数据时用 `./scripts/run_server.sh` 只启动服务。

## 分步运行

生成固定种子样本：

```bash
python3 -m buoy_diag.cli generate \
  --out data/run-001 \
  --seed 42 \
  --scenario mixed \
  --frames 36 \
  --buoy-id BUOY-01 \
  --batch-id RUN-001
```

可用场景：`stable`、`oscillating`、`tilt_increasing`、`yaw_wrap`、`mixed`、`storm`。同一组 `seed/scenario/frames/fps/尺寸/批次号` 会生成逐字节相同的 `dataset.json`、监控 PNG 和掩码 PNG。

处理批次：

```bash
python3 -m buoy_diag.cli process \
  --dataset data/run-001 \
  --db var/buoy_monitor.sqlite3 \
  --config config/processing.example.json
```

结果写入 `results/RUN-001/result.json`；校正图、去噪图、反光掩码、残差图、叠加图和逐帧诊断都在同目录。命令行会输出控制点精度、跟踪精度、姿态最大偏差、趋势、告警和上轮对照摘要。

## 生成数据

`data/<批次>/` 结构：

```text
dataset.json                # 标定、姿态真值、特征布局、逐帧索引
frames/frame_0000.png       # 640×480 整数灰度原始监控图
glare_masks/frame_0000.png  # 255=反光覆盖（raw 坐标）
truth/frame_0000.json       # 单帧完整真值与畸变前后控制点
```

画面在理想平面上绘制天空、海面、浮标、5 个强度编码特征标记和随姿态旋转的水平参考线，再经 Brown-Conrady 径向畸变映射到原始相机坐标；随后叠加移动阳光反光带、雨雾衰减和确定性高斯噪声。每帧同时保存：

- 横摇、纵摇、艏向真值；艏向同时给出回绕值和连续展开值。
- `fx/fy/cx/cy/k1/k2` 与声明容差。
- 反光掩码覆盖率、整帧/浮标区覆盖率，以及被掩码盖住的真值标记编号。
- 理想坐标（真值）和畸变后坐标的特征点、控制点。

## 处理逻辑

1. **几何校正**：严格校验 `fx/fy/cx/cy/k1/k2`；缺失、非有限、全零退化或径向映射非单调时抛 `GeometryError(code="E_GEOM", parameter="<参数名>")`。校正图为输出像素固定反向映射、匹配畸变模型和双线性采样；残差 `.npy` 为逐像素正/逆映射往返误差。
2. **保边去噪**：小半径 bilateral filter，抑制噪声与雨滴细条纹，保留高反差特征边缘。
3. **参考线检测**：受限角度 Hough 后接亮脊 TLS 拟合，输出斜率、截距、内点数与线上残差。
4. **特征跟踪**：局部高频响应 + 连通域筛选，浮标 5 点非对称布局在旋转/平移刚性变换下匹配。每帧独立处理；丢失帧保留在原序列，姿态为空，`previous_frame_substitution=false`，并给 `E_TRACK_GLARE`、`E_TRACK_FOG`、`E_TRACK_INSUFFICIENT` 或 `E_TRACK_LINE`。
5. **姿态解算**：参考线斜率得横摇；特征轴相对参考线得艏向；浮标中心相对参考线的标定位移得纵摇。艏向统一回绕到 `[-180,180)`，误差统计用 `wrap(estimate-truth)` 的最短角，不直接线性相减。
6. **趋势分析**：按配置窗口联合拟合“偏移 + 线性趋势 + 单正弦”，得到斜率、主周期和振幅；缺失跟踪帧用前后有效帧线性插值参与趋势，但 `alert_eligible=false`，不进入告警。
7. **告警归因**：超差帧保存反光覆盖率、跟踪置信度、匹配点数、标记掩码覆盖、邻域超差数量和邻域姿态斜率；按显式规则输出 `glare_interference`、`feature_loss` 或 `true_tilt`，每条告警带可复核的 `rule_id`、检查项和观察值。
8. **持久化对照**：SQLite 保存批次快照、姿态序列、告警、趋势帧与对照记录。处理同浮标新批次时回取上一批次，逐帧比较趋势标签并输出变化帧清单与统计差异说明。

## 诊断页面

- 三通道姿态时间轴：实线为本轮估计、虚线为真值、红色带为跟踪丢失、红色竖线为告警。
- 点击曲线或告警卡可定位帧，方向键可前后翻帧。
- 每帧可切换原始图、畸变校正图、校正+反光掩码叠加图、畸变残差图。
- 告警卡展示归因、超限值、置信度、反光覆盖、邻帧超差数量与邻域走势斜率。
- 页面底部展示几何/跟踪指标、姿态误差和缠绕记录，以及与本浮标上轮的整段/逐帧趋势差异。

Flask API 摘要：

```text
GET /api/batches
GET /api/batches/<batch_id>                  # 紧凑诊断数据
GET /api/batches/<batch_id>/full             # 完整 result.json
GET /api/batches/<batch_id>/frames/<index>
GET /api/batches/<batch_id>/comparison
GET /media/<batch_id>/<artifact-relative-path>
GET /source/<batch_id>/<index>               # 原始监控图
GET /source/<batch_id>/<index>/mask          # 原始反光掩码
```

## 验收与测试

```bash
python3 -m pytest -q
# 或
pytest -q
```

测试覆盖：

- 固定种子图像与掩码字节级可复现。
- 已知畸变控制点校正误差在声明容差内，校正/残差像素可复现。
- 缺失和退化标定返回 `E_GEOM` 及具体参数名。
- 丢失帧插值参与趋势但不具备告警资格，且没有历史坐标代填。
- 横摇/纵摇/艏向误差、艏向 ±180° 缠绕和最短角统计。
- `stable`、`oscillating`、`tilting` 三类趋势判定。
- 反光干扰、特征丢失、真实倾斜三类归因及可复核证据。
- SQLite 上一批次回取、逐帧趋势差异，以及 Flask 页面/API。

当前演示结果（固定种子 42，36 帧 mixed）可达到：

- 控制点最大校正误差约 `1e-6 px`，容差 `0.5 px`。
- 成功跟踪帧的特征点最大误差约 `1.26 px`，容差 `2 px`。
- 横摇/纵摇/艏向最大绝对偏差不超过 `0.17°`，容差 `1°`。
- 6 帧强反光帧明确跟踪丢失并保留，整体趋势判定为“倾斜加剧”。

两轮演示的机器可读验收摘要保存在 `results/acceptance_report.json`；第二轮与首轮的逐帧趋势差异保存在 `results/DEMO-B002/result.json` 的 `persistence` 字段和 SQLite `comparisons` 表。

## SQLite

默认/演示数据库分别为 `var/buoy_monitor.sqlite3` 和 `var/demo.sqlite3`。主要表：

- `batches`：批次元数据与完整结果 JSON 快照。
- `poses`：逐帧估计、真值、跟踪状态、趋势标签、插值和告警资格。
- `alerts`：告警值、阈值、归因和证据 JSON。
- `trend_frames`：逐帧趋势标签、斜率、振幅和判定证据。
- `comparisons`：当前批次与上一批次的趋势差异清单。

## 配置

`config/processing.example.json` 给出了可调窗口、趋势阈值、跟踪最少匹配点、反光/雨雾丢失阈值、姿态/跟踪验收容差和安全阈值。`window_size` 可按观测节奏调整；`yaw_reference_deg` 与 `yaw_max_deviation_deg` 用最短角比较，天然支持跨 ±180°。
