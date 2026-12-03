# LeafMorph 离线植物器官线稿与术语核验工具

本项目在本地离线环境完成植物叶脉结构提取、形态描述术语对齐、确定性结构线稿生成与出版前核查。输入、样本、术语表、线稿、报告和复核清单全部保存在仓库内；运行时不访问网络。

## 环境与安装

要求 Python 3.10+，运行依赖只有 NumPy 与 Pillow：

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements.txt
```

也可以使用仓库内环境直接运行：

```bash
python3 -m leafmorph --help
```

## 快速运行

先按固定配置生成样本，再运行完整管线和独立验收：

```bash
python3 -m leafmorph generate-samples --config config/default.json
python3 -m leafmorph run --config config/default.json
python3 -m leafmorph verify --config config/default.json
python3 -m leafmorph history --config config/default.json --species SYN-001
```

也可安装为命令后使用 `leafmorph`：

```bash
python3 -m pip install -e .
leafmorph run --config config/default.json
```

`config/default.json` 固定了种子、图像尺寸、样本数、每物种器官数、生成步数与步长、置信度阈值和复核阈值。每个物种可单独运行：

```bash
python3 -m leafmorph run --config config/default.json --species SYN-002
```

## 管线组成

- 样本生成：按归一化控制点绘制一级脉三次贝塞尔曲线，逐条绘制二级脉起点、侧向、分支角与弯曲方向，再叠加确定性明暗、噪声和短噪声刺。输出 `scan.png` 与含主脉点列、二级脉真值角和噪声刺标记的 `ground_truth.json`。
- 叶脉提取：Otsu 灰度阈值、连通域清洗、纯 NumPy Zhang–Suen 细化；沿骨架从叶尖到叶基选取纵向连续性最佳的主脉路径，将主脉以外的连通脉段按起点位置、走向角和长度切分。短噪声刺及骨架伪段以低置信度写入 `rejected_branches`，不进入生成条件。
- 术语对齐：按器官上下文匹配术语别名，建立形状、脉序、边缘等约束；对词表缺失术语输出 `UNLISTED:<术语>`，对同一器官互斥形状/脉序输出冲突记录并保留冲突标记。
- 线稿生成：以提取脉序、实测尺寸和对齐约束为基础，在器官轮廓内按给定 `steps` 与 `step_length` 分阶段加入脉段和轮廓点。所有几何点、栅格化方式和输出字节均确定，不含时间戳或随机状态。
- 形态核查：按二级脉分支角偏差、主脉相对长度和器官长宽比例计分。低于阈值、尺寸越界、术语缺失/冲突或存在脉序区域的器官进入人工复核清单；脉序越界区域以器官线稿画布坐标 `[x0,y0,x1,y1]` 标出。
- 版本化存储：样本版本由脉序配置、种子、描述和尺寸内容摘要确定；输出版本还包含扫描图、真值、术语表、提取/生成/核验参数及管线 schema 摘要。相同输入重跑进入同一版本目录，输入变化则生成新版本目录并保留旧版。

## 本地数据

- 固定种子样本源文件：`config/default.json`、`data/samples/SYN-001..003/`
- 样本生成结果：`data/samples/<species_id>/<sample_version>/`
- 形态学术语表：`data/glossary/morphology_terms.json`
- 器官尺寸参考量程：`data/reference/organ_size_reference.json`
- 每个物种的线稿、结构、对齐结果、报告与复核清单：`local_store/<species_id>/<task_id>/<input_version>/`
- 任务版本索引：`local_store/<species_id>/<task_id>/history.json`
- 当前版本指针：`local_store/<species_id>/<task_id>/latest.json`
- 独立验收记录：`local_store/_verification/<task_id>/verification.json` 与 `verification.md`

术语条目固定包含 `code`、`organ`、`shape_description`、`ratio_interval`，并可带 `branch_angle_interval_deg`、`main_vein_relative_length_interval`。器官尺寸参考表记录各器官的合理长、宽与比例量程；物种尺寸文件以毫米记录 `length_mm` 与 `width_mm`，报告中的比例统一按 `length_mm / width_mm` 计算，越过参考量程的器官也会进入复核清单。

## 输出文件

每个版本目录包含：

- `structure.json`：主脉点列、分支起点参数、分支角、置信度、剔除伪分支、生成条件和真值核对摘要
- `alignment.json`：器官术语约束、允许区间、缺失术语与冲突标记
- `lineart.json`：轮廓与脉序点列、每级生成步骤点数、器官比例、分支角与点列摘要
- `lineart_<organ>.png`、`lineart_plate.png`：黑白线稿位图
- `report.json`、`report.md`、`report_rows.csv`：固定字段顺序的器官—术语核验报告，数值统一保留三位小数
- `review.json`、`review.md`、`review.csv`：人工复核器官清单及失配术语、脉序区域坐标
- `truth_check.json`：固定种子真值与提取结果的主脉距离和二级脉角差对照
- `size_reference.json`：本次使用的器官尺寸参考量程
- `manifest.json`：任务、物种、输入版本、样本版本、输入摘录和全部输出文件 SHA-256

## 验收结果

当前 `config/default.json` 的三份固定种子样本均通过独立验收：

| 物种 | 主脉最大偏差 | 二级脉最大角差 | 尺寸越界复核 | 双次重跑 |
|---|---:|---:|---|---|
| SYN-001 | 2.799 px | 2.096 deg | 花瓣进入清单且比例失配降分 | 逐字节一致 |
| SYN-002 | 3.281 px | 3.673 deg | 叶冲突、萼片缺失术语进入清单 | 逐字节一致 |
| SYN-003 | 2.474 px | 2.515 deg | 无越界样本 | 逐字节一致 |

验收阈值配置为主脉距离 5 px、分支角差 5 deg、复核得分阈值 85 分。`verify` 同时检查真值、尺寸越界路由、报告清单以及两次运行的 16 个版本文件哈希。

## 自动化测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖固定种子样本逐字节复现、真值角度核对、描述术语缺失/冲突、越界尺寸复核与降分、线稿和报告重跑一致，以及术语表更新后的版本保留。
