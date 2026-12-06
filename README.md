# NightFusion：夜间街景多帧配准融合与可见性核验

NightFusion 是一个可在本机反复运行的确定性工具链，面向低照度街区照明普查。它从固定整数种子生成的多帧夜间街景出发，完成特征匹配、单应估计、重叠残差剔除、曝光/清晰度加权融合、拖影告警、灯光光晕估计和区域可见性分级，并持久化每轮贡献账目与增量重算结果。

## 环境准备

项目要求 Python 3.10 或更高版本，依赖 NumPy、SciPy 与 OpenCV。推荐使用隔离环境：

```bash
python3.10 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip install -e .
```

也可以使用 `uv`：

```bash
uv python install 3.10
uv venv --python 3.10 .venv
source .venv/bin/activate
uv pip install -r requirements.txt
uv pip install -e .
```

代码只使用 Python 3.10 可用语法；当前容器若已安装更高版本 Python，也可直接运行。

## 仓库内容

```text
nightfusion/
  generator.py      固定种子场景、单应/模糊/曝光/内参/运动前景真值生成
  features.py       CLAHE + ORB 图像金字塔多尺度角点、双向比值匹配
  registration.py   RANSAC 单应、ECC 细化、重投影与重采样残差
  fusion.py         局部直方图曝光评分、拉普拉斯清晰度、归一键合与拖影
  region_analysis.py 分块对比度/有效帧 SNR、可见性分级与光晕
  pipeline.py       全量/增量流水线、缓存与逐像素比对
  persistence.py    SQLite 账目
  cli.py            generate / run / incremental / evaluate / diagnose
samples/night_street_seed_1042/
                  640×480、7 帧固定种子样本及真值
tests/              确定性、精度、归一化和增量一致性测试
```

## 生成样本

仓库已包含 `samples/night_street_seed_1042`。重新生成完全相同的样本：

```bash
python -m nightfusion generate \
  --out samples/night_street_seed_1042 \
  --seed 1042 --frames 7 --width 640 --height 480 --block-size 80
```

样本清单 `manifest.json` 中每帧内嵌：

- `homography_to_reference` 与 `homography_ref_to_frame` 单应真值；
- 快门、ISO、增益、相对曝光和 EV；
- 运动模糊角度、长度与完整核；
- 相机内参初值；
- 参考坐标下的运动前景掩码与外接框。

`truth/` 还保存无噪声参考图、暗区掩码、灯光光晕真值、区域人工分级图和逐帧前景掩码。所有随机过程均由固定整数种子驱动。

## 全量配准融合

```bash
python -m nightfusion run \
  --input samples/night_street_seed_1042 \
  --output outputs/night_street_seed_1042
```

输出目录的主要文件：

| 文件 | 内容 |
| --- | --- |
| `fused.png` / `fused.npy` | 16 位融合底图及浮点数组 |
| `weights.npz` | 逐帧逐像素归一化权重，`weight_sum` 可核验和为一 |
| `frames/<id>_weight.png` | 每帧权重可视化 |
| `frames/<id>_aligned.png` | 每帧配准到参考帧后的灰度图 |
| `registration.json` | 单应、内点索引、重投影误差、重叠残差、可疑框 |
| `matches.json` | 每帧候选匹配数量与逐点坐标清单 |
| `ghost_mask.png/.npy` | 拖影告警掩码 |
| `ghost_confidence.npy` | 拖影置信度 |
| `regions.json` | 分块分级、逐帧权重占比、拖影置信度、光晕和不达标清单 |
| `diagnostics.html/.json` | 人可读诊断视图与机器可读诊断 |
| `nightfusion.sqlite3` | 每轮参数、逐帧账目与区域结论的持久化 |
| `run_state.npz` | 增量重算所需的已配准帧、有效掩码和基础权重缓存 |

终端会打印可疑帧、拖影数量、区域分级计数。权重在任一有效像素处满足：

```text
sum_i(w_i(x, y)) = 1
```

曝光参数先验、局部直方图曝光适宜性、拉普拉斯清晰度按配置幂次组合；被重叠灰度残差判为可疑的帧直接置零，不参与后续归一化与融合。

## 验收与真值核对

```bash
python -m nightfusion evaluate \
  --dataset samples/night_street_seed_1042 \
  --run outputs/night_street_seed_1042
```

该命令核对：

- 估计单应与生成器内嵌真值的四角平均/最大误差；
- 权重逐像素归一化误差；
- 拖影掩码与运动前景真值的重叠精度、召回及每个告警落点；
- 区域三级分级与人工标注的一致率。

正式样本当前验收结果：单应平均角点误差约 `0.73 px`、最大约 `2.53 px`，权重归一化最大误差约 `3e-7`，区域分级 `48/48` 一致；拖影掩码相对真实运动前景的精度约 `0.63`、召回约 `0.56`，告警落点全部或大部分与真实运动区域相交。

## 逐帧与区域诊断

```bash
python -m nightfusion diagnose \
  --run outputs/night_street_seed_1042 \
  --region R0307
python -m nightfusion list-regions --run outputs/night_street_seed_1042
```

区域查询同时给出该区域各帧贡献权重、全局权重、重叠残差、内点数、拖影置信度及因果提示：

- `motion_or_occlusion`：所有参与帧通过几何残差检查，时间不一致更可能来自运动物体或遮挡；
- `registration_error_possible`：存在配准可疑帧，应先查看对应单应、内点数和可疑矩形。

## 新增一帧后的增量重算

先在样本副本中追加一个确定性帧（不改动原样本）：

```bash
cp -a samples/night_street_seed_1042 /tmp/nightfusion_append
python -m nightfusion generate --out /tmp/nightfusion_append --append
python -m nightfusion incremental \
  --input /tmp/nightfusion_append \
  --previous outputs/night_street_seed_1042 \
  --output /tmp/nightfusion_incremental
```

增量模式从 `run_state.npz` 复用旧帧的配准图、有效掩码与基础权重，只重新处理新增帧，并只重算被新增帧有效像素覆盖的区域。随后自动执行一次独立全量重算，输出：

- `diff_pixels`：超过容差的差异像素数；
- `max_abs_difference` / `mean_abs_difference`；
- `primary_difference_region` 与差异区域排序；
- 区域分级差异；
- 新增帧前后暗区的等级、局部对比度和有效 SNR 变化，用于判断新增帧是否改善暗区可见性。

增量结果应满足 `diff_pixels=0` 且 `levels_match=true`。

## 可配置参数

完整参数见 `nightfusion/config.py`，也可传 JSON 或命令行覆盖：

```bash
python -m nightfusion run \
  --input samples/night_street_seed_1042 \
  --output outputs/tuned \
  --config examples/fusion_config.json \
  --set sharpness_beta=1.25 \
  --set residual_p95_threshold=0.16
```

关键参数：

- `exposure_alpha` / `sharpness_beta`：融合权重幂次；
- `match_ratio`、`ransac_threshold_px`：匹配与单应鲁棒阈值；
- `residual_mean_threshold`、`residual_p95_threshold`：可疑帧灰度残差阈值；
- `ghost_diff_threshold`、`ghost_confidence_threshold`：时间不一致与拖影告警阈值；
- `dark_luma_threshold`、`contrast_*_threshold`、`snr_*_threshold`：暗区三级分级；
- `lamp_core_threshold`、`lamp_halo_excess_threshold`：灯光核心与梯度扩散光晕阈值。

## 测试

```bash
pytest
```

测试覆盖固定种子可重复性、内嵌真值字段、单应精度、权重归一化、拖影告警，以及追加帧后增量结果与全量结果逐像素一致。
