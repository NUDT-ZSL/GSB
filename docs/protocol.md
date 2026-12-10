# 台账协议 `phyto-ledger-v1`

## 1. 传输形式

台账为 UTF-8 文本，一行一条聚合计数记录。分隔符可为逗号、制表符、分号、竖线或
连续空白。首行允许表头；带引号字段遵循双引号转义规则。

以下行被忽略：

- 空行；
- 以 `#` 开头的整行注释；
- `# key=value`、`@key value` 形式的元数据。

带表头时列顺序任意；无表头时使用固定八列顺序：

```text
station voyage category length_bin effective_length count duplicate missing
```

可选的第九列 `length_version` 可用于逐行声明有效长度口径。

## 2. 字段

### `station`

站编号。非空字符串；输出按自然字符串序（数字段按数值）排序。

### `voyage`

航次序号。非空字符串；同一站在不同航次下的贡献先独立聚合，再合并为该站结果。

### `category`

类别标签。非空字符串；类别体系文件可补充版本与完整标签集。

### `length_bin`

序列长度分箱标签。分箱标签只用于边界识别和审计，不作为独立内存中间量保留。

### `effective_length`

非负十进制有效序列长度。支持小数和科学计数法。内部转换为 `10^-9` 固定点：

```text
L_i = round(effective_length_i × 10^9)
```

缺失或非法值使用长度口径文件中的 `missing_length`，并记入 `records_imputed`。

### `count`

非负整数观测计数。空值或非法值按零保留并记入 `records_imputed`；整条记录不会因
缺测标记被静默跳过。

### `duplicate`

重复回传标识。`1/true/yes/是` 表示已由其他回传覆盖。该记录不进入主分子、主分母
或参与集合摘要，但保留在重复记录摘要、站级审计和漂移归因中。

### `missing`

缺测标记。`1/true/yes/是` 表示该条有缺测风险。若计数与有效长度仍可用，记录继续
进入主汇总并标记 `missing_observation`；仅缺失数值字段才按口径文件显式插补。

## 3. 主统计量

固定点整数记为 `L_i`，计数为 `C_i`。对站 `s`：

```text
N_sc = Σ_i C_i L_i                       （类别 c）
D_s  = Σ_c N_sc                          （站分母）
p_sc = N_sc / D_s
```

合并总体：

```text
p_c = Σ_s N_sc / Σ_s D_s
```

该定义直接对应逐条原始记录独立汇总，不依赖分箱汇总后再加权。

## 4. 区间

对每个站-类别计算：

```text
deff_w = C_s × Σ_i C_i L_i^2 / (Σ_i C_i L_i)^2
deff   = min(2.20, max(1, deff_w × cluster_factor))
n_eff  = max(1, C_s / deff)
```

随后使用保守方差底线的 Wilson 端点：

```text
den    = 1 + z^2 / n_eff
center = (p + z^2 / (2 n_eff)) / den
var    = 0.25 / n_eff + z^2 / (4 n_eff^2)
half   = z × sqrt(var) / den
```

其中 `z = 2.20`。设计效应封顶保证加入一个极端长度航次后，区间宽度增长受到
受控常数限制；实际覆盖率通过生成数据和独立参考验收。

## 5. 裁定

- `accepted`：至少有一条可用有效记录，分母大于零，且不存在混用口径；
- `pending_recheck`：没有有效长度证据，或同批记录混用多个有效长度口径；
- `review_required`：独立于采信裁定的审计标记。边界或极端长度记录会置为
  `pending_boundary_review`，但仍保留在汇总中，不整体剔除航次。

完整计数与有效长度记录不会仅因单条序列、零计数、站内等长或重复回传进入
`pending_recheck`。

## 6. 漂移归因

站-类别级 `drift_causes` 使用固定枚举：

- `duplicate_return_merged`：重复回传被隔离；
- `missing_observation`：缺测记录被保留或显式插补；
- `length_bin_shift`：边界/极端长度或航次均值偏离站-类别均值；
- `effective_length_methodology`：旧口径不一致或台账内混用口径版本。

重采清单只列出能定位到站与航次的原因。边界复核清单同时给出站、类别和航次位置，
并声明该航次仍参与汇总。

## 7. 口径版本

`methodology.record_set` 给出：

- 实际参与记录数；
- 重复抑制数、缺测标记数、插补数、非法字段数；
- 参与集合的次序无关 `sum/xor` 摘要；
- 重复记录集合摘要；
- 实际出现的有效长度口径版本。

传入 `--previous-report` 且版本不同时：

- 当前结果继续使用新口径；
- `methodology.prior.status` 为 `pending_recheck_superseded`；
- `superseded_previous_intervals` 列出所有旧区间范围并标记 `pending_recheck`；
- 不返回旧口径占比作为当前结论。

## 8. 顺序确定性

以下次序不改变任何核心字段：

- 台账行次序；
- 航次次序；
- 站次序；
- 类别在输入中的首次出现次序。

输出按站、类别、航次的规范自然字符串序排列。`result_digest` 由规范结果计算，
不包含耗时字段；`participating_digest` 是参与记录哈希的可交换和/异或组合。
