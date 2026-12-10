# 电梯遥测窗口续接对齐审计

本地可重复运行的对齐审计能力，回答一个问题：分析员看到的缓慢上升趋势，
是电梯真实劣化，还是遥测按窗口分批推演时隐藏状态续接错位造成的台阶。

## 运行方式

```bash
# 完整审计：参考生成 + 输出/梯度矩阵 + 隔离/快照 + 内存/吞吐基准 + 报告
python -m elevator_audit.cli

# 跳过较慢的子进程资源基准
python -m elevator_audit.cli --skip-benchmark

# 测试套件
python -m pytest -q
```

产物：
- `artifacts/reference/`：独立全序列参考（输入、全序列输出、全序列梯度、覆盖元数据），
  与窗口化审计代码路径分离，可离线复核；
- `artifacts/audit/audit_report.md`：分析员可读结论；
- `artifacts/audit/audit_result.json`：机器可读的逐序列、逐边界偏差清单；
- `artifacts/audit/snapshot_cut64.pt`：可作为后续批次推演起点的隐藏状态凭据。

## 模块划分

| 模块 | 职责 |
| --- | --- |
| `data.py` | 三类遥测样例（空/一步/数十至数百步、高缺测）、NaN 预处理与观测指示位 |
| `model.py` | 双层 GRU + 线性输出头，确定性权重与 SHA-256 指纹 |
| `runners.py` | 全序列参考、任意切点窗口推演、保留计算图的分段训练（梯度）、快照恢复 |
| `metrics.py` | r1 绝对偏差、r2 相对偏差、边界台阶误差、逐序列违规清单 |
| `snapshot.py` | 快照指纹、逐元素稳定性、落盘/重载凭据 |
| `reference.py` | 独立参考产物生成、覆盖范围（序列集合/长度形态/输入范围）元数据 |
| `benchmark.py` | 子进程隔离测峰值常驻 RSS 与有效步数吞吐，含 3 倍规模复核 |
| `audit.py` | 批大小×微批次×窗口矩阵、次序不变性、相邻序列隔离、故障注入反向验证 |
| `reporting.py` | Markdown / JSON 报告 |

## 关键设计

- **续接不变量**：窗口分段只把时间维拆开，上一段末尾 carry 原样作为下一段初始状态；
  无效位置用有效位掩码在 carry 上做混合（GRU 零输入仍会被偏置门更新，不能靠零输入冻结），
  使空序列/已结束序列的 carry 不污染相邻序列。
- **梯度等价**：训练默认跨窗口保留 autograd 图，微批次损失按有效步数占比缩放后累积，
  与全序列一次反向的梯度数学等价；`detach_carry=True` 可演示截断 BPTT 的偏差。
- **故障可证伪**：`corrupt_carry` 在边界注入零状态，审计必须在偏差清单中逐序列、
  逐边界捕获输出维度的台阶违规，证明审计本身有效。
- **资源口径**：吞吐只统计有效遥测步数（缺测/填充不计），内存取子进程
  `ru_maxrss`，规模复核为序列条数与长度同步 ×3，r1/r2 界限不放宽。

## 界限与需求追溯

| 业务要求 | 落地位置 |
| --- | --- |
| 1 任意窗口输出等价、无边界台阶 | `test_window_alignment.py`（含全部切点枚举）、报告第 2 节 |
| 2 多批/微批梯度 r2、次序不变 | `run_gradient_matrix`、`check_order_invariance`、报告第 3/4 节 |
| 3 空/一步/高缺测、无效位置不比对、相邻隔离 | `data.py`、`check_neighbor_isolation`、报告第 1/4 节 |
| 4 RSS ≤ 768 MiB、吞吐 ≥ 2000 步/秒 | `benchmark.py`、报告第 8 节 |
| 5 ×3 规模内存增幅 ≤1.5×、吞吐降幅 ≤30%、界限不放宽 | `benchmark_matrix`、报告第 7/8 节 |
| 6 快照稳定、恢复续推 ≤1e-4、可续批 | `snapshot.py`、`check_snapshots`、报告第 5 节 |
| 7 逐序列/边界/维度偏差清单 | `metrics.SeqVerdict/Violation`、报告第 9 节 |
| 8 参考覆盖范围可追溯 | `reference.coverage_metadata`、报告第 1 节 |

超出参考覆盖范围（更长保养周期、不同工况输入分布）的批次，应先扩充参考集
再引用对齐结论，报告末尾亦有同样的外推说明。
