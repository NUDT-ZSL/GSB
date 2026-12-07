# 浮标多传感器滑动窗口分块相关分析算子（buoy_corr）

面向海洋观测数据分析员的本机离线批量算子：对同一浮标多路传感器的逐分钟读数，按滑动窗口切出小方阵，依次完成**窗口装载与校验 → 样本轴分块归约协方差 → 传感器方阵分块 Cholesky → 对称分块求逆与残差验证 → 对角缩放相关系数 → 对角块条件数病态标记与正则化降级 → 独立串行参考逐元素核对 → 全量账目持久化**。窗口之间相互隔离，近奇异窗口不会污染同批其他窗口；每个结论都能追溯到具体浮标、时间窗与块账目。原始任务书见 [`docs/task_spec.md`](docs/task_spec.md)。

## 快速开始（WSL Ubuntu Linux）

```bash
bash scripts/setup_env.sh        # 已有 NumPy 则复用；否则建 .venv 并安装 requirements
python3 -m buoy_corr generate-data --config configs/buoy_config.json
python3 -m buoy_corr run --config configs/buoy_config.json
python3 -m buoy_corr sensitivity --config configs/buoy_config.json
python3 tests/acceptance.py      # 40 项端到端验收，退出码 0 即全部通过
python3 -m pytest tests/test_core.py   # 18 项单元测试
bash scripts/run_all.sh          # 一键顺序执行以上全部步骤
```

直接 `python3 -m buoy_corr` 默认执行 `run`；`python3 -m buoy_corr acceptance` 等价于运行验收脚本。核心链路唯一第三方依赖是 `numpy>=1.24`（验收环境：WSL Ubuntu 26.04 + Python 3.14.4 + NumPy 2.5.5）。

## 数据与样本来源

- 数据是**仓库内置的本地固定种子合成样本**（种子 `20261208`），由 `buoy_corr/data_generator.py` 生成，离线可复现；`data/dataset_manifest.json` 记录 schema、传感器目录、种子与情景真值。验收会重新生成并与随附 `data/buoy_readings.csv` 逐字节比对。
- 信号模拟锚系浮标传感器：水温 `TEMP`、电导率主通道 `COND`、冗余备通道 `COND_DUP`、盐度 `SAL`、压力 `PRES`、叶绿素 `CHLA`；时间戳为 Asia/Shanghai 标签，`minute_index` 逐分钟递增。CSV 共 2500 行：`B01` 180 分钟×6 传感器、`B02` 180×4、`B03` 175×4。
- 内置情景（详见 manifest `scenarios`）：
  - `B01-W006`（分钟 60–90，01:00–01:30）：`COND_DUP = 1.05*COND + 0.40` 完全线性无噪声 → 协方差秩亏，Cholesky 在近零主元失败 → 病态标记 → 正则化降级；现场应复检 `COND`/`COND_DUP` 标定、接线与冗余切换。
  - `B02-W003`：`SAL` 分钟 40–47 缺失 8 格（比例 6.67% > 5%）→ `MISSING_EXCEEDED_REJECT`；`B01-W009`、`B02-W012` 等个别缺失 → 窗口均值插补并标记。
  - 截断尾部：`B01-W016/W017`、`B02-W016/W017`、`B03-W015..W017` 分别产生 20/10、20/10、25/15/5 样本尾部；≥`min_window_samples=12` 的保留入算，更短的登记拒绝。
  - 弱相关结构：`B02` 的 `TEMP–CHLA` 弱耦合；验收另构造目标 ρ≈0.20 单窗（实测 0.198），条件数小、不触发标记。`B03` 为干净对照。
- 默认窗口长 30 分钟、步长 10 分钟（重叠），共切 **54 窗**：48 入算、6 登记拒绝（3 尾部过短 + 3 缺失超限；重叠使连续缺失落入相邻窗口，均显式登记而非丢弃）。

## 配置样例（`configs/buoy_config.json`）

| 字段 | 默认 | 说明 |
|---|---|---|
| `seed` | `20261208` | 数据固定种子 |
| `window_minutes` / `step_minutes` | `30` / `10` | 窗口长度与步长（分钟） |
| `min_window_samples` | `12` | 尾部窗口入算最小样本数 |
| `max_missing_ratio` | `0.05` | 缺失单元格比例上限 |
| `symmetry_tol` | `1e-10` | 协方差对称性偏差容差 |
| `sample_reduce_block_rows` | `10` | 协方差分块归约的样本块行宽 |
| `block_size` | `2` | 传感器方阵分块宽（可配 1..S） |
| `chol_pivot_abs_floor` / `chol_pivot_rel_tol` | `1e-10` / `1e-12` | 非正/过小主元阈值 |
| `inv_residual_tol` | `1e-8` | `A·A⁻¹−I` 单位阵偏差容差 |
| `corr_element_tol` | `1e-10` | 相关系数逐元素超差阈值 |
| `ill_condition_log10_threshold` | `8.0` | 病态门限 `log10 κ ≥ 8`（κ≥1e8） |
| `regularization_relative_strength` | `1e-6` | 降级正则化相对强度，绝对 λ = 该值 × `trace(C)/S` |
| `batch_size` / `parallel_workers` | `12` / `1` | 批量批次宽与线程数（默认 1 保证逐次序确定） |
| `sensitivity_grid` | `[0,1e-9,…,1e-2]` | 敏感性扫描网格 |

## 链路与算法

1. **装载切窗校验**（`io_data.py`、`windows.py`）：CSV 长表 → 每浮标分钟网格（缺失 NaN）；每个候选窗返回 `WindowSpec` 与处置标记（`FULL`/`MISSING_IMPUTED`/`TAIL_TRUNCATED_KEEP`/`TAIL_TOO_SHORT_REJECT`/`MISSING_EXCEEDED_REJECT`）及整数码；限内缺失按窗口均值插补计数。
2. **分块归约协方差**（`accumulate.py`）：样本行分块，第一遍块列和求均值，第二遍逐块累加中心化外积 `G_b = Σ(x_r−μ)(x_r−μ)ᵀ`，`C = ΣG_b/(n−1)`；相关系数 `R_ij = C_ij/√(C_ii C_jj)`。账目记录每窗块编号、输入行范围、块内累加矩阵 `G_b`、块范数/迹、均值、`1/(n−1)` 与对角缩放因子。
3. **分块 Cholesky**（`block_cholesky.py`）：方阵按 `block_size` 分块做 right-looking 分解 `A=LLᵀ`，逐块记录对角块开方主元 `diag(L_kk)`、更新前后对角与 Schur 更新量；主元非正/过小或块分解失败时抛 `CholeskyFailure`（带块号、局部主元、值、已完成块日志），窗口级捕获并登记 `E_CHOLESKY_*`/`E_DECOMPOSITION_FAILED`，异常不扩散。
4. **对称分块求逆**（`block_inverse.py`）：对 `L` 按块列块前向回代求 `L⁻¹`，恢复 `A⁻¹=L⁻ᵀL⁻¹` 并对称化；逐窗输出 `max|A·A⁻¹−I|`（含反向乘法）残差。
5. **病态评估与路径选择**（`diagnostics.py`、`pipeline.py`）：`illness_score = log10 max(各对角块特征值条件数, Cholesky 主元比², SVD 条件数)`；分数越限、Cholesky 失败或残差超限即标记 `E_ILL_CONDITIONED(5001)`，对 `C+λI` 重走同一分块内核进入 `E_PATH_DEGRADED_REGULARIZED(5002)` 并记录 λ；否则 `E_PATH_NORMAL(5000)`。
6. **独立串行参考核对**（`reference.py`）：不依赖分块与批量调度，逐窗直接 `np.cov/np.corrcoef` 与整阵串行 Cholesky+`solve`（`np.linalg.inv` 作第二 oracle）；对相关矩阵逐元素比对，输出最大绝对误差、超差元素的窗口/浮标/时间/`(i,j)` 位置清单，并按误差降序排名。
7. **敏感性分析**（`sensitivity.py`）：对 `B01-W006` 与构造弱相关窗扫描 λ，输出相关偏移表与 `output/sensitivity_report.md` 现场结论。
8. **持久化与复现**：产物 JSON 固定键序、无时间戳、确定性序列化，`artifact_hashes.json` 记录 SHA-256；验收用两次独立重跑比对核心 JSON 字节与 NPZ 数组。

## 输出与业务码契约

`output/` 主要产物：`window_registry.csv`（54 窗处置/路径/码/残差/误差台账）、`window_results.json`（每窗全部矩阵与诊断）、`reduction_ledger.json`（归约账目）、`block_decomposition_ledger.json`（分块分解/求逆账目，含失败部分日志）、`reference_comparison.json`（比对与超差清单/排名）、`ill_conditioning.json`、`inverse_residuals.csv`、`matrices/matrices_<buoy>.npz`（堆叠矩阵）、`batch_schedule.json`、`run_config.json`、`events.jsonl`、`run_status.json`、`status_codes.json`、`business_codes.tsv`、`sensitivity.json`、`sensitivity_report.md`、`artifact_hashes.json`、`timing.json`。

业务码在 `buoy_corr/codes.py` 的 `Code(IntEnum)` 单一定义，每个事件同时写整数与 `E_` 符号到 stderr（形如 `E_ILL_CONDITIONED(5001)`）、`events.jsonl`、`run_status.json` 与台账列。关键码：`E_OK=0`、`E_WINDOW_TAIL_TRUNCATED=2002`、`E_WINDOW_TAIL_TOO_SHORT=2003`、`E_WINDOW_MISSING_IMPUTED=2004`、`E_WINDOW_MISSING_EXCEEDED=2005`、`E_CHOLESKY_NONPOSITIVE_PIVOT=3001`、`E_CHOLESKY_NEGATIVE_RESIDUAL=3002`、`E_DECOMPOSITION_FAILED=3003`、`E_INVERSE_RESIDUAL_EXCEEDED=4002`、`E_PATH_NORMAL=5000`、`E_ILL_CONDITIONED=5001`、`E_PATH_DEGRADED_REGULARIZED=5002`、`E_REFERENCE_ELEMENT_EXCEEDED=6002`、`E_REPRODUCIBILITY_MISMATCH=7001`、`E_RUN_COMPLETE=9000`、`E_RUN_FAILED=9001`；完整 36 项见 `output/business_codes.tsv`。进程正常结束退出码为 0，致命错误返回 2 并向 stderr 写 `E_RUN_FAILED(9001)`。

## 验收结果（固定配置/种子）

- `tests/acceptance.py`：**40/40 通过**；`tests/test_core.py`：**18/18 通过**（分块内核与 LAPACK 一致到约 1e-13）。
- 主数据集相关系数对独立串行参考的**全局最大绝对误差 4.44e-16**（容差 1e-10，零超差）；分块逆对串行参考逆全局最大误差 3.73e-9（病态窗 κ≈2.3e6，仍在 1e-8 内）。
- 病态标记**仅 `B01-W006`**：`illness_score_log10=11.37`、SVD κ≈2.35e11、常规 Cholesky 在块 1 遇 `-3.5e-18` 负残留（码 3002），实际降级，λ≈4.13e-8，正则化求逆残差 1.66e-10。
- 情景核对：纯线性情景仅中间窗 `SCEN-LIN-W001` 标记降级、邻窗常规；弱相关情景（ρ 实测 0.198）全部常规；阈值边界 κ=1e6 不标记、κ=1e9 标记。
- 敏感性：默认 `1e-6` 强度下线性窗最大非对角相关偏移 `1.56e-5`、成对偏移 `6.2e-6`；`1e-2` 时成对相关 1.000→0.941；弱窗默认偏移仅 `2.5e-7`，偏移随 λ 单调向 0 收缩。
- 可复现：两次同配置重跑的 7 个核心 JSON/CSV 字节一致、3 个 NPZ 数组逐元素一致。

## 目录结构

```text
buoy_corr/        # 算子包：codes/config/data_generator/io_data/windows/accumulate/
                  # block_cholesky/block_inverse/diagnostics/reference/sensitivity/pipeline/cli
configs/          # 配置样例 buoy_config.json
data/             # 固定种子 buoy_readings.csv + dataset_manifest.json（随仓库）
tests/            # acceptance.py（端到端验收）+ test_core.py（pytest 单元测试）
scripts/          # setup_env.sh（环境/NumPy）、run_all.sh（一键链路）
docs/task_spec.md # 原始任务书
output/           # 本次持久化产物（可由命令重建）
acceptance_out/   # 验收临时产物（gitignore）
```
