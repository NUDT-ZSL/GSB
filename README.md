# 透明 / 半透明商品反解处理台（Local Transparent-Product Studio）

本机运行的商品目录图分离工具：在已知拍摄背景色与商品外轮廓的前提下，逐像素反解
alpha 与前景透射色，按透明类型分层，合成到多组目录底色，并产出可对照的诊断视图与
分离质量报告。仅依赖 **NumPy** 与 **Pillow**，所有读写均为本地文件。

## 1. 环境准备

```bash
python3 -m venv .venv && source .venv/bin/activate
python3 -m pip install -r requirements.txt
```

依赖：`numpy`、`Pillow`（已在 Python 3.14 + NumPy 2.5 + Pillow 13 验证）。

> Pillow 13 移除了多通道 16 位图像模式（仅保留单通道 `I;16`）。因此 16 位彩色图
> 以“8 位预览 PNG + 同名 `.channels/` 目录下的逐通道 16 位 PNG”保存，`load_rgb`
> 会透明重组，完整保留声明位深。

## 2. 反解数学模型

线性混合（straight alpha）成像方程：

```
C = alpha * F + (1 - alpha) * B
```

玻璃 / 半透明塑料的前景色度由近似恒定的商品色锚点 `D` 主导，仅带平滑明暗，故
`F = s * D`（`s >= 0` 标量）。代入得每像素线性模型：

```
C - B = s*alpha * D - alpha * B = x * D + y * B,   x = s*alpha, y = -alpha
```

这是关于 `(x, y)` 的 3 方程 2 未知数最小二乘系统（`inversion.py`），一次求解同时
得到连续 alpha（`-y`）与透射色 `F = (x / -y) * D`。前景锚点优先采用目录标签中校准
的 `tint_anchors`；无声明时回退到高分离度近不透明像素的中位色。

边缘缺陷利用**空间先验**检测（单像素最小二乘会把纯 alpha 重参数化完全吸收）：

- 外轮廓光晕：轮廓外环在干净图像中应等于背景板，直接以 capture 与背景的色差定位；
- alpha 单调性：alpha 应平滑向内升高，显著低于 3×3 邻域中值（并超过鲁棒 MAD 噪声
  地板）的过渡带像素判为非单调沟槽。

## 3. 命令行

```bash
# 固定种子生成确定性样本（8 或 16 位），含真值 alpha/透射色/缺陷图
python3 main.py generate --samples samples --bit-depth 8

# 单样本全流程：反解→分层→边缘核验→多底色合成→诊断→版本化落盘
python3 main.py process --sample samples/glass_cup_v1 --store output

# 批量处理
python3 main.py process-all --samples samples --store output

# 读回完整性校验（SHA-256 清单 + 文件集合比对）
python3 main.py verify --store output --sample-id glass_cup_v1 --version v1

# 同一商品不同拍摄版本的质量变化
python3 main.py compare --store output --product glass_cup --old-version v1 --new-version v2

# 对照生成器真值的反解误差 / 分层归属 / 缺陷定位验收
python3 main.py validate --sample samples/glass_cup_v1 --store output
```

## 4. 样本与输出目录

样本（生成器产出）：

```
samples/<sample_id>/
  label.json        # 样本标识、产品、版本、背景类型、位深、色锚点、目录底色、缺陷提示
  capture.png       # 拍摄图（纯色或渐变背景上的商品）
  background.png    # 已知拍摄背景场
  mask.png          # 商品外轮廓二值掩膜
  truth/            # 仅生成器与验收使用：alpha.png / transmission.png / residual.png
```

版本化输出（原子暂存→整体改名，新版本不覆盖、不残留旧版本部分结果）：

```
output/<sample_id>/
  alpha.png  transmission.png  fit_residual.png
  bands/               # 四个 alpha 过渡带掩膜 + 带内像素计数（报告内）
  layers/              # transparent.rgba.png 与 translucent.rgba.png（straight alpha）
  composites/          # 每组目录底色的合成图、delta_e 热力图、超限像素掩膜
  diagnostics/         # alpha 过渡带面板 + 合成边缘面板（与报告共用 sample_id）
  report.json          # 全部数值指标
  manifest.json        # 每个文件的 SHA-256，供读回完整性校验
```

## 5. 错误码

| 码 | 含义 |
| --- | --- |
| `E_INPUT` | 输入缺失、掩膜尺寸冲突、背景场缺失等，`locations` 标注冲突字段/文件 |
| `E_FORMAT` | 不支持的位深或色彩模式、位深声明与文件不符 |
| `E_STORAGE` | 落盘失败、清单缺失、哈希不符或文件集合不一致 |
| `E_STATE` | 流水线阶段顺序非法或退化的色锚点 |

## 6. 测试与验收

```bash
python3 -m unittest discover -s tests -v
```

测试在临时目录中重新生成确定性样本，覆盖：输入校验与 `E_INPUT`/`E_FORMAT`、alpha 与
透射色真值误差、过渡带划分与分层归属、边缘光晕与单调性定位、多底色合成一致性、版本
化落盘与篡改检测、字节级可复现、版本对比。

当前 8 位样本的代表性指标（清洁版 v2）：alpha MAE ≈ 0.003–0.009、透射色 MAE ≈
0.003–0.010、分层一致率 ≥ 0.994；缺陷版 v1 的光晕定位精确率/召回率均为 1.0，沟槽
单调性召回 0.97–0.99，且 v2 零误报。16 位路径 alpha MAE 低至约 2e-5。
