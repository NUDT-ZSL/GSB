# WaferPack 分层工艺演示编码工程

本工程从零生成一套确定性的晶圆级封装/倒装焊工艺演示序列，并完成逐层掩蔽、活动性分析、拉格朗日率失真分配、独立层码流、整帧重组以及版本修订后的局部重编与逐像素核验。

## 环境与运行

依赖只有 NumPy。仓库内已准备 `.venv`；重新建立时可使用：

```bash
uv venv --seed .venv
uv pip install --python .venv/bin/python -r requirements.txt
```

若本机 `venv` 模块可用，也可使用标准方式：

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

一键生成、编码、修订、核验并运行单元测试：

```bash
./run_demo.sh
```

也可以只运行完整处理链：

```bash
.venv/bin/python -m waferpack all --root .
```

可选预算覆盖：

```bash
.venv/bin/python -m waferpack encode --root . --budget-bytes 470000
```

不指定预算时，预算取“全部层达到最低质量要求的最小可行字节数”和“质量目标需求字节数的 91%”二者较大值；具体值写入 `outputs/base/rate/budget_plan.json`。

## 样本内容

- 分辨率 `160 x 120`，整数 RGB，`30` 帧，`5 fps`，固定种子 `20261130`
- 三个镜头：帧 `0-9`、`10-19`、`20-29`
- 三个工艺层：
  - `0 metal_interconnect`：金属互连与细密栅线
  - `1 dielectric`：大面积平坦介质层
  - `2 passivation`：钝化层与开口/边缘
- 原始帧、逐层目标、版图多边形、相机位姿、调色板、混合权重和掩蔽真值均由生成器写入 `project/`
- 生成后，掩蔽、分析、编码和修订流程只读取这些本地文件

## 处理链

1. `generate`：按固定种子生成版图、逐帧相机位姿、RGB 帧、逐层目标、掩蔽与层标签真值。
2. `masks`：在世界坐标多边线上应用逐帧位姿，按像素中心 `(x+0.5, y+0.5)` 做 even-odd 栅格化；输出逐层面积序列、层号索引图与面积跳变事件。
3. `analyze`：在每层掩蔽内统计梯度活动度，并对掩蔽块做 `8x8` 整数 Walsh-Hadamard 变换，统计 AC 能量与失真敏感度。
4. `encode`：对每个“层-镜头”单元试验整数量化步长，使用真实层码流字节数，在总预算与每层 PSNR 下限约束下做拉格朗日搜索。调色板颜色作为块内预测，残差经 WHT、量化和熵压缩后写入层码流。
5. `reconstruct`：每层码流包含掩码、PPS、调色板和残差，可单独解码；整帧按层号升序做权重混合，并分别用聚合路径与逐层独立路径解码比对。
6. `revise`：根据 PPS 中的调色板版本和混合权重版本圈定受影响的层与连续帧片段；只重编这些片段，其余层码流逐字节复用。
7. `verify`：用独立射线穿越栅格器和独立 WPL1 解析/反变换器复核掩蔽边界、层码流、预算与 RDO、单层区域混合一致性、复用清单以及局部/全量重编结果。

## 主要输出

- `project/`：确定性输入工程
  - `frames.npy`、`layer_targets.npy`
  - `layout.json`、`revision.json`
  - `ground_truth/masks.npy`、`ground_truth/labels.npy`
- `outputs/base/masks/`
  - `mask_area_sequence.csv`：逐帧逐层连续面积序列
  - `mask_index.npy`：逐帧层号索引
  - `mask_jumps.csv`：面积跳变帧与层
- `outputs/base/analysis/`
  - `activity_frames.csv`、`activity_shots.csv`：纹理活动度与失真敏感度
- `outputs/base/rate/`
  - `candidates.csv`：各层各镜头候选量化步长的真实码率与质量
  - `allocation.csv`、`budget_plan.json`：最终分配、预算与拉格朗日参数
  - `layer_accounting.csv`、`fallbacks.json`：逐层码率账目、回退量化建议与预计节省字节
- `outputs/base/streams/layer_XX/TTTTTT.wpl`：可独立解码层码流
- `outputs/base/decode/`
  - `decoded_frames.npy`、`decoded_layers.npy`
  - `layer_psnr_ssim.csv`、`quality_violations.csv`
  - `reconstruction_report.json`
- `outputs/revised/`
  - `source/affected_segments.json`：受版本影响的层与帧片段
  - `reuse_manifest.csv/json`：复用/重编清单和 SHA-256
  - `streams_partial/`、`streams_full/`
  - `decoded_frames_partial.npy`、`decoded_frames_full.npy`
  - `revision_report.json`：逐像素比较与首个不一致位置
- `outputs/verification.json`：全部独立验收检查
- `outputs/summary.json`：汇总报告

## 层码流格式

每个 `.wpl` 文件由以下部分构成：

1. 魔数 `WPL1` 与 4 字节头部长度
2. JSON 层参数集（PPS）
3. zlib 压缩的逐像素掩码
4. zlib 压缩的调色板索引与量化 WHT 系数

PPS 至少记录 `layer_id`、`timestamp_ms`、`qstep`、`palette_version`、`blend_version`、完整调色板、混合 alpha、背景色、块大小以及载荷长度/CRC。解码任一文件时不需要读取同帧其他层码流。

单独解码示例：

```bash
.venv/bin/python -m waferpack decode-layer \
  --stream outputs/base/streams/layer_00/000000.wpl \
  --output outputs/one_layer.npz
```

## 修订示例

`project/revision.json` 定义 revision 2：

- 层 `0` 金属调色板在帧 `16-23` 更新
- 层 `1` 介质层混合权重在帧 `10-19` 更新
- 层 `2` 钝化层调色板在帧 `26-29` 更新

因此共 `22` 个层码流需要重编，其余 `68` 个逐字节复用。局部重编与全量重编解码出的 30 帧在全部像素上一致；报告会明确给出该结论，若不一致则记录首个不一致帧的时间戳、候选所属层和像素坐标。

## 验收与测试

```bash
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m waferpack verify --root .
```

`verify` 当前检查项：

- 生成器栅格化、生产栅格化与独立射线穿越参照逐像素一致
- 每个独立 WPL1 码流的分块数、掩码、PPS 与参照解码结果一致
- 最终量化分配不超总预算，满足层质量下限，并在候选网格上满足拉格朗日最优条件
- 聚合解码与逐层独立解码完全一致，单层独占区域混合完全一致
- 复用码流字节及 SHA-256 不变，局部重编与全量重编整帧逐像素一致
