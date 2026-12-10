# PAK1 授粉昆虫台账与汇总协议

工作区初始只有题面，没有现成数据格式。本工程定义自包含协议
`pollinator-ledger-v1`；C++ 生成器、C++ 解析器和 Python 参考实现都按同一协议
独立实现。

## 1. 台账文本

UTF-8 文本。空行与 `#` 开头的行为注释。`@meta` 行给出批次元数据：

```text
@meta schema=pollinator-ledger-v1 seed=20261211 periods=360 plots=6 groups=16
```

其后每行是一条定长整数记录，字段之间用空白分隔：

```text
# period plot group duration_sec visit_count interrupted
0012 01 012 00001000 0000000004 0
0012 02 012 00001000 0000000003 0
0012 01 041 00001000 0000000000 1
```

字段含义：

| 字段 | 含义 | 约束 |
|---|---|---|
| `period` | 观察时段编号 | 正整数 |
| `plot` | 地块编号 | 正整数 |
| `group` | 访问者分组标识 | 正整数 |
| `duration_sec` | 该分组在该时段/地块的有效观测秒数 | 正整数 |
| `visit_count` | 该分组在该单元格的访问计数 | 非负整数 |
| `interrupted` | 现场中断标记 | 0 或 1 |

同一 `(period, plot, group)` 可以出现多条记录，解析后合并；标准语料每个单元格最多一条。
分组标识不会在汇总过程中被重编码或并入相邻分组。

## 2. 主估计器

设窗口集合为 `W`。窗口内的有效观测总时长为：

```text
E_w = Σ_{有效记录 r∈w} duration_sec(r)
```

对分组 `g` 分别累计归一化计数与归一化时长：

```text
A_g = Σ_{w∈W} (Σ_{r∈w, group=g} visit_count(r) / E_w)
B_g = Σ_{w∈W} (Σ_{r∈w, group=g} duration_sec(r) / E_w)
R_g = 1000 × A_g / B_g                  (B_g > 0)
R_g = 0                                  (B_g = 0)
```

`R_g` 为每 1000 秒有效观测的访问率，即本工程的**分组丰富度指数**。全组均值为
`mean_R = (1/G) Σ_g R_g`，**均匀度指数**为：

```text
E_g = R_g / mean_R                       (mean_R > 0)
E_g = 0                                  (mean_R = 0)
```

该口径的关键性质：

- 同一时段内时长和计数等比例放大或压缩时，`E_w` 与分子分母同比缩放，`R_g` 不变；
- 因此验收中的 `scale_half`、`scale_double` 不改变点估计；
- 观测时段边界改变时，窗口 `E_w` 随之改变，报告会并列各口径的估计与排序，而不是假设
  排序自动稳定。

## 3. 区间

对窗口级影响函数：

```text
i_w = 1000 × (a_w × B_g - A_g × b_w) / B_g²
a_w = Σ_{group=g, r∈w} count(r) / E_w
b_w = Σ_{group=g, r∈w} duration(r) / E_w
```

使用 cluster delta 方差：

```text
var_cluster = n/(n-1) × Σ_w (i_w - mean(i))²
var_poisson = 1000² × C_g / D_g²
var_g       = max(var_cluster, var_poisson)
```

其中 `C_g`、`D_g` 为参与估计的原始总计数与总时长。对 `C_g ≥ 2` 且 `R_g > 0`：

```text
se_log = sqrt(var_g) / R_g
CI = [R_g exp(-1.959963984540054 × se_log),
      R_g exp(+1.959963984540054 × se_log)]
```

指数项被限制在 `exp(50)` 以内，保证端点有限。边界类别采用精确 Poisson 界：

```text
C_g = 0: CI = [0, 3.0 × 1000 / D_g]
C_g = 1: CI = [0.0253473186774682 × 1000 / D_g,
               5.571643390938891 × 1000 / D_g]
```

均匀度区间由同一端点和 `mean_R` 同比缩放得到。参考宽度由 Python oracle 用同一协议
独立重算。

## 4. 中断单元

主估计剔除 `interrupted = 1` 的单元格，但不剔除同段的其他完整单元格。剔除集合完全可追溯：

```text
(period, plot, group, duration_sec, visit_count)
```

同一个时段只要出现剔除单元，就进入 `incomparable_periods`；条目给出：

- 主导分组 `dominant_group`；
- 主导分组在该时段的时长和计数；
- 受影响分组与全部单元；
- 主导分组在六个划分口径下的排序位置与摆动幅度。

清单外的时段不会被标记为不可合并。报告还计算包含中断单元的 `with_interrupted` 对照估计，
用于验证剔除前后偏差不超过参考值的 20%。

## 5. 划分口径

| 名称 | 窗口定义 | 用途 |
|---|---|---|
| `native` | 每个原始时段一窗 | 主估计与整批参考 |
| `cohort2` | 相邻两个时段合并 | 时段划分粗化 |
| `cohort3` | 相邻三个时段合并 | 时段划分粗化 |
| `mixed` | 长度按 `1,2,3,2` 循环 | 不规则划分边界 |
| `scale_half` | 偶数时段时长、计数同时乘 0.5 | 观测规模压缩 |
| `scale_double` | 奇数时段时长、计数同时乘 2 | 观测规模放大 |

每个口径输出完整排序、一致前缀长度和次序互换分组对。排序按 `R_g` 降序，同值时按
分组标识升序。交换对清单由实际排序重新计算，并与一致前缀交叉核对。

## 6. 报告 JSON

C++ 报告 `pollinator-report-v1` 的主要键：

```text
schema, ledger_path, seed, periods, plots, groups, records, interrupted_records
reference                      整批参考聚合
primary                        主口径完整分组估计
tiers[]                        六个划分/规模口径
swap_pairs[]                   各口径次序互换对
incomparable_periods[]         不可合并时段及具体主导分组
removed_interrupted_cells[]    可追溯剔除单元
classes[]                      zero_count / singleton_count / single_plot /
                               interrupted_cells 显式结论
summary{}                      偏差、覆盖、宽度、前缀、交换与边界汇总
```

Python 参考文件 `pollinator-reference-v1` 包含同一协议下的参考点估计、参考区间、类别汇总、
排序和中断时段列表。验收器不读取 C++ 的中间结果来构造参考，而是直接重新解析原始台账。

## 7. 资源与生成

生成器使用固定种子 `std::mt19937_64`，按分组档案生成观测时长与 Poisson 计数；
基准档与三倍档使用不同档案规模。`bench` 命令在每次重复中重新读入台账并执行完整汇总，
记录单轮耗时和 `/proc/self/status:VmHWM`；独立验收器另起进程用 `/usr/bin/time` 复核峰值
常驻内存。
