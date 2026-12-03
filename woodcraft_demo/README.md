# 木作工序轨迹约束演示系统（woodcraft-traj）

把木作工序文字（榫眼开凿、锯切修边、刨削找平、打磨收光……）转成**以工具端点轨迹为约束**的确定性演示帧序列，并提供教师可核对的步骤覆盖清单、逐帧偏差曲线与 SQLite 轨迹回看。全部素材由本地固定种子生成器构造，只使用 NumPy、Pillow 与 Python 标准库（`sqlite3`），不接入任何在线服务、数据集或预训练权重。

## 快速开始

```bash
cd woodcraft_demo
python3 -m woodcraft verify --workspace workspace/acceptance   # 全量验收自检（推荐先跑）
bash run_demo.sh                                               # 生成+canonical 流程+验收+pytest
```

环境：Python 3.10+（开发验证使用 3.14），依赖 `numpy`、`Pillow`（见 `requirements.txt`，当前机器的 `python3` 已具备）。可选 `pip install -e .` 后使用 `woodcraft` 命令。

### 常用命令

```bash
# 1) 生成一个确定性样本（process.txt + workpiece.png + tools/*.png + truth.json）
python3 -m woodcraft generate --seed 20261204 --out workspace/sample_seed_20261204

# 2) 对样本跑完整流水线（帧、索引、曲线、报告、SQLite）
python3 -m woodcraft run-sample \
  --sample workspace/sample_seed_20261204 --seed 20261204 \
  --out workspace/run_canonical --db workspace/woodcraft.db \
  --sample-id sample_seed_20261204

# 3) 任意“帧索引 + 工序文本”的覆盖核对（缺步/乱序）
python3 -m woodcraft coverage --index workspace/acceptance/scenario_swapped/frame_index.csv \
  --text workspace/acceptance/sample_swapped/process.txt

# 4) 按步骤编号查询 SQLite 轨迹记录 / 重放帧区间（GIF + 联系表）
python3 -m woodcraft query --db workspace/woodcraft.db --sample-id sample_seed_20261204 --step 3
python3 -m woodcraft replay --db workspace/woodcraft.db --sample-id sample_seed_20261204 --step 3

# 5) 验收自检（对照 truth.json 真值 + 全部错误码情景 + 同种子确定性）
python3 -m woodcraft verify --workspace workspace/acceptance
```

## 目录与模块

| 模块 | 职责 | 对应要求 |
| --- | --- | --- |
| `woodcraft/parser.py` | 工序文本解析、方向向量/锚点/帧数推算，`E_STEP_PARSE` 行号+字段 | 要求 1 |
| `woodcraft/tools.py` | 已知工具注册表与最长别名匹配、部位锚点词表 | 要求 1 |
| `woodcraft/generator.py` | 固定种子生成 4–7 道工序文本、工件/工具轮廓 PNG、`truth.json` 真值 | 要求 6 |
| `woodcraft/vision.py` | NumPy 掩膜/连通域/孔洞填充/PCA/标记质心端点定位 | 要求 2、4 |
| `woodcraft/calibration.py` | 轮廓分割、四边形拟合、端点标定、工作台平面方程与方向换算/行程裁剪 | 要求 2 |
| `woodcraft/geometry.py` | 单位向量、平面投影、射线-多边形行程、凸包/RDP | 要求 2 |
| `woodcraft/trajectories.py` | 每步关键帧序列（循环往复行程）与裁剪记录 | 要求 2 |
| `woodcraft/latent.py` | 条件编码、种子随机源潜变量推进、姿态条件修正、确定性摘要 | 要求 3 |
| `woodcraft/tool_art.py` / `renderer.py` | Pillow 程序化工具绘制与逐帧 PNG 写出、回放 GIF/联系表 | 要求 3 |
| `woodcraft/evaluate.py` | 帧上端点定位、逐帧欧氏偏差、均值/最大/峰值帧、`E_TRACK_DRIFT`、曲线 CSV/PNG | 要求 4 |
| `woodcraft/coverage.py` | 连续区间核对、遗漏步骤、起点顺序乱序判定 | 要求 5 |
| `woodcraft/metadata.py` | `frame_index.csv/json` 导出与 `E_META_GAP` 覆盖/归属校验 | 要求 8 |
| `woodcraft/storage.py` | SQLite 事务写入 `samples/steps/frame_meta`，按步查询与帧区间回看 | 要求 7 |
| `woodcraft/scenarios.py` | 缺步/互换/漂移/元缺口/解析错误夹具构造 | 验收 |
| `woodcraft/pipeline.py` | 全流程编排与报告落盘 | 全部 |
| `woodcraft/verify.py` | 验收自检，输出 `acceptance_report.json` | 验收 |
| `tests/` | pytest 单元/端到端测试 | 回归 |

## 关键约定与公式

- **坐标系**：工件坐标系以木板长向为 `+X`、宽向为 `+Y`、接触面（上表面）为 `z=0`、法向 `+Z`。生成器使用固定斜投影相机把毫米坐标映射到 720×460 像素；标定从工件 PNG 恢复顶面四边形 `Q00,Q10,Q11,Q01` 与每毫米像素基向量 `AX/AY`（并从侧面厚度估计法向投影）。
- **方向换算**：文本方向（`沿 +X 轴`、`沿 -Y`、`斜向 (0.7071,0.7071,0)`）先投影到接触面 `d_plane = d - (d·n)n`，再经 `d_px = d_x·AX + d_y·AY` 归一化为图像单位方向；纯法向方向在平面上无切向行程，会明确报错。
- **行程与裁剪**：请求像素行程 `L_req = stroke_mm · |d_px|`；从锚点像素沿方向求与平面四边形（内缩 8px）的射线交点得到可用上限 `T_max`；`L_eff = min(L_req, T_max)`，`crop = L_req - L_eff` 写入每步 `crop_record` 与报告。
- **期望帧数**：单单程帧数 `f = max(8, ceil(stroke_mm / 6))`；一个循环含一次工作行程与一次空程返回，故 `expected_frames = cycles · 2 · f`。生成器真值、解析器、流水线使用同一公式。
- **确定性**：所有随机源来自 `np.random.default_rng(SeedSequence([seed, ...]))`；绘制无随机、无时间戳。同配置重跑时全部帧 PNG 哈希、`frame_index` 语义字段、潜变量 `z/residual/theta` 数组逐值一致（`verify` 第 6 项专门核对）。
- **轨迹约束生成**：参照关键帧 `ref[t]` 来自标定平面；潜变量 `z_{t+1}=0.82z_t+0.18·W_cond·c_t+ε_t`，解码残差 `res=1.6·W_dec·z` 为亚像素级有界扰动；姿态角 = 运动方向角 + 工具 rake + 循环节律摆动 + 潜变量修正。演示帧中工具端点即解码位置，并在端点绘制高对比洋红标定圆点供评估定位。

## 业务码

- `E_STEP_PARSE`：未知工具名或缺循环次数/单次行程；报告含 `line_no`（文本 1-based 行号）与 `field`。解析失败时流水线不打开/写入 SQLite。
- `E_TRACK_DRIFT`：某步最大端点偏差超过 `--tol`（默认 10px）；`evaluation.json` 给出平均/最大偏差与峰值帧号，`deviation_curve.csv/png` 给出逐帧曲线。
- `E_META_GAP`：帧索引未覆盖全部生成帧或存在未归属/越界步骤；报告含 `frame_no` 列表。

## 产物（以 `workspace/run_canonical/` 为例）

- `frames/frame_00000.png …`：与期望帧数一致的演示帧序列。
- `frame_index.csv` / `frame_index.json`：帧号、步骤编号、端点坐标、偏差值、帧路径，可直接映射播放器帧区间到步骤。
- `reports/coverage.json`、`charts/coverage_timeline.png`：覆盖清单（`covered/missing/out_of_order`）与时间线。
- `reports/evaluation.json`、`reports/deviation_curve.csv`、`charts/deviation_curve.png`：贴合度指标与漂移曲线。
- `reports/plane_constraint.json`、`reports/tool_calibration.json`、`reports/trajectories.json`、`reports/pipeline_report.json`：标定与轨迹参数。
- `latents/step_XX_latent.npz`：完整潜变量序列；SQLite `workspace/woodcraft.db` 的 `steps.latent_summary_json` 保存摘要与 `latent_sha256`。
- `replay/step_XX_sheet.png`：每步抽样联系表；`woodcraft replay` 另出 GIF。
- `workspace/acceptance/acceptance_report.json`：验收逐项结果。

## 验收情景

`python3 -m woodcraft verify` 会自动构造并核对：

1. 同种子生成器字节一致、不同种子样本不同、工序数 4–7；
2. 解析字段与 `truth.json` 一致；标定端点/四边形对真值误差分别 ≤3px / ≤5px；
3. 规范样本帧数、覆盖、无漂移、SQLite 完整步骤；
4. 生成帧端点对照真值的偏差统计（均值 ≤6px、最大 ≤12px）与峰值帧自洽；
5. 同种子双目录重跑：帧哈希、元数据、潜变量、DB 摘要一致；
6. `bad_unknown_tool.txt`（第 6 行未知工具）与 `bad_missing_cycles.txt`（第 4 行缺循环次数）精确报出 `E_STEP_PARSE` 行号/字段且不写库；
7. 缺步视频（删除真值中间一步）→ `missing_steps=[该步编号]`；
8. 两步互换视频（块序 `[1,3,2,4]`）→ `out_of_order_steps=[2,3]`；
9. 第 3 步注入 20px 峰值漂移 → `E_TRACK_DRIFT` 且峰值帧号等于该步末帧；
10. 元数据清空第 11 帧归属 → `E_META_GAP` 报告帧号 11；
11. CLI `--help`、`coverage`、`query`、`replay` 烟测。

也可运行 `python3 -m pytest -q` 执行 `tests/` 下的回归测试。
