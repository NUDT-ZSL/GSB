# 封装剖面显微图恢复与版图叠合编辑台

本项目在本地生成固定种子样本，并完成暗角平场、保边去噪、离焦估计与结构恢复、四标记几何校正、版图透明叠合、轮廓法向偏差核验和增量重算。运行只依赖 Python、NumPy 和 Pillow，不需要网络或外部服务。

## 环境

```bash
bash scripts/setup_env.sh
source .venv/bin/activate
```

也可以直接使用已有 Python 3.10+ 环境：

```bash
python3 -m pip install -r requirements-dev.txt
```

## 一键运行

```bash
bash scripts/run_demo.sh
```

该脚本依次执行固定种子生成、批处理、增量演示、清单核验和测试。

## 分步运行

```bash
# 生成 5 张 512x512 样本及版图/真值
python3 -m chip_inspector generate --out data --seed 20261130 --samples 5

# 批处理并写出展示图、参数记录、逐图核验与汇总清单
python3 -m chip_inspector process --data data --out outputs --force

# 汇总核验
python3 -m chip_inspector verify --out outputs

# 增量证明：只改样本 1 的去卷积参数和样本 2 的暗角上限
python3 -m chip_inspector incremental-demo --data data --out outputs

# 自动验收
python3 -m pytest -q
```

单样本参数覆盖示例：

```bash
python3 -m chip_inspector process \
  --data data --out outputs \
  --set sample_0001.deconvolution.iterations_extra=2 \
  --set sample_0002.vignetting.max_gain=1.85
```

全局覆盖使用不带样本前缀的点路径，例如
`--set deconvolution.ghost_ratio_limit=1.10`。也可通过 `--config config.json`
提供 `default` 与 `samples` 两段配置；`config.example.json` 是逐样本覆盖示例。

## 数据与真值

`data/manifest.json` 列出样本。每张样本包含：

- `raw.png`：16 位显微原始图，含偏心径向暗角、轻微离焦、传感器噪声。
- `reference.png`：无噪声、无离焦、无几何畸变的参考图。
- `gain_truth.npy`、`truth_arrays.npz`：暗角增益、平坦区掩膜、焊球/弧线标签、轮廓带真值。
- `truth.json`：四个标记的原始/版图坐标、径向畸变与单应真值、焊球与弧线轮廓、退化参数。
- `data/layout.json`：金属层与钝化层多边形、层号、z-order、配色和不透明度。

## 输出

`outputs/` 中的主要文件：

- `samples/<id>/display.png`：几何校正后的剖面图与版图按声明透明度逐层叠合的评审展示图。
- `samples/<id>/corrected.png`：几何校正后的 16 位恢复剖面图。
- `samples/<id>/flat_field_corrected.png`、`denoised_raw.png`、`restored_raw.png`：中间阶段审计图。
- `samples/<id>/quality_overlay.png`：真值轮廓与超限结构叠加图（绿色正常、红色超限）。
- `samples/<id>/params.json`：暗角、去噪、去卷积估计与执行、几何和融合参数。
- `samples/<id>/verification.json`：逐项阈值、指标和评审结论。
- `samples/<id>/contour_outliers.json`：焊球/弧线分组偏差分布和超限清单。
- `outputs/checklist.json`、`review_checklist.md`：批次核验汇总。
- `outputs/incremental_report.json`、`incremental_demo.json`：增量重算和字节一致性证明。
- `outputs/run_manifest.json`：样本指纹与输出哈希。

## 关键实现

- 暗角：在避开采样黑边的区域内构造径向分位数剖面，搜索偏心中心并拟合
  `exp(c2*r2+c4*r4)` 增益场；对强增益区裁剪到 `max_gain`，同时报告增益真值
  MAE、相关性以及背景/焊球区域不均匀度下降。
- 去噪：自引导滤波，核验项互相牵制：平坦区残余噪声必须下降且不高于上限，
  同时轮廓带梯度保持率不得过低。
- 去卷积：先由焊球高反射边缘的局部径向梯度窗和全图多尺度梯度分别估计离焦，
  两者冲突即报错；参数通过 `params.json` 固定后再单独执行 Richardson-Lucy。
  参考图用于核验锐度、重影和结构形变。
- 几何：四标记在中心相似约束下估计径向系数，再求完整单应；最终在几何校正图上
  重新检测标记并输出相对版图坐标的残差。暗角前后标记质心漂移单独核验。
- 融合：严格按 `z_order` 升序逐层 source-over，alpha 使用各层声明的不透明度，
  颜色取各层声明的十六进制色值。
- 轮廓：沿真值轮廓法向搜索梯度峰，计算亚像素法向偏差，按 `solder_ball` 与
  `bond_wire` 分组输出均值、P95、最大值、点/结构超限数。

## 错误与复现

- 去卷积估计失败、边缘度量冲突或参数越界时抛出带业务错误码的
  `BusinessError`；该样本只写 `error.json`，不写展示图或叠合图。
- 每张样本的输入哈希、算法版本和有效参数共同形成指纹。指纹未变时直接复用，
  强制重跑使用原子目录替换，输出 PNG/JSON 均为确定性编码。
- `incremental-demo` 会把两张不同样本分别改动去卷积与暗角参数，证明只有目标
  样本被处理、其余样本逐文件哈希不变，最后恢复基线并证明输出字节完全还原。
