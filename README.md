# 口腔修复影像归档与压缩失真评估

面向技师与临床医生的义齿形态设计归档工具：固定种子合成牙列样本、按牙位
特征点仿射配准融合、JPEG/PNG/WebP 多格式编码、边缘法向偏差与分区画质度量、
块效应/振铃定位、临床阈值优选，以及局部分块重编码一致性校验。全程本地运行，
不访问网络或外部服务。

## 环境准备（WSL Ubuntu / Linux）

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python -c "from PIL import features; print(features.check('webp'))"  # 须输出 True
```

若系统 Python 缺少 `ensurepip`（本环境即如此），可先建 `--without-pip` 虚拟环境，
再用已有 pip 以 `--target=.venv/lib/python3.14/site-packages` 引导安装，随后
`pip install -r requirements.txt` 即可。

## 配置参数

样例配置见 `configs/example.json`，所有输入均为本地 JSON：

- `seed`：样本随机种子，取值 `[0, 2^32)` 的整数；同种子同参数逐字节复现。
- `sample`：照片/设计画布尺寸、牙位数、边缘厚度、噪声 sigma。
- `outlier`：特征点离群注入数量、偏移像素与独立种子，用于检验残差敏感性。
- `encoding`：编码组合列表。JPEG `quality∈[1,95]`、WebP `quality∈[1,100]`、
  PNG `compress_level∈[0,9]`。
- `thresholds`：临床阈值，含边缘法向偏差上限 `max_edge_normal_dev_px` 与
  边缘/牙龈/平坦三区 SSIM 下限。
- `incremental`：局部修改矩形 `rect_xywh=[x,y,w,h]` 与增量重编码参数。
- `output_dir`：本地归档输出目录。

## 运行方式

命令行（一次产出全部影像与报告）：

```bash
.venv/bin/python -m dental_archive.cli run --config configs/example.json
# 或覆盖种子/输出目录
.venv/bin/python -m dental_archive.cli run --config configs/example.json \
    --seed 42 --output-dir artifacts/seed42
bash scripts/run_example.sh
```

可集成组件（直接 import 包 API）：见 `scripts/integration_example.py`，
核心入口为 `dental_archive.run_pipeline(config_path, overrides)`。

## 输出结构

所有产物先写入临时目录，全部成功后原子替换到 `output_dir`，任何业务错误都不会
留下半成品：

- `samples/`：口内照片、设计图、备牙边缘掩码、融合归档底图、融合掩码、
  `analytic_truth.json`（边缘折线、形态测量值、区域编号、真值仿射、特征点）。
- `encoded/`：真实写盘的 JPEG/PNG/WebP 文件，体积以磁盘字节数为准。
- `reports/volume_table.json`：每组合字节数、MSE、最大逐像素误差、文件 SHA256。
- `reports/registration.json`：仿射矩阵/逆矩阵、逐点残差与离群统计、网格对齐标记。
- `reports/edge_and_zone_report.json`：独立重提取边缘的法向偏差与三区 PSNR/SSIM。
- `reports/artifacts_<combo>.json`：`block_boundary` 与 `ringing_band` 两类
  互斥记录，含坐标 bbox、方向、区域编号与失真强度。
- `reports/selection_decision.json`：优选、次选与带具体越阈指标的拒绝原因。
- `reports/incremental_reencode.json` + `incremental_diff_mask.png`：受影响块
  清单、与全量重编码的逐像素差异及一致性结论。
- `reports/pixel_error_<combo>.npz`：逐像素误差数组。

## 关键设计约束

- 确定性：所有随机量来自按种子派生的 `numpy PCG64`，子系统使用独立派生流；
  不同种子的牙位与边缘参数独立抽取，无法相互推断。
- 像素对齐：底图双线性反向扭曲、掩码最近邻反向扭曲，共用同一整数像素网格，
  不存在半像素错位。
- 独立边缘度量：解码图在照片侧真值掩码邻域内做暗带重心亚像素定位，真值仅用于
  限定搜索窗口，不直接复用编码前位置。
- 失真分类：`block_boundary` 仅统计 JPEG 8×8 网格线上的周期性边界；
  `ringing_band` 统计锐利边缘邻域振荡并显式排除块网格线，两类记录互斥。
- 增量重编码：修改矩形外扩到其触及的全部 8×8 块边界，仅重编码该块对齐矩形；
  JPEG 采用 4:4:4 子采样保证块独立，贴回结果与全量重编码逐像素一致。

## 业务错误码

非法输入以稳定错误码退出（CLI 退出码 2），且不产生归档目录：

| 错误码 | 含义 |
| --- | --- |
| E1001 | 配置文件无法解析 |
| E1002 | 种子非法 |
| E1003 | 数值参数越界（如质量因子） |
| E1004 | 掩码/影像尺寸与底图不符 |
| E1005 | 特征点数量或坐标非法 |
| E1006 | 编码器不支持或写盘失败 |
| E1007 | 临床阈值配置非法 |
| E1008 | 输出目录/文件 IO 错误 |

## 验收测试

```bash
.venv/bin/python -m unittest discover -s tests -v
```

覆盖：同种子逐字节一致、异种子真值隔离、离群残差、掩码网格对齐、真实文件体积与
回读、无损 PNG 零误差、独立边缘提取、两类失真互斥、阈值优选可复现、增量与全量
重编码逐像素一致，以及非法参数/尺寸的业务错误码与无半成品输出。
