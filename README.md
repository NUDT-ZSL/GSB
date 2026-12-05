# 潜水训练多机位编排工作台

本工程实现一套可重复运行的本机工作台，用于把池边、水下手持和广角三路独立素材
对齐到统一时间线，并按潜水手势词汇生成带遮挡安全约束的教学片段。所有输入媒体、
真值、估计结果、布局和渲染缓存都可以由固定整数种子重新生成。

## 快速开始

要求 Python 3.10+、NumPy 和 Flask：

```bash
python -m pip install -r requirements.txt
python generate_samples.py --seed 20240601
python app.py
```

`app.py` 默认在 `http://127.0.0.1:5000` 提供布局调整与工程查看接口。如果
`projects/seed_20240601` 尚不存在，启动时会自动构建工程；如果 `data` 尚不存在，
也会自动生成默认种子素材。也可以显式构建：

```bash
python app.py build --seed 20240601
python app.py report
python app.py verify
```

## 时间模型

统一时间以池边机为参考锚点。每台机位使用一阶时钟模型：

```text
unified_time = start_offset + clock_rate * camera_local_time
```

音频统一为 48 kHz 整数 tick，视频统一为 30 fps 整数 tick。素材中的每一帧在首行
内嵌 24 位帧号和 3 位机位号；分析器实际解码该二进制时码，而不是依赖 sidecar 文件。
打板事件由归一化互相关峰值配对，主峰置信度与回声时延同时写入工程，低置信度峰值
会在配对前被过滤。

## 生成结果

`python generate_samples.py --seed 20240601` 生成：

- `data/cameras/<camera>/frames/frame_*.ppm`：带内嵌时码的 RGB 帧序列。
- `data/cameras/<camera>/audio.wav`：48 kHz、16-bit PCM、单声道音轨，包含打板主峰、
  回声副本、口令声和确定性底噪。
- `data/cameras/<camera>/masks.npy`：逐帧二值遮挡掩码。
- `data/annotations.json`：以各源机位本地时码书写的手势片段标注。
- `data/truth.json` / `data/truth.csv`：起录偏移、时钟速率、漂移、打板/口令/手势时刻
  和逐机位对真值。
- `data/checksums.json`：全部生成文件的 SHA-256。对同一目录重复执行同一命令，文件
  字节与校验和一致。

`projects/seed_20240601/project.json` 持久化：

- 逐机位估计、逐机位对及逐段一阶漂移参数和残差表。
- 统一帧时间基、三路同步音轨及重采样后打板位置核验。
- 逐片段统一时间边界、口令起始、手势起始帧、同步误差。
- 画中画/字幕布局、逐帧遮挡重叠像素与覆盖率、不达标原因。
- 片段工程内帧层、同步音频和逐帧 PNG 渲染缓存。

统一帧时间基另存为 `projects/<project>/timebase.json`，其中包含每台机位帧按重映射
tick 排序后的序列，以及每个统一帧在三路中的最近源帧。

## 命令行

```bash
# 构建并渲染工程
python app.py build --seed 20240601

# 打印估计、片段、布局和不合规摘要
python app.py report

# 从已持久化工程离线重渲染，不再读取 data/
python app.py render --segment S03 --output /tmp/S03-render

# 修订手持机：起录偏移 +8 ms，漂移 +12 ppm
python app.py revise \
  --camera handheld --offset-delta-ms 8 --drift-ppm-delta 12

# 真值、遮挡、音轨脉冲位置、离线渲染一致性和修订一致性验收
python app.py verify

# 重新生成两次并比较全部文件字节校验和
python app.py determinism

# 端到端测试
pytest -q
```

修订命令会先确定受影响机位对和片段，只重建这些片段的帧层、布局和渲染；同时用
临时全量工程逐片段逐字段核对。报告中的 `reused_segments`、`recomputed_segments`
和 `consistency` 明确给出局部重算范围与一致性结论。

## HTTP 接口

- `GET /api/projects`：列出工程。
- `GET /api/projects/<name>`：工程摘要。
- `GET /api/projects/<name>/segments/<id>`：完整片段数据。
- `PUT /api/projects/<name>/segments/<id>/layout`：调整字幕或画中画。
- `POST /api/projects/<name>/segments/<id>/render`：从工程内层文件重渲染。
- `POST /api/projects/<name>/revisions`：修订单机位并执行增量一致性核验。
- `POST /api/projects/build`：按种子构建工程。
- `GET /api/projects/<name>/segments/<id>/frames/<index>`：读取已渲染 PNG 帧。

布局调整示例：

```bash
curl -X PUT http://127.0.0.1:5000/api/projects/seed_20240601/segments/S01/layout \
  -H 'Content-Type: application/json' \
  -d '{"subtitle":{"x":20,"y":6,"width":600,"height":34}}'
```

不安全布局不会被静默接受为合格：接口会返回新的遮挡覆盖率，并把
`subtitle_occlusion_nonzero` 等原因写入片段评估和不达标清单。

## 验收要点

`python app.py verify` 检查：

- 逐机位偏移误差不超过 2 ms、漂移误差不超过 5 ppm。
- 逐机位对偏移/漂移与真值一致，打板主峰置信度不低于 0.15。
- 统一片段边界与真值误差不超过 2 ms，且相邻片段边界连续。
- 重采样音轨中全部打板脉冲距估计统一位置不超过 2 ms。
- 每帧字幕矩形与遮挡掩码重叠像素为零，画中画与主画面最小内缩间距满足约束。
- 从 `project.json` 和工程内帧层离线重渲染的逐帧 SHA-256 与首次渲染一致。
- 已记录修订的局部重算结果与全量重算逐字段一致。

测试会实际生成、构建、重渲染并完成一次单机位增量修订，不依赖人工准备文件。
