# 浮游生物显微图像分类压缩流水线

本仓库在完全离线的环境中完成浮游生物显微图像的确定性合成、CNN 分类模型训练、
训练后 int8 动态量化、以原始模型为教师的知识蒸馏微调，以及本地 HTTP 批量推理服务和
压缩部署对比报告。样本不依赖真实历史图像、外部账号或网络站点。

## 环境

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
```

当前环境已验证：Python 3.14、NumPy 2.5、Pillow 13、PyTorch 2.15（CPU）。

## 一键运行

```bash
python3 scripts/run_all.py
```

该命令依次完成：

1. 用固定种子生成训练集与验证集 PNG；
2. 训练并评估原始 CNN 基准模型；
3. 按输出通道对卷积层和全连接层做 int8 对称量化，保存缩放因子；
4. 以基准模型为教师、量化模型为学生做知识蒸馏，最终仍以 int8 形式保存；
5. 启动本地 HTTP 服务，对同一批确定性验证图像做多种批大小的压测；
6. 从 SQLite 实验记录生成 Markdown/JSON 对比报告。

常用参数：

```bash
python3 scripts/run_all.py \
  --seed 20261208 \
  --num-classes 10 \
  --train-per-class 150 \
  --val-per-class 40 \
  --image-size 48 \
  --train-epochs 16 \
  --distill-epochs 8 \
  --benchmark-batches 8
```

## 输出

| 路径 | 内容 |
| --- | --- |
| `artifacts/dataset/train/` | 训练集 PNG 与 `manifest.json` |
| `artifacts/dataset/val/` | 固定验证集 PNG 与 `manifest.json` |
| `artifacts/models/baseline.pt` | 原始浮点 CNN |
| `artifacts/models/quantized_int8.pt` | 训练后 int8 量化模型 |
| `artifacts/models/distilled_int8.pt` | 蒸馏后的 int8 模型 |
| `artifacts/models/*.json` | 模型标识、体积、量化层与评估结果 |
| `artifacts/db/experiments.db` | 实验记录、逐轮训练、压测和逐图推理记录 |
| `artifacts/reports/compression_comparison.md` | 中文压缩部署对比报告 |
| `artifacts/reports/compression_comparison.json` | 报告同源结构化数据 |

## 确定性数据集

`plankton_compression.dataset` 使用 `SeedSequence([master_seed, split, class_id, index])`
为每个样本生成独立随机流。同一组 `seed/num_classes/per_class_counts/image_size` 重复生成时：

- 每张 PNG 的像素字节完全一致；
- `manifest.json` 字节完全一致；
- `dataset_id` 与 `manifest_sha256` 完全一致。

图像内容由类别相关的纹理和亮度图案构成（环形、椭圆、螺旋、网格、丝状等），并在 PNG
的 `tEXt` 元数据中嵌入 `plankton_class_id`、`plankton_class_name`、`plankton_sample_id`
等真实标签字段。验证集清单包含每张图的路径、SHA256、类别编号与类别名称。

## 压缩实现

- 基准：读取 `baseline.pt`，在验证集上逐张推理，记录准确率、平均单张延迟和权重文件字节数。
- 量化：对 `Conv2d` 与 `Linear` 的权重按输出通道计算对称缩放因子，权重存为 `int8`；
  文件同时保存每层的 `weight_scale`，偏差保持 `float32`。推理时在反量化路径上恢复浮点权重。
- 蒸馏：量化模型反量化后作为学生初始化；训练时对权重做 per-channel fake quantization，
  使用 straight-through estimator；损失为温度软化教师分布的 KL 散度与硬标签交叉熵的加权和。
  逐轮记录训练损失与验证准确率，选择验证准确率不劣化时训练损失更低的轮次，再重新导出 int8 权重。

## HTTP 推理服务

启动蒸馏后的 int8 模型服务：

```bash
python3 scripts/serve.py \
  --model-path artifacts/models/distilled_int8.pt \
  --db-path artifacts/db/experiments.db \
  --host 127.0.0.1 \
  --port 8765 \
  --max-batch-size 16
```

健康检查：

```bash
curl http://127.0.0.1:8765/v1/health
```

批量请求体使用 JSON，`images` 为 base64 PNG 列表。每项可以是字符串，也可以是带
`filename` 的对象：

```json
{
  "request_id": "night-20261208",
  "images": [
    {"filename": "001.png", "image_base64": "<base64>"},
    {"filename": "002.png", "image_base64": "<base64>"}
  ]
}
```

服务也接受标准 `multipart/form-data`（便于 `curl -F` 直接提交文件）；文件部件会被
当作 PNG 图像读取，可选表单字段 `request_id` 用作回溯标识。

成功响应包含批次标识、图像张数、批次处理耗时，以及每张图的类别编号、类别名称、
置信度与可回查的 SQLite `record_id`：

```json
{
  "ok": true,
  "request_id": "night-20261208",
  "batch_id": "…",
  "model_id": "distill-int8-…",
  "image_count": 2,
  "batch_processing_ms": 1.42,
  "results": [
    {"index": 0, "class_id": 3, "class_name": "radiolarian", "confidence": 0.98, "record_id": 101, "filename": "001.png"},
    {"index": 1, "class_id": 0, "class_name": "diatom_chain", "confidence": 0.97, "record_id": 102, "filename": "002.png"}
  ]
}
```

按夜次批量提交本地图像目录：

```bash
python3 scripts/submit_batch.py \
  --url http://127.0.0.1:8765 \
  --images batch_20261208/*.png \
  --chunk-size 8
```

### 业务错误码

服务对整批做前置校验，非法批次不会产生部分推理记录，进程继续处理后续合法批次。

| HTTP | 错误码 | 触发条件 |
| ---: | --- | --- |
| 400 | `EMPTY_REQUEST` | 请求体为空 |
| 400 | `INVALID_JSON` | 请求体不是合法 JSON |
| 400 | `EMPTY_BATCH` | `images` 缺失或为空数组 |
| 413 | `BATCH_TOO_LARGE` | 批内张数超过 `--max-batch-size` |
| 422 | `IMAGE_SIZE_MISMATCH` | 图像尺寸与模型输入不符 |
| 422 | `INVALID_IMAGE` | base64 或图像格式无法解码 |
| 404 | `NOT_FOUND` | 未知端点 |
| 500 | `INTERNAL_ERROR` | 意外内部错误；服务不退出 |

## 压测与报告

`scripts/benchmark.py` 通过真实 HTTP 接口对基准、量化、蒸馏模型分别以批大小
`1/4/8/16` 压测，每批耗时、吞吐量、批次延迟 P50/P95/P99 与单图延迟分位数写入
`benchmark_records`。`config_id` 标识压缩配置与批大小，支持跨实验比较。

报告固定读取同一 `dataset_id` 与同一 `manifest_sha256` 的三个阶段记录；若验证集不一致会
拒绝生成报告。报告包含：

- 三阶段准确率、平均单张延迟、模型体积；
- 相对基准的精度变化/损失、体积压缩比例与延迟加速比；
- 蒸馏相对量化模型的精度恢复量；
- 各阶段模型标识、文件路径与验证集清单；
- 批量压测吞吐量与延迟分位数；
- 采样船部署配置建议。

## 测试

```bash
pytest -q
```

测试覆盖：固定种子图像逐字节一致、PNG 标签、int8 存储与缩放因子、三阶段指标与报告一致、
HTTP 批量成功响应与四类错误码、错误后服务继续可用、压测指标持久化。
