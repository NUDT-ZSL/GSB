# 分镜关键帧一致性工作台

本地、可复现的影视分镜选材工作台。它把分镜自然语言解析为结构化镜头要素，融合角色/场景参考图、风格参考图与显式风格约束，按固定种子逐镜执行潜变量加噪/去噪与解码，输出关键帧序列、风格投影报告、跨镜一致性报告和完整生成日志。

项目不依赖外部模型或网络服务，运行期只需要 Flask、NumPy 和 Pillow。生成器使用确定性潜变量调度与程序化解码器，保证同一输入、配置和种子在重复运行及中断续跑后得到逐像素一致的结果。

## 快速启动

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 仓库已包含固定种子生成的 data/ 样本；需要重建时执行：
python3 scripts/prepare_data.py

# 启动前会自动创建工作区可写的 runtime 与 runtime/outputs 目录
python3 app.py --host 127.0.0.1 --port 5000
```

浏览器打开 `http://127.0.0.1:5000/` 即可使用本地工作台 UI。默认运行目录：

- SQLite：`runtime/workbench.sqlite3`
- 关键帧与报告：`runtime/outputs/<task_id>/`

可用环境变量覆盖：`WORKBENCH_HOME`、`WORKBENCH_DB`、`WORKBENCH_OUTPUT`、`WORKBENCH_DATA`。

## 分镜输入格式

每行一个镜头，竖线分隔 6 个字段：

```text
镜头号 | 景别 | 主体角色 | 动作 | 场景地点 | 情绪标签
```

例如：

```text
镜头 1 | 特写 | 林默 | 推开锈蚀铁门，雨水打在肩头 | 天台 | 紧张
镜头 2 | 中景 | 林默 | 攥紧怀表，目光扫过城市天际线 | 天台 | 警觉
```

以 `#` 或 `//` 开头的行视为注释。所有内容行都会保留，不会静默跳过：

- `SB001_MISSING_SUBJECT`：主体缺失；镜头仍保留并降级为场景参考。
- `SB002_DUPLICATE_SHOT_NUMBER`：镜头号重复；按源行顺序生成唯一内部序号 `shot_001` 等。
- `SB003_MISSING_SHOT_NUMBER`：镜头号缺失。
- `SB004_INVALID_FIELD_COUNT`：字段数不是 6。

样本：

- `data/storyboards/rainy_rooftop.txt`：7 镜完整演示，含尺寸不合格参考与缺失角色参考的降级场景。
- `data/storyboards/edge_cases.txt`：重复镜头号、缺失主体、缺失镜头号、字段不足。
- `data/references/manifest.json`：角色名、场景地点与参考图的映射。

角色参考图尺寸约定为 `512×512`。`周野` 的样本参考图故意为 `200×200`，用于验证降级；`顾遥` 没有角色参考图，用于验证缺失降级。两类降级都会写入报告和生成日志，并记录受影响镜头。

## 配置与条件张量

主配置在 `data/config/generation.json`。关键字段：

```json
{
  "version": "styled-night-v1",
  "resolution": [512, 288],
  "reference_size": [512, 512],
  "weights": {"text": 0.45, "reference": 0.35, "style": 0.20},
  "condition_dim": 32,
  "latent": {"channels": 4, "height": 18, "width": 32, "steps": 10},
  "style": {
    "target_rgb": [34, 78, 92],
    "target_hue_deg": 193.0,
    "luminance_range": [0.18, 0.62],
    "grain_intensity": 0.026
  }
}
```

每个镜头生成一个形状为 `3 × 32` 的统一条件张量：

```text
[ normalize(w_text) * text_vector
  normalize(w_ref)  * reference_vector
  normalize(w_style)* style_vector ]
```

权重从配置读取并先裁剪为非负值，再归一化。报告保存完整张量、分组范数、张量 SHA-256 与向量 SHA-256。调整配置权重后，同一镜头的张量和指纹都会变化；`tests/test_workbench.py` 对此有直接断言。

## 生成与风格处理

每个镜头的种子由“任务种子 + 内部序号 + 镜头号 + 配置版本”确定性派生。潜变量步骤记录在生成日志中，每一步包含噪声调度值、噪声哈希、潜变量哈希和统计量。

落盘约定：

- `raw/shot_XXX.png`：解码后的原始副本，风格投影不会修改它。
- `frames/shot_XXX.png`：施加风格约束投影后的最终关键帧。
- `contact_sheet.png`：关键帧联系表。
- `report.json`：解析、参考、条件、生成、风格、一致性及整段结论。
- `generation_log.json`：输入、配置版本、种子、逐镜步骤、降级原因、哈希与失败镜头。

风格投影会进行确定性色相校正、全像素明度区间校正和目标颗粒注入。报告同时保存：

- 原始帧与投影帧的主色调、明度 `min/max/mean`、`p05/p95`、颗粒强度；
- 超界时的色相偏离、明度范围偏离及是否已校正；
- 校正参数与原始副本保留标志。

## 一致性口径

角色一致性：

- 从每个生成帧的角色框内取固定的中心特征区域；
- 与角色参考图中心特征区域分别计算 `8×8×8` 归一化 RGB 直方图；
- 同角色跨镜镜头对使用 `0.72 * frame_hist_L1 + 0.28 * reference_hist_L1`；
- 输出角色聚合距离、逐镜得分、越界镜头对。单镜角色没有跨镜对时标记为空可评估，不伪造跨镜结论。

色调一致性：

- 从每个最终帧计算饱和度加权的循环主色相；
- 相邻镜头使用循环色相距离，阈值来自配置；
- 全段同时输出普通色相方差 `deg²`、标准差和圆形方差；
- 输出越界相邻镜头对及整段 PASS/REVIEW。

报告可通过以下接口从已落盘帧重新计算，不读取缓存指标：

```bash
curl -X POST http://127.0.0.1:5000/api/tasks/<task_id>/recompute
```

## API

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/health` | 服务、数据库、输出目录与并发度 |
| `GET` | `/api/config` | 当前生成配置与参考清单指纹 |
| `GET` | `/api/sample` | 默认分镜样本 |
| `POST` | `/api/tasks` | 提交任务；支持 `storyboard` 或 `storyboard_path` |
| `GET` | `/api/tasks/<id>` | 查询状态、进度、结论和链接 |
| `GET` | `/api/tasks/<id>/wait?timeout=30` | 有界等待终态 |
| `GET` | `/api/tasks/<id>/report` | 完整一致性报告 |
| `GET` | `/api/tasks/<id>/log` | 完整生成日志 |
| `GET` | `/api/tasks/<id>/frames/<name>` | 最终关键帧 PNG |
| `GET` | `/api/tasks/<id>/raw/<name>` | 原始解码副本 PNG |
| `GET` | `/api/tasks/<id>/contact-sheet` | 联系表 PNG |
| `POST` | `/api/tasks/<id>/recompute` | 从落盘帧重算报告 |
| `POST` | `/api/tasks/<id>/retry` | 重试未完成镜头 |

提交示例：

```bash
curl -X POST http://127.0.0.1:5000/api/tasks \
  -H 'Content-Type: application/json' \
  -d '{
    "storyboard_path": "rainy_rooftop.txt",
    "seed": 20261201
  }'
```

也可直接提交 `"storyboard": "镜头 1 | ..."`。相同规范化分镜、种子、条件配置和参考资源集合会得到同一任务指纹与同一 `task_id`；重复提交返回已有任务，HTTP 状态为 `200`，新任务为 `202`。

## 并发、持久化与续跑

- 任务由 `ThreadPoolExecutor` 执行，固定并发度来自 `concurrency.task_workers`，默认 2。
- 任务元数据、配置版本、种子、解析结果、逐镜状态、像素哈希、结果、报告与结论持久化在 SQLite。
- 服务启动时会把上次进程中断遗留的 `running/queued/interrupted` 任务重新入队。
- 已落盘且像素哈希校验通过的镜头直接复用；未完成镜头重新计算。
- 单镜失败会记录 `GEN001_SHOT_DECODE_FAILED`，其余镜头继续，最终状态为 `completed_with_errors` 并汇总失败清单。

SQLite 表：

- `tasks`：任务指纹、状态、输入、种子、配置、解析结果、报告和日志。
- `shots`：逐镜状态、结果、原始/最终路径与像素哈希。
- `events`：创建、启动、降级、完成、失败、中断与续跑审计事件。

## 验收与测试

```bash
python3 -m unittest discover -s tests -v
python3 scripts/acceptance.py
```

`acceptance.py` 会在两个隔离运行目录中分别执行：

1. 一次性完整生成 7 镜；
2. 生成 3 镜后控制中断，重建服务和 SQLite 连接后续跑。

然后逐项比较：

- `task_id`、`report.json`、`generation_log.json`、联系表 PNG 字节；
- 所有最终帧与原始解码帧逐像素；
- 报告指标是否来自配置阈值、风格是否全部在范围内。

当前样本的验收结果示例：

```json
{
  "passed": true,
  "checks": {
    "task_id_equal": true,
    "report_equal": true,
    "generation_log_equal": true,
    "contact_sheet_equal": true,
    "all_frames_pixel_equal": true,
    "all_raw_frames_equal": true,
    "metrics_recomputable_and_style_valid": true,
    "execution_completed": true
  }
}
```

## 代码结构

```text
app.py                       Flask 开发入口
workbench/
  parser.py                  分镜解析与业务错误码
  references.py              参考图校验、场景降级与清单指纹
  conditioning.py            文本/参考/风格条件张量
  generator.py               确定性潜变量调度与解码
  style.py                   风格测量、投影、原始副本保护
  consistency.py             角色与色调一致性
  database.py                SQLite 持久化
  service.py                 提交、并发、失败隔离、续跑
  reporting.py               确定性报告与生成日志
  artifacts.py               原子落盘与联系表
  web.py                     Flask API 与 UI
data/
  config/generation.json
  references/
  storyboards/
scripts/
  prepare_data.py            固定种子样本生成
  acceptance.py              完整/中断续跑验收
tests/test_workbench.py
```

生成器是本地确定性程序化解码器，不是带训练权重的生成模型；接口和条件张量层已与解码层分离，可在保持固定种子和落盘校验协议的前提下替换为本地模型。
