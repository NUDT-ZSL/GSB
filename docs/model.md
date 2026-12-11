# 稀疏关系与法方程口径

## 1. 输入规范化

- 点按 `(点号, 近似坐标, 点类型, 有效标志)` 的字典序重排；同一点号重复时保留该序下
  的第一条。因此批次切分、文件内次序和提交先后不影响行号。
- 连边端点按点行号规范为无向 `(lo, hi)`。若输入方向相反，观测值同时取负。
- 去重键为 `(波段, lo, hi)`。同一键内先考虑未作废、端点有效、边权为正的候选，再按
  `(观测值, 边权)` 的字典序选定唯一计入项。其余非作废记录记为重复；观测值或边权不同的
  重复组额外记为冲突重复。
- 作废记录不进入数值关系；自环记录不进入法方程，也不会把点并入邻居；未知端点、无效端点
  与非正边权同样不进入数值关系，但均保留复测原因。
- 波段名按 UTF-8 字典序重排，每个点行的非零项按 `(波段, 列号)` 排列。

## 2. 法方程

对每条计入的连边 `e=(u,v)`，波段为 `b`，观测值为 `d_e`，边权为 `p_e`：

```text
N_uu[b] += p_e
N_vv[b] += p_e
N_uv[b] -= p_e
N_vu[b] -= p_e
rhs_u[b] -= p_e * d_e
rhs_v[b] += p_e * d_e
```

点近似坐标为 `x_i`。逐点一次 Jacobi 改正为：

```text
numerator_i[b] = rhs_i[b] - (N[b] x)_i
correction_i[b] = numerator_i[b] / N_ii[b]     (N_ii > 0)
correction_i[b] = 0                            (N_ii = 0)
correction_total_i = sum_b correction_i[b]
```

其中 `(N[b] x)_i` 就是 CSR 逐行稀疏乘，必须覆盖全部非零元。所有数值以 `double`
保存，输入整数不做降精度转换；大图热路径按行独立并行，各行的累加顺序固定。

## 3. 点处置

每个控制点必须且只能落入以下一种结论：

| `reason` | 结论 |
| --- | --- |
| `accepted` | 有计入连边，且各波段最大绝对改正量未越界 |
| `invalid_flag` | 控制点有效标志为假 |
| `isolated` | 输入中没有任何连边 |
| `self_loop_only` | 仅含自环记录，改正量保留为零，不可采信 |
| `all_edges_void` | 所有相关连边均作废，改正量保留为零，不可采信 |
| `correction_out_of_range` | 改正量超过 `--correction-limit`，数值保留但剔除 |
| `no_accepted_edge` | 有记录但没有可计入的普通连边 |

`accepted_points.tsv` 与 `rejected_points.tsv` 合起来逐点覆盖
`point_verdicts.tsv`。特殊点不会被静默删除，也不会借用相邻点的改正量。

## 4. 连边复测原因

- `duplicate`：同一 `(波段, 端点对)` 出现多次；只计入一条，重复组进入复测清单。
- `voided`：记录带作废标记；完全不计入数值关系。
- `self_loop`：起终点相同；不进入法方程。
- `long_chain_end`：长度至少为 `--long-chain-threshold` 的纯路径分量两端的第一条边。
- `unknown_endpoint`、`invalid_endpoint`、`invalid_weight`：无法组成有效关系。
- `conflicting_duplicate`：重复组内观测值或边权不一致，需人工确认。

长链只标末端，不截断链路；基准语料的长链全部边仍参与法方程。

## 5. 行账目

- `row_offsets.tsv`：按规范点号顺序给出每行在全局 CSR 中的 `[row_start,row_end)`、
  总非零数及逐波段非零数。
- `row_nonzero_intervals.tsv`：每行每波段一个区间 `[band_start,band_end)`，并重复给出
  所属行段与 `contained` 标志。构建器保证：

```text
row_start <= band_start <= band_end <= row_end
row_offsets[i].row_end == row_offsets[i+1].row_start
```

- `normal_entries.tsv`：逐项法方程系数，区分 `diagonal` 与 `offdiagonal`。
- `csr_entries.tsv`：与法方程项等价的 CSR 物理顺序账目，带全局 `entry_index`。

偏大改正量可同时对照该点的逐波段非零数、行段偏移、法方程项和复测原因，判断是连边密度
异常还是行段归属错配。

## 6. 独立参照

`tools/reference_oracle.py` 不调用 C++ 内核。它先以字典分组原始记录，再提取规范连边，
使用 `math.fsum` 计算法方程与改正量。`tools/compare_outputs.py` 按
`|actual-expected| / max(1,|expected|)` 流式比较：

- 逐点改正量越界点上限：有效点数的 `0.01%`；
- 法方程对角、右端项和每个非零项：相对偏差不超过 `1e-9`。

实测三档语料均为零越界点、零法方程项偏差。
