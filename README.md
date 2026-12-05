虚拟拍摄棚的现场调色师在拼接多路机位的预览画面时发现，画面四角比中心明显偏暗，同一块渐变背景在相邻拼接块之间出现可见的亮度台阶，且台阶位置随拼接顺序漂移。调色师无法判断明暗不均是镜头暗角增益没除干净，还是分块色调映射在块边界上的曲线不一致造成的，也无法确定拼接台阶究竟来自哪一块的哪个边界。现场拍摄无法重来，调色师手头只有按固定种子生成的合成预览帧、已知暗角增益真值、分块映射曲线参数与拼接块边界描述，需要一套本机可反复运行的程序，把暗角校正、分块色调映射与接缝归因合成在一条处理链里，输出可核对的校正结果与台阶诊断清单。

任务环境与准备：
准备 Python 运行环境，安装 NumPy 与 Pillow（Pillow 用于读写合成预览帧），无需其他系统组件。
在仓库内放置合成预览帧、暗角增益真值场与分块边界描述，运行入口读取本地文件并完成全量处理链。

业务要求：
1. 解析合成预览帧、暗角增益真值场与拼接块边界描述，校验帧尺寸、增益场定义域与块边界是否闭合，对越界或非闭合块以块编号标记并输出合法几何清单。
2. 按逐像素暗角增益场对预览帧做平场校正，输出校正帧与增益作用明细，并核对校正后各分块与中心的平均亮度偏差在给定容差内。
3. 对每个拼接块独立施加其分块色调映射曲线，输出逐块映射后的亮度图与曲线参数使用记录，保证映射只作用于所属块内部像素。
4. 沿共享块边界统计两侧亮度差，生成逐边界台阶幅度清单并标出超阈值边界，将台阶来源初判为暗角残差、曲线不一致或衰减参数错配中的一类。
5. 对判为曲线不一致的边界，用两侧曲线在共同亮度区间上的解析差值复核归因结论，输出归因依据与复核后的边界清单，误判按注入的已知成因真值统计。
6. 在单块映射曲线参数调整后仅重算该块及其相邻边界，并与全量重算逐像素及逐边界比对，给出一致结论及首个分歧边界编号。
7. 以固定整数种子重跑两次，核对校正帧、逐块映射图、边界台阶清单与归因结论逐字段一致。
8. 把校正帧、边界台阶清单与归因结论持久化到 SQLite，参数调整后能识别版本变化并区分已提交块与待重算块。

验收：
以暗角增益真值、注入成因标注与解析曲线差值为依据核对台阶归因，并验证局部重算与全量逐边界一致。

---

## 本机实现与运行

本仓库已实现一条仅依赖 Python 标准库、NumPy 与 Pillow 的可重复处理链。入口为 `run_pipeline.py`（`main.py` 是等价别名）；无参数时执行完整 `all` 流程。

### 环境准备

```bash
python3 -m pip install -r requirements.txt
# 或使用脚本
bash scripts/setup_env.sh
```

已验证环境：Python 3.14、NumPy 2.5.5、Pillow 13.0.0。

### 一键运行

```bash
python3 run_pipeline.py all
```

该命令会：

1. 用固定整数种子 `20261206` 重新生成/确认 `data/` 下的合成帧、增益场和边界描述；
2. 校验帧尺寸、增益定义域、矩形闭合和共享边界几何；
3. 用真值增益做平场校正并检查块—中心亮度偏差；
4. 对 8 个合法块分别施加解析色调映射曲线；
5. 统计 7 条共享边界的两侧亮度差并归因；
6. 用共同亮度区间的解析曲线差复核曲线类结论，并与注入真值统计；
7. 同种子重跑两次并逐字段比对；
8. 调整 `B02.attenuation`（`0.10 -> 0.14`），只重算 `B02` 与相邻的 `E01-B01-B02`、`E02-B02-B03`，再与全量重算比较；
9. 将帧、边界清单、归因、参数版本和重算事件写入 `outputs/studio_seam.db`。

也可分步运行：

```bash
python3 run_pipeline.py prepare
python3 run_pipeline.py validate
python3 run_pipeline.py run
python3 run_pipeline.py determinism
python3 run_pipeline.py local-check
python3 run_pipeline.py recompute --block B03 --param gamma --value 0.95
python3 -m unittest discover -s tests -v
```

### 输入文件

- `data/preview.png`：1280×640、8-bit RGB 合成预览帧；由固定种子、全局渐变、径向暗角增益、轻微噪声和两类残留/曲线缺陷生成。
- `data/vignette_gain.npy`：`float64`、形状 `(640, 1280)` 的照明增益真值 `g(x,y)`，形成关系为 `raw = scene * g`，校正公式为 `corrected = raw / g`。
- `data/block_boundaries.json`：帧/增益契约、容差、8 个合法条带块、2 个故意异常块、7 条共享边界、各块曲线参数和仅用于评分的 `injected_cause`。

故意保留的异常几何记录：

- `B-BAD-OOB`：矩形 `[1200,0,1400,640]` 超出 1280 px 帧宽；
- `B-BAD-OPEN`：`closed=false`，标记为非闭合块。

二者会被排除在处理几何之外，并在 `outputs/geometry_validation.json`、`outputs/invalid_geometry.csv` 和 `outputs/run_summary.json` 中按块编号列出；合法几何为 `B01`–`B08`。

### 曲线与诊断规则

分块曲线族为：

```text
T(v; gamma, attenuation, offset) =
    clip(v^gamma - attenuation * v * (1-v) + offset, 0, 1)
```

边界统计使用共享线两侧各 4 px 条带，按同一坐标配对，并输出：

- 校正后未映射两侧亮度差 `flat_delta_a_minus_b`；
- 映射后实测台阶 `mapped_delta_a_minus_b` 与 `abs_mapped_delta`；
- 两侧曲线在配对共同亮度上的解析差；
- 在两侧 1%–99% 亮度交集上的 257 点解析差值；
- gamma 项与 attenuation 二次核项的解析贡献分解。

初判规则：

- 校正后输入侧差异显著且曲线解析差可忽略：`vignette_residual`；
- gamma/形状项主导且参数差异超过 `0.015`：`curve_inconsistency`；
- gamma 相同而 `attenuation` 差异主导：`attenuation_mismatch`。

曲线类边界必须通过符号一致性、实测—解析拟合误差（容差 `0.006`）和曲线解释比例检查；随后用 `injected_cause` 计算初始/复核准确率与混淆矩阵。分类器本身不读取注入真值，真值只用于验收统计。

### 本次固定夹具结果

| 边界 | 实测 `A-B` | 阈值 | 初判/复核 | 注入真值 |
| --- | ---: | ---: | --- | --- |
| `E01-B01-B02` | `+0.05642` | 0.025 | `curve_inconsistency` | `curve_inconsistency` |
| `E02-B02-B03` | `+0.05442` | 0.025 | `attenuation_mismatch` | `attenuation_mismatch` |
| `E03-B03-B04` | `+0.04848` | 0.025 | `vignette_residual` | `vignette_residual` |
| `E04-B04-B05` | `-0.09708` | 0.025 | `curve_inconsistency` | `curve_inconsistency` |
| `E05-B05-B06` | `-0.06675` | 0.025 | `attenuation_mismatch` | `attenuation_mismatch` |
| `E06-B06-B07` | `+0.04376` | 0.025 | `vignette_residual` | `vignette_residual` |
| `E07-B07-B08` | `+0.07819` | 0.025 | `curve_inconsistency` | `curve_inconsistency` |

验收数字：

- 几何校验：8 个合法块、2 个异常块、7 条合法边界，拓扑连通；
- 平场校正：8 个块相对中心 ROI `[560,240,720,400]` 的最大平均亮度偏差为 `0.007934`，小于容差 `0.015`；
- 归因核对：初始与复核均为 `7/7` 正确，误判边界列表为空；
- 固定种子重跑：校正帧、映射图、边界清单和归因字段逐字段一致，核心文件 SHA-256 相同；
- 局部重算：`B02` 参数调整后仅重算 `B02` 与 `E01/E02`；局部映射图与全量调整结果逐像素完全相等，边界/归因记录完全一致，首个分歧边界编号为 `null`。

### 主要产物

- `outputs/corrected_frame.png`、`outputs/corrected_luminance.npy`：校正帧；
- `outputs/gain_application_detail.csv`、`outputs/gain_application_maps.npz`：增益作用明细与增益/反增益场；
- `outputs/block_correction_check.csv`：块—中心亮度偏差核对；
- `outputs/block_mapping_records.csv`、`outputs/block_maps/`：曲线参数使用记录与逐块映射亮度图/PNG；
- `outputs/geometry_validation.json`、`outputs/legal_blocks.csv`、`outputs/legal_boundaries.csv`、`outputs/invalid_geometry.csv`：几何校验与合法清单；
- `outputs/boundary_seams.csv`、`outputs/boundary_seams.json`：逐边界台阶清单；
- `outputs/attribution_review.csv`、`outputs/curve_inconsistency_review.csv`、`outputs/attribution_truth_score.json`：归因依据、复核清单和真值统计；
- `outputs/determinism_check.json`、`outputs/determinism/run_1|run_2/`：两次重跑核对；
- `outputs/local_recompute_check.json`、`outputs/local_recompute/`：局部/全量比对与产物；
- `outputs/run_summary.json`：总体验收摘要；
- `outputs/studio_seam.db`：SQLite 持久化库，包含 `runs`、`frames`（校正 PNG 与映射 NPY BLOB）、`boundary_seams`、`attribution_reviews`、`block_parameter_versions`、`block_state`、`recompute_events` 等表。

SQLite 中参数调整会写入新的 `block_parameter_versions`，并将目标块状态先置为 `pending_recompute`；局部重算成功后写入新的 `run`/边界/归因记录和 `recompute_events`，再把目标块更新为 `committed`。`outputs/local_recompute_check.json` 的 `database.block_states_after_adjustment_pending` 与 `block_states_after_recompute_committed` 保留了两个状态快照。

### 可视化核对（辅助）

`outputs/visual_check/profile_overview.png` 给出中心横向亮度剖面：灰线为原始帧（含明显径向暗角），蓝线为真值增益校正后（暗角趋势消失，仅保留两条注入残差衰减），橙线为分块映射后的台阶。`outputs/visual_check/mapped_seam_crops_contrast.png` 是 7 条边界的对比度增强局部条带。
