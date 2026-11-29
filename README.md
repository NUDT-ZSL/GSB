# Chapter Studio：确定性章节界面合成与核验

本项目在本地生成固定种子的分支叙事章节分层工程，使用预乘 alpha 逐像素合成 RGBA 界面底图，并围绕“解析真值”输出光晕越界、边缘色溢、文字可读性、混合顺序敏感区和局部重算核验。

不依赖网络、外部服务或额外科学计算包；运行时只需要 Python 3、NumPy 与 Pillow。

## 快速开始

```bash
python3 -c "import numpy, PIL; print(numpy.__version__, PIL.__version__)"
python3 main.py run --out output
python3 main.py verify --out output
python3 -m unittest discover -s tests -v
```

也可以省略子命令，等价于 `run`：

```bash
python3 main.py --out output --seed 20261130 --chapter 3
```

常用命令：

```bash
# 仅生成基线快照
python3 main.py build --out output

# 指定多个逐次调整；支持 opacity 与 blend_mode/mode
python3 main.py adjust --out output \
  --adjust light_glow.opacity=0.60 \
  --adjust interactive_object.mode=screen

# 回放最新快照：重新生成像素、比较 composite.png、校验 SHA-256
python3 main.py verify --out output
```

`run` 默认先写基线快照，再对 `interactive_object` 做一次 `normal -> screen` 的演示调整并写第二个快照；调整前后的工程与账本都保留。

## 项目结构

```text
main.py                        CLI 入口
chapter_studio/
  generator.py                 固定种子分层工程生成器
  compositor.py                预乘 alpha 合成与局部 ROI 重算
  analysis.py                  光晕、色溢、文字、顺序敏感区诊断
  adjustments.py               参数调整、依赖闭包与逐像素对账
  validation.py                解析真值验收检查
  snapshot.py                  不可变版本快照与完整性清单
  pipeline.py / cli.py         全流程编排与命令行
tests/test_studio.py           确定性、账本、诊断、局部重算、版本化测试
output/                        运行后生成的快照目录
```

## 生成器

`generate_chapter(seed, chapter, width, height)` 为每章生成 7 个 RGBA 图层：

| 顺序 | 图层 | 模式 | 内容 |
| --- | --- | --- | --- |
| 0 | `background` | 正常 | 渐变、噪声、远山、水面与 94% 不透明界面底板 |
| 1 | `ambient_multiply` | 正片叠底 | 环境暗角与纹理 |
| 2 | `atmosphere_screen` | 滤色 | 雾带与环境光 |
| 3 | `character` | 正常 | 角色立绘、半透明描边、软阴影 |
| 4 | `interactive_object` | 正常 | 可交互灯笼、描边与接触阴影 |
| 5 | `light_glow` | 加色 | 多尺度光晕 |
| 6 | `text_layout` | 正常 | 标题与两句对白字形 |

每层保存 RGBA PNG 与独立 alpha PNG。前景真值是角色和可交互物件的解析轮廓并集，不包含描边、软阴影或光晕；外轮廓由一像素形态学边界计算。文字标注矩形由实际字形边界框构造，不依赖最终合成图逆推。

同一种子、章节和画布的每层像素、真值掩码、文字矩形完全一致。`validate_pipeline` 会再次生成并检查逐像素相等。

## 合成公式

所有颜色以 float32 直通 RGBA 输入，图层有效 alpha 为：

```text
As = layer_alpha * opacity
```

对背景直通色 `Cb`、源直通色 `Cs`，混合函数为：

```text
normal:   B = Cs
multiply: B = Cb * Cs
screen:   B = Cb + Cs - Cb*Cs
add:      B = min(1, Cb + Cs)       # 线性减淡式加色
```

预乘源覆盖：

```text
Cout_p = Cb_p*(1-As) + As*((1-Ab)*Cs + Ab*B)
Aout   = As + Ab*(1-As)
Cout   = Cout_p / Aout              # Aout > 0
```

像素级账本为每层实际实现后的预乘状态差：

```text
contribution[layer] = state_after - state_before   # RGBA
sum(contribution, axis=layer) == final_premultiplied
```

`ledger/contributions.npz` 同时保存 `contributions`（float32 实际增量）与 `weighted_source`（float16，`[RGB*As, As]`）。`ledger/ledger.json` 保存每层的混合模式代码、不透明度、重构公式和起始状态，因此模式标识与不透明度加权项都可追溯。

## 核验口径

### 光晕越界

- 以真值前景外扩 `2 px` 为允许带；只有完全在真值外且距离轮廓大于 2 px 的加色像素才计入越界。
- 强度取加色层预乘 RGB 贡献的最大通道值，阈值 `0.020`；另记录加色层加入前后的直通 RGB 可见增量。
- 距离级别：`1: <=4 px`、`2: 4..10 px`、`3: >10 px`。
- 强度级别：`1: <0.080`、`2: 0.080..<0.200`、`3: >=0.200`。
- 像素级别取二者最大值。输出总清单、三个级别各自的连通带清单、距离/强度统计和热点像素。

### 边缘色溢

同一工程分别走预乘流程和“未关联直通 RGB”参考流程。参考流程在部分透明背景上直接插值 RGB，是常见资源流水线错误。比较对应像素最大 RGB 通道差与 alpha 差，扫描范围限定为角色/物件的半透明边缘；连通像素带输出所属图层编号、最大通道差和 alpha 一致性。主流程的 alpha 与参考流程保持一致，但 RGB 会在软边处出现可定位色溢。

### 文字可读性

按标注矩形取文字层 alpha 作为权重，计算最终文字像素 WCAG 相对亮度，并与去掉文字层后的局部背景亮度比较：

```text
contrast = (Lmax + 0.05) / (Lmin + 0.05)
```

阈值 `4.5`。不可读区域按加色贡献占比、背景亮度和主导层贡献归因到：

- `background_too_bright`
- `glow_overlay`
- `layer_opacity_mismatch`

### 顺序敏感区

分别合成 `multiply -> screen` 与 `screen -> multiply`。像素最大 RGB 差超过 `0.010` 或亮度差超过 `0.006` 时视为敏感；用 8 邻域连通域输出区域。每区给出平均亮度/色度、亮度与色度的 `p10/p50/p90` 分布、最大色差，以及“滤色前置后变亮/变暗/色度升高/降低”的影响方向。

### 局部重算

调整图层不透明度或混合模式后：

1. 受影响像素为变更层新旧有效 alpha 支持区的并集。
2. 依赖闭包为变更层及之后所有参与合成的图层。
3. 仅在受影响区外接 ROI 中重算全部闭包图层，ROI 外保留基线像素。
4. 与全量调整结果逐像素比较；一致时 `first_divergence = null`，否则输出首个行列坐标与两端 RGBA。

## 快照目录

```text
output/
  index.json                    所有版本的历史索引
  latest.json                   最新版本指针
  snapshots/v0001-<fingerprint>/
    manifest.json               种子、层参数、合成参数、调整历史、校验摘要
    project.json                完整工程清单与文字标注
    composite.png               最终直通 RGBA 底图
    composite_preview.png       棋盘格预览
    composite_premultiplied.npz 直通与预乘数组
    layers/                     每层 RGBA 与 alpha PNG
    truth/                      前景真值、轮廓、文字矩形
    ledger/                     逐层逐像素贡献账本
    analysis/                   四类诊断报告与数组
    adjustments/history.json    逐次调整记录
    validation/                 全量检查与局部重算对账
    checksums.json              文件 SHA-256 清单
```

内容指纹由种子、章节、画布、全部层像素/参数、真值、文字标注、合成参数和调整历史共同计算。再次写入相同内容会复用已有版本，不产生副本；任何参数或像素变化都会分配新版本号，旧快照目录不覆盖、不删除。`verify` 会重新生成像素并校验 `composite.png` 与 `checksums.json`。

## 结果示例（默认 seed / chapter）

默认运行会得到类似以下结果，具体数值以快照 JSON 为准：

- 7 层、640×360 的基线快照和一次调整后快照。
- 光晕越界按 `level_1/2/3` 分为三段清单。
- 角色与灯笼软边形成多条色溢带，alpha 通道一致。
- 三块文字区域中两句对白触发低对比度归因。
- 正片叠底/滤色顺序互换产生多个连通敏感区及方向说明。
- 局部重算与全量重算逐像素一致，首个分歧像素为 `null`。

所有验收检查汇总在 `validation/checks.json`；快照级 `manifest.json` 的 `validation.passed` 为最终总判定。
