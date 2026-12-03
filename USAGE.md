# 洞穴测绘遮蔽诊断工具（Cave Survey AO Diagnostic）

固定种子确定性生成洞穴点云与断面重建三角网格，构建深度/法线缓冲，做半球环境遮蔽与接触阴影估计、边界保持去噪、遮挡边界分类、增量重算，并把测站成果持久化到 SQLite，最后通过 Flask 交互视图或 ASCII 复核。

## 环境

- Python 3.10+（开发环境为 WSL Ubuntu + Python 3.14，已装 NumPy 2.x / Flask 3.x）。
- 依赖仅 `numpy`、`Flask`（见 `requirements.txt`）。

```bash
python3 -m pip install -r requirements.txt   # 当前基础解释器已满足
# 或创建隔离环境：
bash setup_env.sh && ./.venv/bin/python run_cave.py verify
```

所有数据均由固定种子 `20261203` 本地生成，不访问网络或外部数据集；SQLite 在首次写入时于仓库根目录创建 `cave_survey.db`。

## 一键验收

```bash
python3 run_cave.py verify            # 全质量（128 方向 / 16 步进），约数分钟
python3 run_cave.py verify --quick   # 快速（56/12），用于迭代
```

报告写入 `outputs/acceptance_report.json`，逐项覆盖：

1. 确定性：两次生成的顶点/面/相机/真值数组与序列化文件逐字节一致；
2. 真值容差：5 个指定像素的遮蔽估计 vs 生成器解析真值（凹腔/支洞为圆锥立体角闭式解，突岩为圆柱-地板立体角 Simpson 积分），并与独立的精确光线-网格参考（512 方向）互证；
3. 边界一致性：凹腔轮廓/突岩投影边缘/支洞入口三类边界带与人工构造锚点的中位像素距离；
4. 增量一致性：凹腔局部加深（网格改动）与相机微扰后，增量重算与全量重算的 `ao_raw / ao_denoised / contact / boundary_label / boundary_source` 逐像素 `array_equal`；
5. SQLite：已提交版本拒绝覆盖（`E_STATION_COMMITTED`）、测站顺序错乱返回 `E_STATION_ORDER` 且回滚不改动已有成果、读写往返一致；
6. 极端性质：开阔地板 AO≈0、五面封闭腔后壁 AO>0.85；
7. 退化标记：空网格全部像素标记无覆盖，针状三角形入报告；
8. Web/ASCII：Flask 路由与像素采样追踪 API、ASCII 缩略图与偏差清单可用。

## 常用命令

```bash
python3 run_cave.py generate                 # 生成 data/generated/（npy/json/csv）
python3 run_cave.py bootstrap                # 跑全部 5 个视角、写缓存、提交 SQLite
python3 run_cave.py run --sid st03_closeup   # 单视角：流水线 + outputs/runs/<sid>.npz/json
python3 run_cave.py run --sid st04_branch_closeup --commit
python3 run_cave.py ascii --sid st03_closeup --width 110
python3 run_cave.py serve                    # http://127.0.0.1:8791/ (use --port to change)
python3 run_cave.py db-info
python3 -m pytest tests/ -q                  # 单元测试 + 快速端到端验收
```

全局可选参数 `--samples/--steps/--radius/--seed/--data-dir/--run-dir/--db` 放在子命令前，例如 `python3 run_cave.py --samples 256 run --sid st05_rock_closeup`。

## 视角（session）

| sid | 测站/类型 | 内容 | 真值探针 |
|---|---|---|---|
| `st01_oblique` | ST-01 斜视 | 主通道远端推进视角，可见三类结构投影 | `OB_OPEN_FLOOR`（开阔地板=0） |
| `st02_oblique` | ST-02 斜视 | 靠近构造区的第二测站 | `OB_OPEN_ST02`（开阔地板=0） |
| `st03_closeup` | ST-03 近景 | 凹腔 + 突岩同框 | `CU_RECESS`（凹腔底帽 0.853） |
| `st04_branch_closeup` | ST-04 近景 | 沿支洞轴正视支洞 | `OB_BRANCH`（支洞端帽 0.781） |
| `st05_rock_closeup` | ST-05 近景俯视 | 突岩与接触阴影 | `CU_ROCK`（岩侧地板 0.223，接触=True） |

## 模块结构

- `cave_survey/generator.py`：固定种子扫掠断面网格（含凹腔/突岩/支洞）、点云、相机、解析真值、构造锚点、`grid_cell_map.csv/json` 单元→生成参数映射。
- `cave_survey/raster.py`：透视正确深度缓冲、屏幕导数法线（朝向翻转）、退化位标记（无覆盖/零导数/针状三角）。
- `cave_survey/ao.py`：Fibonacci 低差异半球方向、半径内步进深度比较、AO 因子、接触阴影、逐像素方差、单像素采样追踪；分块向量化。
- `cave_survey/denoise.py`：空间×值域双边保边平滑与滤波差异/Top 像素噪声报告。
- `cave_survey/boundaries.py`：Sobel 梯度、8 连通边界带、最小长度、锚点 EDT 匹配 + 标签投票分类三类来源。
- `cave_survey/incremental.py`：缓冲变化/可见三角形变化/新暴露新遮挡分析、查询足迹 EDT 光晕、受影响像素子集重算、与全量逐像素比对。
- `cave_survey/storage.py`：SQLite 测站/成果/审计表、提交不可变与顺序校验。
- `cave_survey/web.py` + `cave_survey/web/`：Flask API 与零依赖单页视图（图层叠加、点击像素采样极坐标与真值对照、超差高亮、边界清单、ASCII）。
- `cave_survey/ascii_view.py`：无头 ASCII 遮蔽缩略图、边界字母、接触阴影、真值偏差与滤波清单。
- `cave_survey/reference.py`：精确光线-三角形参考 AO，用于校验解析真值。
- `cave_survey/verify.py`：验收套件。

## 增量重算的一致性保证

AO 单像素结果是其输入（该像素位置/法线 + 确定性采样序列 + 深度缓冲查询）的纯函数。网格局部改动后，先全量重光栅得到新缓冲并与旧缓冲逐像素 diff；AO 像素 `p` 的查询足迹半径 `footprint_radius[p]` 记录了其所有采样查询相对 `p` 的最大屏幕偏移。令 `C` 为缓冲变化像素集，则 `dist(C,p) <= footprint_radius[p] + 2px` 的像素才可能读到变化的缓冲项，其余像素复用旧值与全量重算逐位等价；受影响像素用同一内核重算，随后对完整图重跑确定性的双边滤波与边界检测。`verify` 以 `np.array_equal` 验证最终四类产物完全一致。

## 诊断叙事

同一凹腔在 ST-01/ST-02 斜视图中处于不同视角与画面边缘，原始采样图受噪声与视角近似影响可能明暗不一；工具通过逐像素采样方差、保边滤波前后差异、梯度边界带与构造锚点对应关系，把“采样抖动/视角近似”与“真实遮挡边界”区分开，并由专用近景视角的解析真值给出裁决。
