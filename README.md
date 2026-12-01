# 匿名牙模网格 · 滑动窗口池化边界归属与梯度守恒工作台

面向义齿设计师的本机离线工作台：读取匿名牙模三角网格（顶点坐标、三角面索引、
逐顶点形态特征向量）与窗口配置（窗口大小、步长、池化类型），沿顶点顺序做
分块滑动最大/平均池化，逐步核对**边界重叠归属**、**双线性上采样夹取**与
**按池化类型回传的梯度守恒**；提供终端交互演示、JSON 运行记录与独立逐顶点
参考实现验收。核心计算仅依赖 NumPy，无网络、无外部服务。

原始需求书归档在 [`docs/TASK.md`](docs/TASK.md)。

## 环境与运行

- WSL Ubuntu + Python 3.10+（本工作区实测 Python 3.14.4 / NumPy 2.5.5，pytest 9.2.0）。
- 安装依赖：`python3 -m pip install -r requirements.txt`（仅 `numpy>=1.24`）。

```bash
python tests/make_samples.py        # 重新生成全部确定性本地样本（仓库已附带产物）
python -m dentalpool.cli verify     # 83 项验收自检：独立参考比对 + E_GRAD 演练 + 夹取
python -m unittest discover -s tests   # 50 个测试用例（另含 18 个 subTest）
python -m pytest -q                 # 同样 50 passed
bash scripts/check.sh               # 一键：造数 → verify → 全套 unittest
```

交互演示入口（三选一）：

```bash
./run_demo.sh                         # 等价于下面的模块入口
python -m dentalpool.demo             # 交互式 REPL（默认读 data/inputs_manifest.json）
python demo.py                        # 根目录便捷入口
python -m dentalpool.cli demo
```

单次非交互运行（打印 JSON 记录并原子写入 `runs/`）：

```bash
python -m dentalpool.cli run --text                       # 人类可读报告
python -m dentalpool.cli run --set window_size=6 --set stride=3
python -m dentalpool.cli run --inject-fault avg_zero_pad # 演练 E_GRAD，进程退出码 5
```

## 本地输入清单

入口清单 [`data/inputs_manifest.json`](data/inputs_manifest.json) 列出网格、配置、
参考实现与合成用例，所有路径相对清单目录解析：

| 文件 | 内容 |
| --- | --- |
| `data/mesh/anonymous_dental_crown.npz` | 主网格包：`vertices (30,3)`、`faces (40,3)`、`features (30,6)`、`feature_names` |
| `data/mesh/anonymous_dental_crown.obj` | 同一牙冠的 Wavefront OBJ（6×5 参数化牙冠表面，行主序顶点，四面尖+中央沟） |
| `data/mesh/anonymous_dental_crown_features.csv` | 逐顶点 6 维特征 CSV（与顶点同序） |
| `data/mesh/feature_dictionary.json` | 特征名与几何含义 |
| `data/config/pool_config.json` | 默认配置 W=8 / S=4 / max+avg / 容差 1e-8 |
| `data/synthetic/overlap_windows.npz` + `data/config/overlap_config.json` | 人造重叠用例 N=11、W=4、S=3，含精确平局与尾块 |
| `data/malformed/` + `cases.json` | 越界面索引、特征行数/列数/维度不符四类 E_MESH 夹具与断言目录 |

6 个特征列：`curv_mean_proxy`（曲率代理）、`curv_gauss_proxy`（高斯曲率代理）、
`normal_z`（面加权法向 z）、`mean_edge_length`（平均邻边长度）、
`cusp_height_norm`（归一化牙尖高度）、`local_area`（关联面面积和），均由网格
几何确定性计算。

配置字段：`window_size`、`stride`、`pool_types`（`max`/`avg` 可多选）、
`tolerance`（守恒容差）、`feature_dim`（可选强校验）、`coordinate_mode`
（`start_grid` 默认 / `window_center`）、`clamp_edges`、
`pool_type_priority`（同起点裁决优先级，默认 `["max","avg"]`）、
`primary_pool`、`upstream_seed`、`fault_mode`（`none`/`avg_zero_pad`/
`overwrite_overlap`）、`runs_dir`。

## 需求对照

| 需求 | 实现 | 验收测试 |
| --- | --- | --- |
| 1 读取与 E_MESH 定位 | [`dentalpool/meshio.py`](dentalpool/meshio.py)（NPZ/OBJ+CSV、逐位置校验）、[`dentalpool/config.py`](dentalpool/config.py) | `tests/test_mesh_validation.py` |
| 2 最大池化+最小编号平局 | [`dentalpool/pooling.py`](dentalpool/pooling.py) `max_pool` | `tests/test_pooling_reference.py`（含合成用例硬编码响应矩阵） |
| 3 平均池化+贡献权重+尾块 | `avg_pool`，权重 `1/实际计数`，尾块标注覆盖范围 | 同上 + `test_tail_block_uses_real_count_no_zero_pad` |
| 4 重叠归属报告+差异清单 | [`dentalpool/attribution.py`](dentalpool/attribution.py) | `tests/test_attribution.py` |
| 5 双线性上采样+连续坐标+夹取 | [`dentalpool/windows.py`](dentalpool/windows.py) 权重核、[`dentalpool/upsample.py`](dentalpool/upsample.py) | `tests/test_upsample.py` |
| 6 分池型梯度分配+来源台账 | [`dentalpool/gradients.py`](dentalpool/gradients.py) | `tests/test_gradients_conservation.py` |
| 7 守恒校验+E_GRAD | [`dentalpool/conservation.py`](dentalpool/conservation.py)、[`dentalpool/errors.py`](dentalpool/errors.py) | 同上故障演练 + `tests/test_acceptance.py` |
| 8 交互入口+JSON 回看比较 | [`dentalpool/demo.py`](dentalpool/demo.py)、[`dentalpool/cli.py`](dentalpool/cli.py)、[`dentalpool/report.py`](dentalpool/report.py) | `tests/test_demo_cli.py` |
| 独立参考基准 | [`dentalpool/reference.py`](dentalpool/reference.py)（纯逐顶点循环，不调用主实现） | `dentalpool/verify.py` + 全部交叉核对 |

## 关键语义（设计师核对口径）

- **窗口与尾块**：起点 `k·stride`，覆盖 `[start, min(start+W, N))`；扫描在
  窗口触及序列末端时停止，因此至多一个尾块。尾块均值/权重按真实顶点数
  `m` 计算（权重 `1/m`，和为 1），绝不补零。默认样本 W=8/S=4/N=30 得到
  W0..W6 共 7 窗，唯一尾块 W6 覆盖 `v24..v29`（m=6，权重各 1/6）。
- **最大池化平局**：`np.argmax` 取升序索引上的首个最大值，等价于“同值取
  顶点编号最小者”；响应索引按 `(窗口, 特征列)` 记录为 `response_index[K,D]`，
  并在 `tie_columns` 中标出含平局的列，保证同配置可重复。
- **归属规则**：逐顶点列出全部覆盖窗口、覆盖计数与每个窗口的覆盖区间/响应列/
  平均权重；最终归属按 `(窗口起点升序, 池化类型优先级, 窗口编号)` 取唯一窗口
  （起点优先；同起点按 `pool_type_priority` 裁决）。默认布局下重叠顶点
  `v4..v27` 共 24 个，分别归属其最早起点窗口 W0..W5；`diff_list` 逐条给出
  max 独立响应窗与统一归属是否冲突、avg 跨窗权重。
- **归属与梯度解耦**：归属报告是特征合并/巡查的所有权簿记；梯度回传严格按
  池化数学定义，**重叠顶点对所有覆盖窗口的贡献做 scatter-add 累加**
  （例如合成用例 v9 同时收到 W2 的 1/4 与尾块 W3 的 1/2）。
- **双线性上采样**：池化值是窗口网格节点；`start_grid` 模式下顶点 `i` 的连续
  坐标为 `i/stride`、节点 `k` 位于整数 `k`（`window_center` 模式则以窗口实际
  覆盖中心为节点、顶点坐标为序号）。权重为相邻两节点的两角双线性核权重
  `w0+w1=1`，坐标越界先夹取到端节点（边界保持）。默认样本 v29 坐标 7.25
  超出节点 `0..6`，夹取到 W6，故 `U[v29]=P[W6]`；合成用例 v10 同理。
- **梯度与守恒**：给定确定性上游梯度（默认种子 20261202 的标准正态，可用
  `upstream_grad` 注入），先反向穿过上采样得到 `gP`，再按池型分配到 `gF`，
  每个窗口保留 `sources` 台账。校验分两层：上采样层 `ΣgU≈ΣgP`；池化层逐窗
  `Σ_d gP[k,d]` 对台账分配和、以及 `ΣgP≈ΣgF`，并从台账重建 scatter 与实际
  顶点梯度数组比对（抓覆盖写回）。任一残差超过 `tolerance` 即抛 `E_GRAD`，
  违规项含 `window_id`、`pool_type`、`kind`、`residual`、`tolerance`。

## 交互命令

REPL 启动即自动运行一次并保存记录，随后可用：

- `show [all|windows|pool|attribution|upsample|grad|status]` 分段查看；
- `config` 查看当前配置摘要；
- `set <键> <值>` 修改并立即重跑，例如 `set window_size 6`、`set stride 3`、
  `set pool_types avg`、`set coordinate_mode window_center`、
  `set tolerance 1e-10`、`set fault_mode avg_zero_pad`（现场看 E_GRAD）；
- `run` 重跑并保存；`save [名称]` 另存；
- `history` 列出 `runs/` 记录（参数、状态、重叠/差异计数）；
- `compare <run_id 前缀|路径> <另一个>` 对比配置差异与校验/归属结果；
- `selftest` 运行 83 项验收自检；`help` / `quit`。

每次成功运行写出 `runs/<run_id>.json`（含 `config_summary`、`windows`、
`pooling`（值/响应/权重）、`upsample`（权重计划与上采样特征）、
`attribution`（逐顶点报告 + `diff_list`）、`gradients`（逐顶点梯度+来源台账）、
`conservation`（逐窗/逐顶点校验与违规）），并原子刷新 `runs/latest.json`。
仓库内已附两份可比较示例：`runs/run_20261202_050459_974d8a.json`（W8/S4）与
`runs/run_20261202_050459_ec72a4.json`（W6/S3）；
`runs/example_E_GRAD_report.json` 是尾块零填充故障的 E_GRAD 报错样例。

## 业务码与退出码

| 码 | 含义 | CLI 退出码 |
| --- | --- | --- |
| `E_OK` | 运行与校验全部通过 | 0 |
| `E_INPUT` | 清单/数据文件缺失或无法解析 | 2 |
| `E_MESH` | 顶点数/特征维度/面索引/CSV 列一致性失败（含具体位置） | 3 |
| `E_CONFIG` | 窗口或运行配置非法 | 4 |
| `E_GRAD` | 梯度守恒残差超容差（含偏差窗口/池型/残差） | 5 |
| `E_WRITE` | JSON 记录原子写入失败 | 6 |

## 模块结构

```
dentalpool/
  errors.py        # E_xxx 业务码、WorkbenchError、E_GRAD 异常
  config.py        # 配置 dataclass、校验与覆盖
  meshio.py        # 清单/OBJ/CSV/NPZ 读取与 E_MESH 定位校验
  windows.py       # 分块构造、窗口网格连续坐标、双线性权重核与夹取
  pooling.py       # max（响应+平局）/ avg（均值+权重+尾块）
  attribution.py   # 覆盖图、起点优先+同起点池型裁决、归属报告与差异清单
  upsample.py      # 双线性上采样前向与反向
  gradients.py      # 分池型梯度 scatter 分配与逐窗来源台账、故障注入
  conservation.py  # 两层守恒校验、逐顶点结果、E_GRAD 报告
  reference.py     # 独立逐顶点参考实现（验收基准）
  engine.py        # 端到端编排与 JSON 记录组装
  report.py        # 原子 JSON 保存、history、compare、记录引用解析
  render.py        # 终端文本报告
  demo.py          # 交互式 REPL（DemoSession）
  cli.py           # run / verify / demo 命令与退出码映射
  verify.py        # 83 项验收自检（参考交叉核对+故障+夹取+E_MESH 目录）
tests/
  make_samples.py  # 确定性造数（牙模/合成重叠/E_MESH 夹具）
  test_*.py        # 50 个 unittest 用例
data/              # 全部本地输入（清单、网格、配置、合成用例、畸形夹具）
runs/              # 示例运行记录与 E_GRAD 样例
scripts/check.sh   # 一键验收
```

## 验收结果（本机实测）

- `python -m dentalpool.cli verify`：**83/83 PASS**。主样本默认配置及 6 组
  参数组合（含 `W>S` 重叠、`W<S` 空隙、`W=1`、单窗口 `W=N`、单池型）下，
  max/avg 池化值、响应索引、权重、归属窗口、上采样特征、梯度分配均与独立
  参考一致（数值差 ≤ 1e-10，多数为 0 或 1e-16 量级）；正确运行守恒总残差
  ≤ 2.7e-15。
- 人造重叠用例：响应矩阵硬核对为
  `[[2,3],[5,3],[7,9],[10,9]]`（含 W1 列1 `v3/v4` 与尾块 W3 列1 `v9/v10`
  两处“同值取最小编号”）；v10 越界夹取且 `U[v10]=P[W3]=[5,4]`。
- 守恒报错：`avg_zero_pad` 故障在合成用例上精确定位 `W3/avg`，实测残差
  `-2.806416e-01`（= 0.5·gP[W3]，尾块 m=2 被错按 W=4 归一）；在主样本默认
  配置上定位尾块 `W6/avg`，残差 `-1.110987e+00`；`overwrite_overlap` 故障
  定位重叠顶点 `v3/v6/v9` 的累加丢失；CLI 对应退出码 5。
- E_MESH 四类夹具全部返回 `E_MESH`，信息含面号/槽位/越界索引（如
  “面 #1，第 3 个顶点槽位的索引 100 越界；顶点数 N=30”）、特征行列位置
  （如“第 7 行（对应顶点 v5）有 7 个特征列”）与维度不符列号。
- `python -m unittest discover -s tests` 与 `python -m pytest -q` 均为
  **50 passed**。
