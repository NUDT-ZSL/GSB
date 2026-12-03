# 步道巡检缺帧补全工作台

本地、纯 NumPy 实现的确定性工作台：构造巡检视频样本 → 定位缺帧段 → 融合外观/光流条件潜变量 →
按固定步长生成并解码补全帧 → 光流方向/纹理连续性评分与异常标记 → 持久化补全段索引并支持按原视频时刻回查。

## 环境与启动

```bash
# 依赖（当前 WSL Ubuntu 的 Python 3.14 环境已预装；如需重建环境）
python3 -m pip install -r requirements.txt

# 启动业务接口模块（uvicorn 加载 app.main:app）
./run.sh                 # 默认 127.0.0.1:8000
# 或：PORT=8011 ./run.sh
# 或：python3 -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

打开 <http://127.0.0.1:8000/> 可使用内置复核面板；交互式 API 文档见 `/docs`。
运行前无需预置数据：调用生成接口后会在 `data/datasets/` 下构造确定性样本，索引写入
`data/index/completion_index.json`（仓库内文件，原子更新，重启服务后仍可回查）。

## 一键验收

```bash
python3 scripts/acceptance.py     # 74 项检查，覆盖题面 8 条业务要求与验收要点
python3 scripts/api_smoke.py      # 启动 uvicorn、走 HTTP、重启验证索引持久化
python3 -m pytest tests/ -q      # 核心单元测试
```

`scripts/acceptance.py` 会生成 `demo / short / long / turn_stress` 四个确定性样本并写满真实索引，
报告输出到 `data/acceptance_report.json`。

## HTTP 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/v1/health` | 健康检查与索引段数 |
| POST | `/api/v1/datasets/generate` | 确定性生成视频/掩码/真值；body 见 `app/schemas.py` |
| GET | `/api/v1/datasets` | 已生成数据集列表 |
| GET | `/api/v1/datasets/{dataset_id}` | 数据集元信息与掩码区间 |
| POST | `/api/v1/masks/validate` | 校验 `[[start,end],...]` 区间 |
| POST | `/api/v1/inspections` | 对数据集执行定位+补全+评分+双次一致性+独立光流核准 |
| GET | `/api/v1/index?dataset_id=` | 持久化索引（完整记录） |
| GET | `/api/v1/segments/at-time?time_sec=0.75` 或 `frame=25` | 按原视频时刻/帧号查询全部记录 |
| GET | `/api/v1/segments/{segment_id}` | 单个补全段全部记录 |
| POST | `/api/v1/segments/{segment_id}/reverify` | 用参数快照重跑并比对首不一致帧 |
| GET | `/api/v1/segments/{segment_id}/flow-crosscheck` | 查看 LK 与独立块匹配光流的逐帧核准 |

示例：

```bash
curl -s -X POST http://127.0.0.1:8000/api/v1/datasets/generate \
  -H 'Content-Type: application/json' \
  -d '{"seed":20261204,"scenario":"demo"}'

curl -s -X POST http://127.0.0.1:8000/api/v1/inspections \
  -H 'Content-Type: application/json' \
  -d '{"dataset_id":"ds_20261204_ef1053d9e94f"}'

curl -s 'http://127.0.0.1:8000/api/v1/segments/at-time?time_sec=2.3'
```

## 业务错误码

| 错误码 | HTTP | 触发条件 |
| --- | --- | --- |
| `MASK_INVALID_FORMAT` | 400/422 | 掩码/区间格式非法 |
| `MASK_INTERVAL_OVERLAP` | 422 | 缺帧区间重叠 |
| `MASK_INTERVAL_REVERSED` | 422 | 起止颠倒 |
| `MASK_FRAME_OUT_OF_RANGE` | 422 | 区间越界 |
| `PARAM_INVALID` / `REQUEST_VALIDATION_ERROR` | 422 | 参数非法 |
| `DATASET_NOT_FOUND` | 404 | 数据集不存在 |
| `SEGMENT_NOT_FOUND` | 404 | 索引段不存在 |
| `REF_FRAMES_INSUFFICIENT` | 422 | 前后设定参考帧不足/被掩码 |
| `LONG_BRANCH_PARAMS_MISSING` | 422 | 长缺帧分支 `long_step` 缺失 |

非法掩码在任何写入前被拒绝；单个补全段的业务拒绝只记录在响应 `failures` 中，
已成功的其他段立即落盘，不会回滚（验收脚本含混合批次与索引字节不变断言）。

## 算法与模块

- `app/generator.py` + `app/render.py`：固定种子的确定性路面渲染（纯色沥青基色、斑驳斑块、
  颗粒、树影簇、静态坑槽、带边框/标记的移动前景块），按区间写 0/1 掩码，缺帧槽位为黑场占位；
  `truth.json` 独立记录每段起止帧与前景块真实运动向量。**定位与补全代码不读取 `truth.json`**。
- `app/detect.py` + `app/imaging.py`：逐帧拉普拉斯方差清晰度、逐边 RGB 帧间绝对差均值；
  掩码游程 + 分数剖面确认/吸附边界，输出起止、长度、前后参考帧编号；`length > short_gap_max(=4)`
  标为 `long`，否则 `short`。
- `app/features.py`：4×4 分块×3 通道×8 bin 颜色直方图（384 维）+ 4×4 分块 8 向梯度方向直方图
  （128 维）；金字塔 Lucas-Kanade 光流（`app/flow.py`）聚合前景支持区运动，并以前景块连通域
  位移做稳健锚定；输出 `v_before/v_after/v_cross/v_fused`。
- `app/fuse.py`：种子派生的固定随机投影把外观/运动描述映射到 16 维潜嵌入，按
  `w_appearance=0.6 / w_motion=0.4` 融合；结构化潜变量含路面/块颜色、尺寸、锚点与速度；
  `propagate_latents` 按 `short_step=1` / `long_step=2` 分步推移并插值到每个缺帧；
  `decode_frames` 用同一确定性渲染器解码（像素为 uint8，且落在完好帧取值范围内）。
- `app/score.py`：逐帧计算相邻重建帧光流方向角（含与前后完好侧翼证据的直接比对、
  零运动缺失惩罚）与纹理连续性距离（方向直方图 + 拉普拉斯/梯度统计）；超过
  `angle_tol_deg=20°` 或 `texture_diff_threshold=0.30` 标记异常；整段裁决 `pass/suspicious`。
- `app/reference_flow.py`：独立的稠密全搜索 SAD 块匹配光流（不同算法族）；
  每次补全后用它对同一批补全帧重算评分并逐帧比对（角度差 ≤5°、异常标记一致为核准通过）。
- `app/pipeline.py`：每段执行两次完整补全做逐项一致性比对；`reverify_segment` 用索引中的
  参数快照与已保存补全帧重跑，`compare_completions` 定位首个不一致帧并输出差异摘要。
- `app/store.py`：`data/datasets/<id>/`（`frames.npy/mask.npy/meta.json/truth.json`）、
  `data/records/<segment_id>.json`、`data/outputs/<segment_id>_completed.npy` 与
  `<dataset_id>_reconstructed.npy`、`data/index/completion_index.json`（原子写）。

## 典型验收结果（默认种子 20261204）

- `demo`：短段 [7,8]（step=1）与长段 [22,27]（step=2）均裁决可信、无异常；
  补全帧与生成器干净真值渲染**逐像素一致**，独立块匹配光流相对真值向量偏差 0.0 px。
- `short` / `long` 单场景：分支正确，同样逐像素恢复、真值偏差 0。
- `turn_stress`：长段 [14,20] 内前景块反向，线性补全无法预测转向；评分在与前后完好帧
  证据冲突的接合帧 14、20 标出异常，裁决 `suspicious`，两种光流实现标记完全一致。
- 同种子重复生成的 `frames.npy / mask.npy / truth.json` 哈希逐字节相同；
  同参数重复补全的帧、评分、异常标记逐项一致。

## 可调参数（`CompletionParams` / API `params`）

`seed, fps, ref_before, ref_after, short_gap_max, short_step, long_step(可 null),
angle_tol_deg, texture_diff_threshold, w_appearance, w_motion, flow_levels,
flow_window, fg_color_dist, sharp_low_ratio, frame_diff_threshold`。
参数快照随每个索引段保存，`reverify` 严格使用该快照，保证离线复核可复现。
