# 动作任务检索分层评估工具

这是一个可离线、可重复运行的动作任务检索评估工具。它对同一组动作任务查询和物品相关等级标注，比较多套召回/排序策略的 NDCG@k 与 MAP@k，并通过层内配对 bootstrap 判断策略差异是否具有统计意义。

## 环境与快速开始

```bash
python3 -m pip install -r requirements.txt
python3 main.py all
```

`all` 会按固定种子重新生成样本、运行评估并执行内嵌真值验收。常用命令：

```bash
python3 main.py generate --config config.json
python3 main.py evaluate --config config.json
python3 main.py accept --config config.json
python3 -m unittest discover -s tests -v
```

默认配置为仓库根目录的 `config.json`，输入在 `data/`，报告在 `output/`。所有路径均相对于配置文件所在目录解析，因此从其他目录执行时仍能定位数据。

## 指标口径

- 排序列表先按物品首次出现去重，再截断到 k。重复项不会重复贡献指标，也不会挤掉后续有效候选项。
- NDCG@k 使用指数增益 `2^rel-1` 和对数折扣；IDCG 使用该查询全部已标注等级中排序后的前 k 项。
- MAP@k 将 `relevance >= relevance_threshold` 视为二元相关；AP 分母为 `min(k, 不同相关标注物品数)`。
- 未出现在标注表中的物品按相关等级 0；缺省等级也按 0；负等级在读取时归零。
- 无相关标注或 IDCG 为 0 时，该查询 NDCG/MAP 记为 0。
- 整体指标是全部可分层查询的算术平均，等价于按原层查询规模合并的分层重采样结果。

## 输入格式

支持 JSON 数组、带 `records`/`rows`/`data` 等数组字段的 JSON 对象，以及 JSON Lines。规范字段如下。

`data/queries.jsonl`：

```json
{"query_id":"q0001","query_text":"将红色杯子递交给协作人员","task_type":"handover","difficulty":"hard"}
```

`data/relevance.jsonl` 每行表示一个物品与动作关系等级：

```json
{"query_id":"q0001","item_id":"item_q0001_00","relevance":3}
```

`data/rankings.jsonl` 每行是一个策略对一个查询的排序结果：

```json
{"strategy":"hybrid","query_id":"q0001","ranked_items":["item_q0001_00","item_q0001_05"]}
```

也接受常见别名，例如 `id`、`action_task_type`、`query_difficulty`、`strategy_id`、`items`。

## 配置

关键字段：

- `seed`: 固定随机种子；生成器和分层 bootstrap 都使用它。
- `bootstrap_samples`: 每层重采样次数，必须至少为 2。
- `confidence_level`: 置信水平，默认 0.95。
- `cutoff` 或 `k`: NDCG/MAP 截断位置。
- `relevance_threshold`: MAP 的二元相关阈值。
- `ndcg_gain`: `exponential` 或 `linear`。
- `reference_tolerance`: 主实现与独立参考实现的最大允许绝对差。
- `input.queries`、`input.relevance`、`input.rankings`、`input.truth`: 输入路径。
- `output_dir`: 报告与明细输出目录。

## 重采样与显著性

每个分层使用独立随机流：`PCG64(SHA-256(purpose, seed, layer_id))`。同一层的所有策略和策略对复用同一组重采样索引，且不读写进程级全局随机状态。相同配置和相同输入重跑时，索引、置信区间、p 值和报告内容完全一致。

差异定义为 `A-B`。双侧 p 值来自零中心化配对 bootstrap 分布；只有同时满足 `p < 1 - confidence_level` 且差异 CI 不包含 0 才标记显著。判定值为 `significant_superior`、`significant_inferior` 或 `not_significant`。

推荐排序使用保守分数 `0.5 * 整体点估计 + 0.5 * 整体 CI 下界`；综合排序对 NDCG 与 MAP 的保守分数取平均。报告同时列出整体置信区间重叠、无法仅凭区间区分的策略组合。

## 输出文件

- `output/report.json`: 完整机器可读报告，包含分层、逐查询指标、bootstrap、配对检验、推荐与指标自检。
- `output/report.md`: 面向课程演示的中文报告。
- `output/stratified_queries.csv`: 分层查询清单。
- `output/problem_queries.csv`: 缺任务类型、缺难度或缺标注的问题查询。
- `output/per_query_metrics.csv`: 每个策略/查询的 NDCG、MAP、截断、重复和缺标注统计。
- `output/strategy_overall.csv`、`output/layer_point_estimates.csv`: 点估计。
- `output/bootstrap_intervals.csv`: 分层和整体指标的分位数、标准差与置信区间。
- `output/sample_size_sensitivity.csv`: 分层样本量稳定性说明。
- `output/pairwise_differences.csv`: 全部层内及整体策略对差异、CI、p 值与判定。
- `output/recommendation_ranking.csv`、`output/indistinguishable_ci_pairs.csv`: 推荐排序与区间重叠组合。
- `output/bootstrap_indices.json`: 可直接复核的确定性重采样索引及每层 SHA-256 指纹。
- `output/metric_self_check.csv`: 主实现与 NumPy 向量化独立实现的逐项对照。
- `output/acceptance.json`: 内嵌真值验收结果。

## 样本与验收

生成器使用固定种子构造 9 个 `task_type × difficulty` 分层、7 套策略，并内嵌：

- `trial_plus` 与 `trial_base` 只在 `handover::hard` 的少数指定查询上不同，用于检查真实改进是否被检出。
- `equivalent_a` 与 `equivalent_b` 来自同一确定性模型路径，用于检查无差异对照是否误报。
- 短排序列表、重复物品、缺难度、缺标注和缺任务类型查询，用于验证边界处理。

验收命令会核对：逐查询主指标与独立实现一致；同配置两次运行报告与索引完全一致；真实差异对的 NDCG/MAP 判定正确；无差异对在所有范围均不误报。业务错误码包括 `E_CONFIG`、`E_DATA`、`E_METRIC`（指标口径不一致）和 `E_ACCEPT`（验收失败）。
