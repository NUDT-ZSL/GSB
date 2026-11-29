# PSF 核估计与逐区域成像质量验收

本项目实现一条完全本地、固定种子可复现的 Python 处理链：

1. 装载并校验标准靶标清晰参考图、模糊观测图、核参数、核真值与区域标注。
2. 从单幅模糊观测图中的孤立点源估计高斯型或运动型 PSF。
3. 用噪声等级、核支撑域和观测方差确定正则参数，执行区域局部正则最小二乘去卷积。
4. 按靶标特征区域计算 PSNR、SSIM、边缘锐度并逐项给出达标、未达标或不确定结论。
5. 输出核对照、残差视图、振铃/平坦区噪声诊断和可复用的区域缓存。
6. 根据核、噪声、观测和标注版本只重算受影响区域，并保证与全量重算逐像素一致。

所有样本、报告和图像均在本地生成，不访问网络数据。

## 环境准备

```bash
python3 -m pip install -r requirements.txt
```

第三方依赖只有 `NumPy` 和 `Pillow`。已在 Python 3.14、NumPy 2.5、Pillow 12 上验证；Python 3.10 及以上应可直接运行。

## 快速开始

生成主样本、执行完整处理链并运行全部验收检查：

```bash
python3 -m psf_quality demo --out artifacts/demo --force
```

`demo` 保留主样本、主运行的全部图像/JSON/数组产物，以及 42 项验收的 `verification.json` 和 Markdown 摘要；若需保留每个验收场景的全部数组，单独运行下面的 `verify` 命令。

也可以分步执行：

```bash
# 生成 16 位、高斯模糊、归一化噪声 0.02 的固定种子工程
python3 -m psf_quality generate \
  --out samples/gaussian16 \
  --seed 20261129 \
  --kernel-type gaussian \
  --noise-level 0.02 \
  --bit-depth 16 \
  --force

# 只做输入装载校验
python3 -m psf_quality validate \
  --project samples/gaussian16 \
  --out artifacts/gaussian16/validation.json

# 核估计、恢复、区域判定和诊断输出
python3 -m psf_quality run \
  --project samples/gaussian16 \
  --out artifacts/gaussian16

# 运行高斯/运动、16/8 位、低信噪比、异常输入和增量一致性验收
python3 -m psf_quality verify --out artifacts/verification --force
```

`main.py` 与 `generate_samples.py` 是同一命令行的兼容入口，例如：

```bash
python3 main.py run --project samples/gaussian16 --out artifacts/gaussian16
```

## 主要产物

一次 `run` 在输出目录写入：

```text
report.json               # 主报告：输入、核、恢复、区域结论、失败清单
validation.json           # 装载校验、异常和受影响区域
state.json                # 增量重算所需的版本、哈希和区域缓存索引
restored.png              # 按输入位深保存的恢复图
restored.npy              # 浮点恢复结果，用于逐像素严格核对
residual_absolute.png     # |恢复 - 参考| 残差视图
residual_signed.png       # 零值中灰的有符号残差，便于观察两侧振铃
residual.npy              # 浮点有符号残差
kernel_estimated.npy      # 归一化估计核
kernel_estimated.png      # 估计核热图
kernel_support.png        # 连通支撑域掩码
kernel_side_by_side.png   # 估计核 / 真值核并排图
kernel_difference.npy     # 共中心网格上的核差
kernel_comparison.json    # 核尺寸、面积、方向、相似度和 MSE
diagnostics.json          # 逐区域残差、振铃带、平坦区噪声放大和热点坐标
region_patches/*.npy      # 可复用区域恢复缓存
background.npy            # 平坦背景的去噪缓存
```

`report.json` 中 `failed_regions` 的每项包含指标名、门限、实际值和超出量：

```json
{
  "id": "R_LINES",
  "failures": [
    {
      "metric": "psnr_db",
      "direction": "minimum",
      "value": 14.25,
      "threshold": 16.5,
      "excess": 2.25,
      "shortfall": 2.25,
      "unit": "dB"
    }
  ]
}
```

## 处理链

### 1. 装载与校验

工程由 `manifest.json` 描述，默认读取同目录下的：

- `reference.png`：无模糊清晰参考图。
- `observed.png`：模糊观测图。
- `kernel_params.json`：核类型、尺寸、σ/长度、方向、支撑阈值和设计容差。
- `kernel_truth.npy`：解析真值核。
- `regions.json`：靶标区域、孤立点源位置和区域依赖版本。

校验包括图像尺寸、PNG 样本位深、数据范围、8/16 位声明、噪声等级与 `sigma_code` 一致性、区域边界和核元数据。致命错误以 `{"code": ..., "field": ..., "message": ...}` 返回，并拒绝进入估计。例如缺少噪声等级：

```json
{
  "status": "rejected",
  "error": {
    "code": "NOISE_PARAM_MISSING",
    "field": "noise",
    "message": "A noise descriptor object with a level is required"
  }
}
```

完整字段和错误码见 [docs/FORMAT.md](docs/FORMAT.md)。

### 2. 噪声影响与核估计

估计前先生成 `noise_assessment`，给出归一化噪声等级、满量程 SNR、位深量化 SNR、`low`/`medium`/`high` 影响等级，以及虚假旁瓣、支撑域阈值、方向稳定性和去卷积噪声放大的说明。

标准靶标在暗场中放置 12 个孤立亚像素点源。算法仅使用观测图与点源坐标：

1. 提取每个点源邻域，减去局部背景并做质心对齐。
2. 合并重复点源，使用鲁棒噪声底和与峰值连通的阈值去除虚假旁瓣。
3. 对高斯和运动模型做参数搜索，输出核类型、σ、运动长度、角度和支撑掩码。
4. 将 12 个点源分成 4 折，重复估计方向；当运动核方向波动超过阈值时设置 `trusted=false` 并给出原因。
5. 估计核与解析真值核做共中心余弦相似度和归一化 MSE 对照。

角度约定为显示图像中从 `+x` 轴逆时针度量，范围为 `[0, 180)`；图像数组的 `+y` 向下，内部已做坐标转换。

若标注完全没有可用点源，程序会使用明确标记的参考图辅助回退方法，并在 `kernel.estimation.warning` 和不可信原因中记录该降级；正常固定种子工程均使用单观测点源方法。

### 3. 正则化最小二乘恢复

每个特征区域使用带反射边界的局部 FFT 解：

```text
min_x ||Hx - b||_2^2 + lambda ||Lx||_2^2
X = conj(H) B / (|H|^2 + lambda |L|^2)
```

其中 `H` 是估计核频域响应，`L` 是离散拉普拉斯算子。正则参数由观测噪声和核支撑域确定：

```text
lambda = clip(
  (noise_sigma^2 / observed_variance)
  * 1.5 * (1 + 12 * support_area / image_area),
  1e-7,
  0.25
)
```

报告记录总求解次数、迭代次数（闭式解为 0）、终止判据、实际 `lambda`、局部窗口、FFT 尺寸和相对残差。平坦区使用仅依赖噪声等级的噪声抑制，不引入核相关振铃；这也是核版本变化时可安全复用该区域缓存的原因。

### 4. 逐区域判定

区域坐标格式为 `[x0, y0, x1, y1)`，原点在左上角。每个区域独立计算：

- `PSNR`：`10 log10(1 / MSE)`，数据范围固定为 `[0,1]`。
- `SSIM`：11×11 均匀窗、反射边界，`C1=0.01^2`、`C2=0.03^2`，返回窗口均值。
- `edge_sharpness`：Sobel 梯度幅值；在参考图梯度最强 10% 像素上，用恢复图平均梯度除以参考图平均梯度。无边缘区域标记为不适用。

逐区域门限来自 `manifest.tolerances.global` 与 `region_overrides`。区域状态为：

- `pass`：全部适用指标达到最小门限。
- `fail`：至少一个指标低于门限，并写入 `failures`。
- `indeterminate`：区域受饱和像素影响，不输出确定性达标结论。

### 5. 诊断视图

`diagnostics.json` 为每个区域给出残差均值、标准差、平均绝对残差、95/99 分位、边缘带 `ringing_band_score`、平坦区 `flat_noise_amplification`，以及绝对残差最大的热点坐标。

`residual_signed.png` 将零残差映射为中灰，边缘两旁的亮/暗条带即振铃；`residual_absolute.png` 适合定位平坦区噪声放大。

### 6. 参数变更与增量重算

`state.json` 记录输入哈希、位深、图像尺寸、核/噪声/标注/区域版本、估计核与支撑掩码哈希、逐区域恢复缓存和区域边界。

版本比较规则：

- 观测图、位深或噪声版本变化：全部区域和背景重算。
- 核版本、核类型或估计核哈希变化：仅重算 `kernel_sensitive=true` 的区域，平坦区和背景复用。
- 标注版本、区域版本或边界变化：对应区域重算。
- 输入完全不变：直接复用全部区域缓存。

只修改核版本标识：

```bash
python3 -m psf_quality recompute \
  --project samples/gaussian16 \
  --baseline-run artifacts/gaussian16 \
  --out artifacts/gaussian16-kernel-v2 \
  --kernel-version kernel-review-v2
```

更换噪声等级：

```bash
python3 -m psf_quality recompute \
  --project samples/gaussian16 \
  --baseline-run artifacts/gaussian16 \
  --out artifacts/gaussian16-noise006 \
  --noise-level 0.06
```

验收脚本会分别构造“仅核版本变化”“仅噪声变化”“更换观测图”三种情形，并与对应全量独立运行比较 `restored.npy` 的逐像素哈希。

### 7. 饱和与损坏核文件

- 8 位噪声截断产生的孤立最大码值不算过曝；只有 3×3 邻域至少 3 个最大码值像素才作为饱和簇。饱和簇按 PSF 半径扩张后命中的区域状态为 `indeterminate`。
- 核参数 JSON 损坏、缺字段或类型错误时记录 `KERNEL_FORMAT_INVALID`，继续用观测图估计核，列出受影响区域，报告状态置为 `degraded`。
- 所有异常、哈希、版本和区域缓存都写入报告与 `state.json`，便于追溯。

## 命令行汇总

| 命令 | 作用 |
| --- | --- |
| `python3 -m psf_quality generate` | 生成固定种子工程 |
| `python3 -m psf_quality validate` | 只执行装载校验 |
| `python3 -m psf_quality run` | 完整估计、恢复、判定和诊断 |
| `python3 -m psf_quality recompute` | 相对基线运行做增量重算 |
| `python3 -m psf_quality report` | 打印已有 `report.json` |
| `python3 -m psf_quality verify` | 生成多场景并执行独立验收 |
| `python3 -m psf_quality demo` | 生成主样本、运行并执行验收 |

## 测试

```bash
python3 -m unittest discover -s tests -v
python3 -m psf_quality verify --out artifacts/verification --force
```

单元测试覆盖核估计、指标恒等式、16 位读写、报告与残差产物、增量逐像素一致、饱和不确定结论、损坏核降级和三类致命校验错误。`verify` 的 42 项检查包括独立重算 PSNR/SSIM/边缘锐度、独立核相似度、失败清单一致性、增量哈希一致性和异常路径。
