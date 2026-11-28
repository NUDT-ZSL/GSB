# 商品主图视频果冻校正与稳像流水线

这是一个完全离线、可重复试算的 Python 组件。它从固定种子生成的商品展示帧序列出发，完成：

- 产品棱线/标签文字区域角点匹配与相邻帧全局运动估计；
- 滚动快门行斜率、行读出时间与逐行位移估计；
- 果冻校正、因果轨迹平滑、稳像与细节恢复；
- 对照解析理想帧的直线度/标签清晰度质量审核；
- 黑边识别、填充/裁切策略、商品关键区域保护；
- SQLite 逐帧持久化、局部增量重算、中断恢复；
- Flask JSON 接口。

不会访问真实商品影像、外部存储或网络服务。

## 环境与启动

```bash
python3 -m pip install -r requirements.txt
python3 -m product_pipeline generate --seed 20261129 --frames 20 --force
python3 -m product_pipeline run --mode balanced
```

也可使用 Flask 直接启动：

```bash
python3 app.py
# 或
python3 -m product_pipeline serve --host 127.0.0.1 --port 5000
```

默认目录：

```text
data/
  fixtures/
    metadata.json           # 位姿真值、行时序真值、场景/关键区域、质量阈值
    distorted/              # 带滚动快门和抖动的帧
    ideal/                  # 同姿态下的解析理想帧
  pipeline.sqlite3          # 运行、逐帧参数、事件持久化
  latest_run.json           # 最近一次 `run` 的验收汇总
  runs/<run_id>/
    corrected/              # 果冻校正帧
    stabilized/             # 平移稳像后的完整画布（含待处理黑边）
    final/                  # 填充/裁切并缩放后的可交付帧
```

生成器使用 NumPy 绘制静态商品世界平面，按逐帧相机位姿采样；畸变帧的每一行使用该行读出时刻的相机位移采样，理想帧使用帧基准位姿直接采样。默认 `readout_seconds=0.021`、`24 fps`、`256x180`。

## 处理模型

### 运动与行时序

1. 在商品主体 ROI 内做 Harris 角点检测和归一化局部描述子匹配。
2. 用确定性 RANSAC + 亚像素 Lucas-Kanade 精化得到相邻帧位移。
3. 同时用包装盒左右竖直棱线截距跟踪水平位移，用上/下水平轮廓跟踪垂直位移。
4. 左右棱线斜率给出 `row_dx_slope`；由 `row_dx_slope` 和估计速度反推出逐帧行读出时间。
5. 特征匹配不足时标记 `low_confidence=true`，并写回退来源；回退顺序为相位相关、上一帧速度，绝不静默填零。
6. 输出逐帧 `motion`、累计 `trajectory`、`row_timing`、逐行 `row_offsets`。

代码中滚动快门投影关系为：

```text
D(x, y) = World(x + px + vx * readout * y / (H-1),
                y + py + vy * readout * y / (H-1))
```

校正时按行反向双线性重采样，保留平均行姿态。

### 稳像、回退与交付

- 稳定模式：`weak`/`balanced`/`strong` 分别使用 3/5/9 帧因果平滑窗口。
- 每帧变换为平移仿射矩阵 `[[1,0,tx],[0,1,ty]]`，同时保存路径与平滑路径。
- 如果强平滑令有效区低于 `min_crop_ratio`，自动逐级回退窗口，并写入
  `window_fallback=true`、`window_fallback_reason` 与各次有效区比例。
- 黑边不超过 3% 时优先做边缘填充，避免为少量黑边整体重采样；否则在有效区足够大时裁切，再缩放到目标分辨率。
- 每个候选区域都与变换后的有效区、裁切区、最终目标画布求交。任何关键区域覆盖率不足 1.0 的帧会标记为不可交付。

最终帧使用轻微 unsharp mask 恢复两到三次双线性重采样造成的标签细节损失；质量报告仍以独立理想帧为基准，不使用理想帧参与校正。

### 质量指标与归因

每个最终帧与同索引解析理想帧比较：

- `line_straightness_px`：左右商品棱线逐行亚像素定位后，对拟合直线的 RMS 残差均值。
- `label_sharpness_ratio`：标签 ROI 的 Laplacian 平均绝对响应，相对理想帧的比值。
- 默认限值：直线度 `<= 0.85 px`，清晰度比 `>= 0.68`。
- `failure_sources` 区分：
  - `motion_estimation_error`：估计轨迹/逐行位移与真值的偏差主导；
  - `resampling_interpolation_error`：运动正确时，直线度残差或清晰度损失仍超限，归因于重采样插值。

审核报告中的 `deliverable` 同时要求质量通过且关键区域完整。

## SQLite 持久化

数据库表：

- `runs`：运行类型、状态、fixture 签名、基准运行、输出目录、汇总。
- `frame_records`：逐帧配置、状态、运动、轨迹、行时序、逐行位移、校正参数、稳像变换、质量、裁切交付结果、文件路径、复用来源。
- `run_events`：创建、逐帧完成、暂停、恢复、重算范围等审计事件。

每帧 PNG 落盘后，单帧记录在事务中提交。进程中断后 `resume` 从第一个非 `complete` 帧继续；已完成帧直接读取数据库，不重算。

## 增量重算

调整接口接受逐帧配置覆盖区间 `[start_frame, end_frame]`。只有该区间会重新执行运动估计、行补偿、稳像与交付；其余帧直接复制已保存参数和图像，并记录 `source_run_id/source_frame_index`。

“逐帧一致”的验收方式：

1. 从基线运行创建局部调整运行；
2. 用局部调整运行保存的完整逐帧配置做全量重算；
3. 对两运行逐帧比较参数与最终 PNG 的 SHA-256。

```bash
python3 -m product_pipeline adjust \
  --base-run <BASE_RUN_ID> \
  --start-frame 5 --end-frame 9 \
  --mode strong --target-width 240 --target-height 180

python3 -m product_pipeline full-recompute <INCREMENTAL_RUN_ID>
python3 -m product_pipeline compare <INCREMENTAL_RUN_ID> <FULL_RUN_ID>
```

## Flask API

所有接口返回：

```json
{"ok": true, "data": {}}
```

或：

```json
{"ok": false, "error": {"code": "INVALID_PARAMETER", "message": "..."}}
```

主要接口：

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/health` | 健康状态与数据库路径 |
| `GET` | `/api/fixtures` | 样本元数据摘要 |
| `POST` | `/api/generate` | `seed`, `frame_count`, `force` |
| `POST` | `/api/runs` 或 `/api/process` | 新建全量运行，可带配置与帧区间 |
| `GET` | `/api/runs` | 运行列表 |
| `GET` | `/api/runs/<id>` | 运行详情 |
| `GET` | `/api/runs/<id>/status` | 仅汇总状态 |
| `POST` | `/api/runs/<id>/adjust` | 局部调整并增量重算 |
| `POST` | `/api/incremental` | 同上，`run_id` 放在请求体 |
| `POST` | `/api/runs/<id>/resume` | 从首个未完成帧恢复 |
| `POST` | `/api/runs/<id>/full-recompute` | 按持久化逐帧配置全量重算 |
| `GET` | `/api/runs/<id>/quality` | 质量报告、失败帧与归因 |
| `GET` | `/api/runs/<id>/crops` | 黑边/填充/裁切/关键区域清单 |
| `GET` | `/api/runs/<id>/reuse?start_frame=..&end_frame=..` | 区间复用明细与连续区间 |
| `GET` | `/api/runs/<id>/motion` | 轨迹、行时序、逐行位移、稳像参数 |
| `GET` | `/api/runs/<id>/frames/<n>` | 单帧完整记录 |
| `GET` | `/api/runs/<id>/compare/<other_id>` | 逐帧参数和最终图像哈希比对 |

调整示例：

```bash
curl -s -X POST http://127.0.0.1:5000/api/runs/<BASE_RUN_ID>/adjust \
  -H 'Content-Type: application/json' \
  -d '{
    "smoothing_mode": "strong",
    "target_resolution": [240, 180],
    "start_frame": 5,
    "end_frame": 9
  }'
```

也接受 `mode`、`output_width`、`output_height`、`target_resolution` / `target_output_resolution` / `output_resolution`（数组或 `{"width":240,"height":180}`）等常用别名。命令行入口也提供 `python3 main.py ...`。

错误码：

- `INVALID_JSON` / `INVALID_PARAMETER`：HTTP 400；
- `RANGE_OUT_OF_BOUNDS`：HTTP 422；
- `RUN_NOT_FOUND` / `FRAME_NOT_FOUND`：HTTP 404；
- `RUN_NOT_COMPLETE` / `FIXTURE_MISMATCH` / `RECORD_CONFLICT`：HTTP 409；
- `INTERNAL_ERROR`：HTTP 500。

所有参数与区间校验都在运行记录创建/修改前完成。非法请求不会改动已有运行或逐帧参数。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖固定种子确定性、全链路质量、SQLite 逐帧参数、局部复用区间、增量/全量逐帧一致、中断恢复一致和 API 非破坏性校验。
