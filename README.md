纺织厂的织物检测员每天要审阅连续采集的布面灰度图像，先剔除明显疵点，再判断剩余花色是否属于正常织纹。近期一批布样上叠加了周期性斜条纹，条纹与真实织纹交错，检测员剔除疵点后修补出来的区域接缝明显，既分不清哪些条纹是干扰、哪些是真实疵点，也无法确认修补后的布面是否还能用于疵点标注。工作区里只有一台本地处理台需要从零搭建，样本由固定种子生成器产出带已知条纹周期与方向的布面图、疵点掩码、无条纹参考图以及条纹注入参数，检测员希望得到去条纹图像、条纹主峰的频率与方向诊断、按掩码修补后的布面，以及可与参考比对判断去条纹是否干净的指标。

任务环境与准备：
在 WSL Ubuntu 上准备 Python 3 运行环境，并安装 NumPy 与 Pillow 用于数组计算与布面图像读写。
工作区从零建立，运行入口为命令行脚本，样本由随题提供的固定种子生成器产出于项目目录。

业务要求：
1. 对布面灰度图做二维离散傅里叶变换，输出幅值谱、主峰频率、条纹方向角度与幅值，并在多个非零频点之间按幅值排序，明确报告主峰与对称峰的具体坐标，作为后续陷波设计的依据。
2. 依据主峰频率、方向与可配置带宽，在频域构造陷波掩码，掩码须关于零频对称，在通带内保持幅值为 1，并对多个需抑制的谐波频率一并覆盖，输出掩码本身与幅值谱的对照数据。
3. 在频域施加陷波掩码后做逆变换还原去条纹图像，保持与原图相同的尺寸、位深与值域，并统计去条纹前后的条纹残留幅值；当某次残留在阈值之上时须标记该频点未被充分抑制，而非静默返回图像。
4. 在疵点掩码覆盖区域以外保持像素逐点不变，掩码内以基于块匹配的纹理合成从邻近无瑕区域取样拼补，输出修补图像与接缝处的梯度连续性指标，保证修补不破坏掩码边缘外像素。
5. 以生成器附带的无条纹参考图像为独立基准，逐像素核对去条纹后的均方误差、修复区的纹理统计量与参考差异，输出逐项指标，任何一项超出容差时须给出超差位置与数值。
6. 为人工注入的不同周期与方向的条纹样本逐一检验检测链路，输出检测到的周期、方向与注入真值之间的偏差，偏差超限时须给出该样本被误检或漏检的判定，而不能一律视为通过。
7. 在调整陷波带宽或掩码频点后，只重算受影响的频率分量与由之改变的图像区域，输出局部结果并与全量重算逐像素对照，不一致时说明差异出现的位置，供检测员确认改动未波及无关像素。
8. 提供频谱与修补区叠加的诊断视图，把主峰位置、陷波掩码范围、修补区域与原纹理的差异渲染为图像文件，使检测员能把残留条纹或接缝痕迹直接定位到布面位置。

验收：
以生成器内嵌条纹真值与无条纹参考为准，核对主峰检测、残留幅值、修补纹理与局部重算一致。

---

# 交付实现：织物斜条纹检测处理台

本工作区已按上述需求从零搭建为一个仅依赖 **Python 3 + NumPy + Pillow** 的命令行处理台，
包含固定种子样本生成器、DFT 主峰诊断、对称多谐波陷波、残留核查、块匹配纹理修补、
参考比对、多样本偏差判定、增量重算对照与诊断视图，并提供一键验收。

## 环境准备（WSL Ubuntu）

```bash
bash setup.sh                 # 优先用 uv 创建 .venv 并安装 numpy、Pillow
# 或手动：python3 -m pip install -r requirements.txt
```

当前机器上 `/usr/bin/python3` 与项目 `.venv` 均已安装 `numpy 2.5.5`、`Pillow 13.0.0`。
诊断图中的中文标签会自动查找 Windows/WSL 字体（如 `/mnt/c/Windows/Fonts/Noto Sans SC (TrueType).otf`），
找不到时回退 Pillow 默认字体（英文标签），不影响数据产物。

## 一键运行

```bash
./run.sh all                  # 等价于 .venv/bin/python fabric_cli.py all
# 依次执行：固定种子生成样本 → 主样本全链路 → 8 组周期/方向批次 →
#           增量重算对照 → 失败判定自检 + 单元测试 → outputs/verification_report.json
./run.sh verify               # 同上并按 9 项验收检查返回退出码（全过为 0）
```

分步命令：

```bash
python fabric_cli.py generate                 # 生成 data/ 下 1 个主样本 + 8 个批次样本
python fabric_cli.py run                     # 主样本完整链路（谱→陷波→去条纹→修补→比对→诊断图）
python fabric_cli.py run --bandwidth 4.0 --harmonics 1,2,3   # 调整带宽/谐波阶数
python fabric_cli.py run --no-inpaint        # 只做到去条纹与残留核查
python fabric_cli.py batch                   # 8 个不同周期/方向样本逐一对照真值
python fabric_cli.py incremental             # 带宽/频点调整的增量 vs 全量逐像素对照
python fabric_cli.py selftest                # 残留超限标记 + 误检/漏检判定 + 单元测试
python -m unittest discover -s tests -v       # 9 项核心不变量测试
```

## 目录结构

```
fabric_cli.py               # 命令行入口（也可 python -m fabric_inspect）
setup.sh / run.sh / requirements.txt
scripts/generate_samples.py # 固定种子生成器独立包装
fabric_inspect/
  generator.py              # 固定种子生成器：平纹织纹基底 + 三类疵点 + 整频点斜条纹/谐波
  fourier.py                # 2D DFT、幅值谱、峰排名/NMS/亚 bin 精修、周期-方向约定
  notch.py                  # 零频对称圆盘陷波掩码、谐波中心、掩码-谱对照
  destripe.py               # 掩码施加/逆变换、同尺寸 uint8 还原、正弦拟合残留核查
  inpaint.py                # 掩码内掩码 SSD 块匹配纹理合成、掩码外保持、接缝梯度指标
  metrics.py                # MSE/PSNR、7 项纹理统计、容差判定与超差坐标
  incremental.py            # 稀疏频点差分增量重算 + 与全量逐像素对照
  visualize.py              # 频谱标注/掩码对照/布面叠加/差异热力/仪表盘（Pillow）
  pipeline.py / batch.py / runner.py / cli.py / config.py / imaging.py
tests/test_core.py          # 约定往返、检测、掩码对称、残留、修补保持、增量一致、判定
data/
  manifest.json
  primary/                  # fabric.png / defect_mask.png / reference.png / stripe_params.json
  batch/sample_00..07/      # 8 组不同周期与方向的注入样本及真值
outputs/
  primary/                  # 主样本全部图像与 JSON/MD 报告（见下）
  batch/                    # 每样本检测报告 + batch_report.json/md
  incremental/             # 两个调整场景的局部/全量/差分图与对照 JSON/MD
  selftest_report.json
  verification_report.json  # 9 项验收检查汇总（R1-R9）
  验收报告.md
```

## 坐标与角度约定（生成器真值与检测器共用）

- 图像行轴 `y` 向下、列轴 `x` 向右，尺寸 `H×W`；`fftshift` 后零频在 `(H//2, W//2)`。
- 条纹相位 `φ = 2π(fy·y + fx·x)`，频率向量 `(fy, fx)`（周期/像素）；条纹线方向角
  `α = atan2(fx, -fy) mod 180`（相对 x 轴向右、向 y 向下顺时针，范围 `[0,180)`），
  周期 `T = 1/hypot(fy, fx)`。
- 生成器条纹直接取 DFT 整数 bin `(ky, kx)`（`fy=ky/H, fx=kx/W`），真值写入
  `stripe_params.json`，因此主峰与对称峰坐标可逐 bin 核对；亚 bin 抛物线精修用于
  验证检测链路对非整频点的能力（单元测试与自检中含 off-bin 用例）。

## 主样本产物与关键结果（固定种子 20261205，512×512）

- 真值：`(ky,kx)=(29,-22)`，`T=14.0657 px`，`α=37.1847°`，基频幅值 26 gray + 二阶谐波 9 gray。
- 检出主峰坐标 `(cy,cx)=(285,234)`，对称峰 `(227,278)`，谐波峰 `(314,212)` 与
  `(198,300)`；周期/角度偏差约 `8e-7` 相对、`0.0002°`。
- 陷波掩码半径 3 bins、覆盖 1/2 阶谐波及对称点共 4 个圆盘；DFT 对称误差 `0`，通带值恒为 1。
- 去条纹后残留：基频 `0.052 gray`、二阶 `0.035 gray`（阈值分别 1.30/1.00），均 `suppressed`。
- 去条纹 vs 无条纹参考（排除疵点膨胀 2px）：`MSE=0.296`、`RMSE≈0.54`、误差 >8 gray 像素 0、最大误差 3。
- 修补：掩码外 256617 像素逐点不变（`max_abs_diff=0`、改动像素 0）；跨缝跳变均值 5.72 gray，
  参考自然接缝 5.52（比值 1.04），p95=13.35；修复区 7 项纹理统计（均值/标准差/中位数/
  偏度/梯度均值方差/拉普拉斯能量）与参考差异全部在容差内。
- 批次 8 样本周期相对偏差 ≤ `9e-6`、角度偏差 ≤ `0.0005°`，判定全部 `PASS`。
- 增量对照两场景 float64 最大差 ≤ `1.2e-13`，uint8 产物逐像素完全一致。

> 以上数值由当前固定种子与默认容差产生，可随时用 `./run.sh verify` 复现；
> 若调整 `--bandwidth`、`--harmonics` 或容差，报告与 `verification_report.json` 会同步更新，
> 残留超阈值的频点会在 `destripe_report.json` 中标记为 `insufficient_suppression` 并在控制台告警，
> 批次偏差超限样本会标记 `MISDETECTED`，无显著主峰标记 `MISSED`，不会一律判通过。

## 诊断视图说明

- `outputs/primary/spectrum.png`：log 幅值谱，红=主峰、蓝=对称峰、绿=谐波、黄圈=陷波范围、
  蓝染=掩码置零区，底部信息条给出坐标/周期/角度/幅值/带宽。
- `outputs/primary/notch_mask.png` 与 `mask_spectrum_compare.png`：掩码本身及谱×掩码对照。
- `outputs/primary/diagnostic_overlay.png`：布面叠加红色修补/掩码区域与边缘轮廓、
  黄色接缝跳变最大位置（附数值）、青色检出条纹方向线。
- `outputs/primary/repair_difference.png`、`destripe_error_map.png`：与参考的逐像素误差热力图。
- `outputs/primary/diagnostic_dashboard.png`：六面板总览（输入/谱/掩码/去条纹/修补/差异）。

## 验收检查（`outputs/verification_report.json`）

R1 主峰 vs 真值；R2 产物齐全；R3 掩码对称/通带/谐波覆盖；R4 残留充分抑制；
R5 参考 MSE 与纹理统计；R6 掩码外保持与接缝连续性；R7 八样本偏差与判定；
R8 增量-全量逐像素一致；R9 失败标记路径与单元测试。任一失败时 `verify` 退出码非 0。
