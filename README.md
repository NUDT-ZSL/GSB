# 数字展馆图像处理与展陈核验

本项目在空工作区内独立生成固定种子的馆藏平面文物合成扫描样本，并完成逐件色彩校正、边缘保持去噪、非锐化增强、JPEG/WebP/PNG 压缩候选核验与分级。样本不使用外部素材或网络。

## 快速开始

```bash
python3 -m pip install -r requirements.txt

# 1) 生成 4 件确定性样本；重复运行得到逐像素一致的输入
python3 -m exhibit_pipeline generate \
  --output data/synthetic \
  --seed 20261130 --count 4 --force

# 2) 整批处理并生成报告
python3 -m exhibit_pipeline process \
  --input data/synthetic \
  --config config/exhibit.json \
  --output runs/full --force

# 3) 修订色卡、阈值或锐化参数后，只重算一件
python3 -m exhibit_pipeline reprocess \
  --input data/synthetic \
  --config config/exhibit.json \
  --output runs/artifact_002 \
  --item artifact_002 --force
```

成功时命令返回 `0` 并打印摘要 JSON；业务校验失败时返回 `2`，标准输出包含稳定的错误码，例如：

```json
{
  "error": {
    "code": "E_PATCH_COUNT",
    "message": "Color-card patch count does not match the declared or configured count"
  },
  "ok": false
}
```

## 输入目录

`generate` 生成：

```text
data/synthetic/
├── manifest.json
└── artifact_001/
    ├── scan.png
    ├── reference.png
    ├── detail_mask.png
    ├── edge_mask.png
    ├── paper_region_mask.png
    └── color_card.json
```

- `color_card.json` 给出 12 个色块的角色（`paper` / `ink`）、图像坐标、测量反射率和参考 sRGB/Lab。
- `detail_mask.png` 是笔触、印章与纸张纤维的人工标注细节区域；处理管线只将它作为细节依据，不读取 `reference.png`。
- `paper_region_mask.png` 与 `edge_mask.png` 用于独立验收，不参与校正、去噪或锐化求解。

## 处理算法

1. **逐件多项式校正**：在每个色块中心 56% 区域取通道中位数，以 `[1, r, g, b, r², g², b², rg, rb, gb]` 二次多项式回归到参考 sRGB。非截距系数约束为非负，因此映射在 RGB 单位立方体上对每个输入通道单调；最后 `[0,1]` 截断只会形成饱和平台，不会因溢出反转通道顺序。报告输出 `3 x 10` 系数矩阵、单调性扫描、溢出比例和每色块映射残差。
2. **色彩核验**：将校正后色块从 sRGB 转到 CIE Lab，使用 CIEDE2000 统计整体、纸张区和墨迹区 ΔE，并报告最大误差色块的 RGB 通道残差。
3. **边缘保持去噪**：从色卡内部梯度分布得到平坦阈值，结合局部梯度与细节保护带构造权重。平坦纸张使用强高斯平滑，边缘只做弱混合；噪声量以平坦区高通残差标准差表示。细节梯度保持率在同一次运行中计算。
4. **分级非锐化掩模**：由细节掩码的厚度估计细节尺度，选择细/中/粗半径与增益。锐化限制在细节保护带，并裁剪到原图局部邻域极小/极大值之间以抑制过冲和振铃。报告增强量、细节梯度提升比、过冲裁剪比例与新增局部极值像素数。
5. **压缩候选**：处理后的 8 位 PNG 是唯一无损参照。每个 JPEG/WebP 档位读取回像素后计算整体 PSNR、SSIM、色卡 ΔE00、边缘区 PSNR/SSIM/RMSE/MAE/ΔE00；候选路径、格式和参数与指标逐项对应。
6. **分级**：推荐、可用、拒绝三级均同时检查整体与边缘区指标；任一项越界即降级。推荐对应“可入库”，可用对应“需复核”，拒绝对应“不入库”。候选表给出每条被触发的具体阈值、实际值和理由。

## 输出

```text
runs/full/
├── report.json
├── candidates.csv
└── items/artifact_001/
    ├── item_report.json
    ├── correction_coefficients.csv
    ├── 01_corrected.png
    ├── 02_denoised.png
    ├── 03_enhanced.png
    ├── edge_mask.png
    └── candidates/
        ├── png_lossless.png
        ├── jpeg_q095.jpg
        └── webp_q092.webp
```

`report.json` 包含逐件校正统计、色差、噪声抑制前后标准差、细节梯度保持率、锐化报告、候选指标和分级。每件文物还提供 `verification` 摘要字段，便于直接读取平均/纸张/墨迹 ΔE、噪声前后标准差、细节保持率和锐化梯度比。`candidates.csv` 是可直接复核的候选表。除 `generated_at_utc` 外，相同输入、参数和种子重复运行产生一致报告和候选文件。

## 业务错误码

| 错误码 | 含义 |
| --- | --- |
| `E_INPUT_MISSING` | 必需文件或字段缺失 |
| `E_CONFIG_INVALID` | 配置、阈值或参数无效 |
| `E_ITEM_NOT_FOUND` | 单件重算指定的文物不存在 |
| `E_PATCH_COUNT` | 色块数量与声明/配置不一致 |
| `E_DIMENSION_MISMATCH` | 扫描图、掩码、色卡尺寸或色块坐标不匹配 |
| `E_CARD_INVALID` | 色卡数据或坐标非法 |
| `E_IMAGE_DECODE` | 输入图像无法解码 |
| `E_OUTPUT_EXISTS` | 输出目录已存在且未指定 `--force` |
| `E_PROCESSING` | 未预期的处理失败 |

所有输入会在处理前校验；输出先写入同级临时目录，全部成功后才原子替换目标目录。任何业务错误都不会在目标目录留下半成品。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖合成数据确定性、整批和单件逐像素一致性、色卡/尺寸/缺失输入错误码、无半成品输出、噪声抑制、细节保持及压缩分级字段。
