# Can Label Inspector — 易拉罐曲面标签弯曲文字字符级校对工具

纯本机离线运行的 Python 工具（仅依赖 **NumPy + Pillow**），把罐面摊开图上沿曲率
排布的弯曲文字拟合为行、沿基线法向切到字符四点框，并对照设计稿路径/字号与
CMYK 色版、套准标记，输出字符定位结果与印刷异常清单，并用固定种子合成样本
在已知真值上核对行召回、字符误差与归因。

## 快速开始

```bash
cd can_label_inspector
python3 -m pip install -r requirements.txt   # 环境已含 numpy/pillow 时可跳过

# 一键：生成 5 个固定种子样本 → 逐例检测+真值评估 → 字节级确定性比对
./run_demo.sh
# 等价于：
python3 -m can_label.cli demo --config configs/sample_generation.json \
    --out-dir output --fail-on-check

# 跑单元/端到端测试
./scripts/run_tests.sh
```

`demo` 产物：

- `output/samples/<case>/`：合成展开图、设计稿、四张色版、色版配置、真值、真值
  笔画掩膜、生成参数；
- `output/runs/<case>/char_localization.json`：字符定位结构化结果；
- `output/runs/<case>/print_anomalies.json`：印刷异常清单；
- `output/runs/<case>/candidate_mask.png`：二值文字候选掩膜；
- `output/runs/<case>/evaluation_report.json`：真值核对与三环节归因；
- `output/acceptance_summary.json`：全部变体的验收汇总与确定性结论。

## 命令行入口

```bash
# 正式检测：读入展开图、设计稿、色版配置，写出两份结构化文件
python3 -m can_label.cli inspect \
  --image   output/samples/base/image/label_unfolded.png \
  --design  output/samples/base/design/design.json \
  --plates-config output/samples/base/color_config.json \
  --out-dir output/runs/base \
  --config  configs/inspect.json \
  --ground-truth output/samples/base/ground_truth.json \
  --timeout 120

# 只生成样本（参数可在 configs/sample_generation.json 调整，同参数重跑一致）
python3 -m can_label.cli generate-sample \
  --config configs/sample_generation.json --cases base,tight_spacing \
  --out-dir samples
```

退出码与 JSON 错误码（错误信息输出到 stderr，JSON 体含 `error_code`）：

| 退出码 | error_code | 含义 |
|---|---|---|
| 0 | — | 成功 |
| 2 | `E_INVALID_ARGUMENT` / `E_INVALID_CONFIG` | 参数非法或配置 JSON 错误 |
| 3 | `E_INPUT_NOT_FOUND` | 输入图像/设计/色版/配置文件不存在 |
| 4 | `E_TIMEOUT` | 超过 `--timeout` 秒（SIGALRM 看门狗） |
| 5 | `E_INTERNAL` | 未预期内部错误 |

所有 JSON 以 `sort_keys=True`、固定 3 位小数、`\n` 结尾、UTF-8 字节写出；同一
输入两次运行的 `char_localization.json`、`print_anomalies.json` 与
`candidate_mask.png` 字节一致（`demo` 内自动校验并写入
`acceptance_summary.determinism`）。

## 输入文件约定

- **展开图**：RGB/灰度栅格 PNG（合成样本为 1280×900）。
- **设计稿 JSON**（`design.json`）：画布、字号参数、内置矢量字体的字宽/笔画
  长度/名义字形框表，以及每行 `text`、`plate`、`font_size`、`tracking_units`、
  `start_arc` 与曲线路径（`quadratic` 或 `multi_quadratic` 段）。
- **色版配置 JSON**（`color_config.json`）：`plates` 色版相对路径（C/M/Y/K
  单通道灰度图，白=无墨）、`reference_plate`、`registration_marks` 基准标记
  坐标与搜索半径。
- **真值 JSON**（可选）：每行曲线路径与每个字符的四点框/中心/宽高/注入缺陷，
  供 `evaluate` 统计。

## 处理流程（对应业务要求 1–6）

1. **笔画提取** (`extract.py`)：Otsu（带 170–208 钳制）阈值 → 两遍 union-find
   8 连通体 → 面积/包围盒/长宽比/PCA 方向/chamfer 笔画宽度/响应强度；面积小于
   `min_noise_area` 的单点噪斑剔除并计数；致密小圆点经 42px 密度网格+膨胀区域
   判定为半色调网点并整区排除（计数 `halftone_component_count`），孤立小圆点
   保留为文字候选（可能是断笔碎片）；套准标记邻域先掩膜。输出
   `candidate_mask.png` 与 `components` 特征表。
2. **行聚类与基线拟合** (`lines.py`)：按 x 扫描的曲线跟踪，用拟合二次抛物线
   外推做局部法向残差分配；合并pass按联合拟合残差+接点邻近合并过拆片段；
   对高残差/曲率突变区域做沿弧切口搜索：两段沿弧连续、接点间距与切向一致则
   **保留单行**并挂接分段曲线供切字（记录触发连通体编号），法向双峰则拆分过
   合并行；行距极小但独立成线的行对记录 `tight_lines_kept_separate`。每行输出
   序号、二次系数/控制点/弧长/残差、区域边界与连通体清单，全部判断写入
   `line_decisions`（含 `trigger_component_ids`）。
3. **字符切分** (`chars.py`)：行内像素映射到拟合基线的弧长 `s` 与法向 `d`
   坐标；1px 弧长投影直方图 + 近空谷运行定位间隙中心（弧长归一化，适应曲率与
   变字距）；每段按自身像素 `(s,d)` 极值生成 TL/TR/BR/BL 四点框、中心、宽高、
   阅读顺序索引与所属连通体；框由自身像素极值构成，不跨入邻字。
4. **设计对照** (`design.py`)：按设计路径与字号/字宽表预测逐字中心与名义框；
   Needleman-Wunsch 单调序列对齐完成检测行↔设计行、检测字↔设计字映射；按名义
   字形框比对宽高（默认 ±20%/±15%），按相邻字中心距比对间距突变（默认
   `max(8px,25%)`），输出偏差量与 `design_char_index`。
5. **色版缺陷** (`plates.py`, `defects.py`)：
   - 断笔：字符框内出现与主笔画分离、间距 2.5–22px 的笔画状碎片（排除上方
     圆点字形），输出中断间隙框与碎片编号；
   - 缺墨：单通道色版字符框内积分墨量按设计笔画长度×字宽×字号²归一化，低于
     同行中位数 62% 且降幅显著即标记；
   - 套印偏移：在各色版标记 ROI 内取暗像素质心，相对名义基准/参考色版计算
     `dx/dy/方向/像素量`，≥2px 标记，并把异常区域挂到受影响色版的文字行首字
     符索引与全部受影响字符。
6. **真值核对与归因** (`evaluate.py`)：行按序列对齐分数 1:1 匹配（阈值 26px），
   字按中心贪心匹配（15px）；统计行召回/精度、字符召回、中心误差均值/中位/
   P95/最大、漏检与误检清单；对每个漏检/误检行按“候选覆盖→近邻连通体→切分”
   顺序归因到 `stroke_extraction` / `line_clustering` / `char_segmentation`。

每条异常都带 `source_char_index`（`char_localization.json` 的全局字符序号）、
`source_char_id`、行/字内序号、匹配的 `design_line_id/design_char_index`、
`region.bbox/quad` 与测量/偏差/证据，便于复核回溯。

## 合成样本与四类退化变体

`sample_gen.py` 用 `np.random.default_rng(seed + 变体偏移)` 与内置矢量笔画字体
（无需系统字体/网络）确定性生成，参数全部可在 `configs/sample_generation.json`
调整：

| case | 内容 | 内嵌真值/注入 |
|---|---|---|
| `base` | 3 行 MANGO/FRESH/JUICE（K/C/M 版） | N 拉宽 1.30×、R 拉高 1.24×、I 后 +18px 字距、E 底栏断笔、F 色版墨量 0.55 |
| `tight_spacing` | OPEN/FULL/PACK，基线间距 40/46px（约 1em）的平行弧行 | 验证极小行距不合并 |
| `curvature_jump` | GOOD + 双二次 S 形曲率突变 CURVE（接点对齐 R/V 间隙）+ LUCK | 验证曲率突变不断行，触发判断记录连通体 |
| `halftone` | 三行文字 + ~1500 个密度渐变网点 + 160 单点噪斑 | 验证网点不入候选、噪点计数 |
| `registration` | 三行四色 + 四角套准标记，C 版整体平移 (7,-5) | 验证套印偏移方向/像素量 |

同配置同种子重跑，所有 PNG/JSON 字节一致（`generation_manifest.json` 与
`generation_params.json` 记录解析后的参数）。

## 最近一次验收结果（固定种子 20261204）

| case | 行召回 | 字符召回 | 字符中心平均误差 | 验收检查 | 异常 |
|---|---|---|---|---|---|
| base | 1.000 | 1.000 | 0.70 px | 9/9 | 5（与 5 类注入一一对应） |
| tight_spacing | 1.000 | 1.000 | 0.88 px | 6/6 | 0 |
| curvature_jump | 1.000 | 1.000 | 0.92 px | 6/6 | 1（急弯处宽度候选，供复核） |
| halftone | 1.000 | 1.000 | 0.58 px | 6/6 | 0 |
| registration | 1.000 | 1.000 | 0.55 px | 6/6 | 1（C 版偏移 8.60px，方向 right_up，注入 (7,-5)） |

确定性：生成字节一致 PASS、检测输出字节一致 PASS；`python -m unittest` 9 项
测试全部通过。数值随阈值/代码微调可能有小数级变化，以
`output/acceptance_summary.json` 与 `output/runs/*/evaluation_report.json` 为准。

## 目录结构

```
can_label_inspector/
├── configs/
│   ├── sample_generation.json   # 样本/种子/变体/缺陷参数
│   └── inspect.json             # 检测与异常阈值
├── can_label/
│   ├── cli.py / demo.py / pipeline.py
│   ├── sample_gen.py / glyphs.py / typography.py / geometry.py / imaging.py
│   ├── extract.py / lines.py / chars.py / design.py
│   ├── plates.py / defects.py / evaluate.py / report.py
│   └── jsonio.py / errors.py
├── tests/test_pipeline.py
├── scripts/run_tests.sh
├── run_demo.sh
└── requirements.txt
```

## 离线与依赖说明

核心链路只使用 Python 标准库 + `numpy` + `Pillow`；不访问网络、不读取真实包装
图像、不依赖系统字体（样本文字由内置矢量笔画字体渲染）。所有随机数来自固定种子
的 `numpy.random.Generator`。
