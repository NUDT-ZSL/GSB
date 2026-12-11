# 术语批处理内核契约

## 1. 匹配器语义

固定权重匹配器由 `score_table[V,L]`、`label_bias[L]`、`temperature` 与
`normalization` 组成。对一条请求的有效片段序列 `f_0 ... f_{n-1}`：

```text
logit_l = bias_l + (1/n) * sum_i weight_i * score_table[f_i, l]
prob_l  = softmax(logit / temperature)_l
```

`normalization=mean` 时按有效片段数 `n` 归一；`sum`/`none` 时不归一。
`position_weights` 可选，缺省全为 1。尾部补齐位置从不进入 `n`，因此对
logit 与概率的贡献严格为 0。

逐片段贡献定义为：

```text
contribution(i,l) = weight_i * score_table[f_i,l] / n
sum_i contribution(i,l) = logit_l - bias_l
```

参照器 `termbatch/reference.py` 走逐请求、单条、无补齐、无重排路径；
批处理内核走固定宽度补齐的微批次路径。两条路径共享同一份权重表，但
求和与调度代码独立。

## 2. 请求批次

### 2.1 规范 TSV

UTF-8、制表分隔、首行表头：

```text
arrival_seq  request_seq  request_id  fragments  valid_len  pad_len  mask
0            37           TQ-00037    12 9 4 51 2           3          11100
```

- `arrival_seq`：文件到达顺序，仅用于审计，不参与提交位置排序。
- `request_seq`：译者提交页上的原始位置，批次内必须唯一；输出按它升序回写。
- `request_id`：请求标识，允许重复；重复标识各自独立成条。
- `fragments`：变长片段串，空格/逗号/竖线分隔的整数 id；空串表示空术语。
- `valid_len`：有效片段数。
- `pad_len`：尾部补齐片段数，`valid_len + pad_len == len(fragments)`。
- `mask`：`0/1` 位串或逗号分隔布尔值，必须满足
  `mask[:valid_len]` 全 1、`mask[valid_len:]` 全 0。

### 2.2 JSON / JSONL / NPZ

JSON 接受请求对象列表，或 `{"requests": [...]}` / `{"records": [...]}`。
JSONL 每行一个对象。字段别名覆盖：

- 请求序号：`request_seq`、`seq`、`sequence`、`request_index`、`请求序号`
- 请求标识：`request_id`、`id`、`query_id`、`term_id`、`请求标识`
- 术语串：`fragments`、`tokens`、`term`、`term_string`、`术语串`
- 有效长度：`valid_len`、`effective_len`、`有效片段长度`
- 补齐长度：`pad_len`、`tail_padding`、`尾部补齐长度`
- 掩码：`mask`、`valid_mask`、`片段级有效掩码`
- 到达序号：`arrival_seq`、`arrival`、`到达序号`

NPZ 请求文件接受 `request_seq`/`seq`、`request_id`、`fragments`、
`valid_len`、`pad_len`、`mask`、`arrival_seq` 数组。`fragments` 可以是
长度不一的 object 数组，也可以是二维补齐数组配 `mask`。

### 2.3 结构错误

以下情况以退出码 2 结束，并给出文件行号/请求序号/字段：

- 字段数不符、整数无法解析；
- `len(fragments) != valid_len + pad_len`；
- 掩码长度不符、掩码计数与 `valid_len` 不符；
- 掩码不是尾部补齐形态；
- 有效片段 id 越出匹配器词表；
- `request_seq` 重复；
- 片段数超过 `--max-fragments`（缺省 256）。

结构错误不会静默丢弃、不会按零补齐后继续。

## 3. 匹配器参数

规范文件为 NPZ：

```text
score_table          [V,L] float64
label_bias           [L]   float64
temperature          scalar
normalization        "mean" | "sum" | "none"
position_weights     [P]   optional
label_names          [L]   optional
```

也接受 `fragment_embedding[V,D]` 与 `label_embedding[L,D]`，此时
`score_table = fragment_embedding @ label_embedding.T`。JSON 参数文件
可使用同样的键，或放在 `matcher` / `parameters` / `params` 子对象内。

## 4. 标签词表

接受 TSV/CSV（首列 id、末列名称）、JSON 列表、JSON
`{"labels": [...]}`、或 NPZ `labels` 数组。标签顺序即输出
`label_index`。`label_names` 也可直接写在参数 NPZ 中。

## 5. 独立参照

规范文件为 `reference/reference_outputs.npz`：

```text
request_seq              [N]
probabilities            [N,L]      空请求为 0 行
rankings                 [N,L]      空请求为 -1
segment_totals           [N,L]      有效片段贡献之和
segment_offsets          [N+1]
segment_values           [M,K]      前 K 个候选的逐片段贡献
segment_candidate_indices[N,K]
valid_lengths            [N]
```

JSON/JSONL 参照接受
`{"request_seq": ..., "candidates": [{"rank":..., "label_index":..., "probability":...}]}`。

比较器按 `request_seq` 对齐，不按文件行序对齐；因此参照即使以乱序写入也
不会串位。

## 6. 调度与微批次

`--order` 支持：

- `source` / `arrival`：按提交序号直接处理；
- `ascending` / `forward` / `正序`：按有效片段长度升序；
- `descending` / `reverse` / `逆序`：按有效片段长度降序；
- `shards` / `external` / `外部分片`：先按外部或确定性分片分组，再在组内
  按长度升序。

`--microbatch-size` 控制窄批宽度。所有微批次都补齐到**全批固定宽度**
`max(valid_len)`，有效位置之外权重为 0；因此宽度与顺序只改变分组，不
改变逐请求求和形状。`--shard-file` 可给出 `request_seq -> shard` 的
TSV/JSON/NPZ 外部分片映射；内置数据的 `shards.tsv` 即按到达顺序轮转分配到
8 个外部片，而不是简单按请求序号取模。

## 7. 输出

`run` 在 `--out` 目录写出：

- `requests.jsonl`：按提交位置逐条一行，含状态、重复位置、完整候选；
- `candidates.csv`：逐请求逐候选一行；空请求没有候选行；
- `request_audit.jsonl`：每请求恰好一行，含原始位置、到达行、排名、处置；
- `contributions.npz`：
  - `request_seq`、`valid_offsets`、`segment_values[M,L]`；
  - `probabilities`、`rankings`、`status`、`excluded`；
  - `valid_len`、`pad_len`、`total_len`；
- `summary.json`：请求/片段计数、耗时、`VmHWM` 峰值内存、配置；
- 若传入 `--reference`，另有 `comparison.json`。

每条记录同时给出 `position`（本批输出中的 0 基序号）与
`submission_position` / `request_seq`（译者原始提交位置）。正常批次中
`position` 与 `submission_position` 相同；若外部数据的请求序号有空洞，
输出仍按原始序号升序排列，并以 `submission_position` 为准。

## 8. 状态与处置

- `ranked`：有效占比 >= 30%，正常参与排名；
- `low_valid`：有效占比 < 30%，仍正常参与排名，不作例外；
- `empty`：`valid_len == 0`，不产生候选、不进入排名统计；
- `duplicate`：`requests.jsonl` 中的布尔字段；同标识的每个提交位置都保留
  独立结果，并列出同标识的全部位置。

`excluded_from_ranking` 仅对 `empty` 为真。排除空请求后，排名、概率与
贡献界限仍按第 1、3 条执行。

## 9. 回查

```bash
python3 -m termbatch audit \
  --root data/base \
  --out artifacts/run-base \
  --request-seq 37
```

回查按需从请求、参数与已保存输出重新计算，输出：

- 原始提交位置 `position` / `request_seq`、到达行 `arrival_line`；
- 当前候选排名与概率；
- 指定候选的逐有效片段序号、片段 id 与贡献；
- 补齐贡献合计（恒为 0）；
- 与保存输出的一致性。

回查索引 `request_audit.jsonl` 每请求一行，大小与请求数同阶；逐片段明细
只在被追问的请求上按需重算，不为每条请求持久化。

## 10. 资源口径

`summary.json` 的 `peak_rss_mib` 读取 `/proc/self/status` 的 `VmHWM`。
Linux 上 `ru_maxrss` 可能通过 fork/exec 继承父进程高水位，因此不用于
判定。`elapsed_seconds` 从读入参数与请求开始，到输出文件全部写完为止。

