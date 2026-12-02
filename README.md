假肢训练平台的运维员在康复训练高峰到来前，需要依据各训练终端断续上报的测量数据回答一个具体问题：GPU 推理、会话接入、动作评分三类资源中哪一类会先饱和，现有配额下还能撑多少在线训练者，应当扩到哪个档位。训练终端按自身采样周期上报在线用户数、请求速率、CPU 与显存占用、队列深度与响应时延，但终端会因离线、重启或网络抖动断报，恢复后补传的样本时刻与前序样本重叠，直接按峰值利用率估算会把饱和点算偏，导致扩容档位选小、高峰排队超时。运维员需要一套本机可反复运行的容量评估内核，把杂乱上报整理成对齐样本，拟合出每类资源的饱和曲线与安全水位，并给出带缺口敏感性说明的扩容建议。

任务环境与准备：
在 WSL Ubuntu 上准备 Python 3 运行环境，并安装 NumPy 用于曲线拟合与分桶统计。
在空目录中创建本题项目，运行入口由单一脚本提供命令，生成器种子、配额声明、档位表与网格步长均从本地 JSON 文件读取。

业务要求：
1. 读取训练终端测量上报与资源配额声明，按统一逻辑时刻网格（网格步长由声明的采样基准给出）对每条上报重采样，同一终端同一环节在同一时刻的补传样本按到达序号去重，保留后到覆盖先到的规则并统计被覆盖条数；输出对齐后的样本表、每段缺口区间（起止时刻与缺失样本数）与补传乱序清单，供后续分桶与拟合使用。
2. 对每类资源按利用率分桶（分桶边界与桶宽由配额声明给出），在每个桶内统计中位吞吐、P95 时延与有效样本数；当桶内有效样本数低于声明的最小样本数时该桶标记为拒绝并在采样点表中保留拒绝原因，拒绝桶不得进入曲线拟合，输出可直接查阅的分桶采样点表。
3. 对每类资源的利用率-吞吐采样点做饱和型曲线拟合，曲线由分段线性段与指数趋近段在拐点处连续衔接构成，拐点前用分桶中位数拟合斜率，拐点后用指数逼近渐近上限；输出拐点利用率、渐近吞吐上限、衔接处连续性与残差统计，拟合需在桶数变化时保持拐点估计稳定。
4. 在时延维度单独估计背压阈值：对每类资源的利用率-P95 时延曲线，找出斜率由缓转陡的利用率位置作为建议安全水位，并与吞吐拐点比对，二者不一致时按声明的保守规则取较小者作为最终安全水位，同时输出两处估计的位置与判定依据。
5. 计算每类资源的安全水位余量、当前峰值利用率下的剩余可接纳在线训练者数量，并按声明档位表给出扩容档位建议；档位选择须保证扩容后峰值利用率落在新容量安全水位以下，若现有余量已过半则明确给出不扩容结论及理由。
6. 评估数据缺口对估计的影响：以缺口比例对拟合样本做加权扰动，重算拐点与渐近上限，输出拐点在各扰动强度下的变化区间与敏感性等级；当某类资源缺口比例超过声明上限时，在该资源的结论中标注为低置信并说明缺口所在时段，不得直接给出档位建议。
7. 用未参与拟合的留出时段数据核验饱和点：以拟合所得拐点与渐近上限预测该时段各利用率桶的中位吞吐与 P95 时延，输出逐桶预测误差与整段误差汇总；预测误差超声明容差的资源需标注为模型失配并保留对应残差明细。
8. 提供一个按固定种子生成训练终端上报序列的确定性生成器，生成内容覆盖峰值、平台期、终端离线断报、恢复后补传乱序与重复到达；同一终端标识在相同种子与参数下产生相同的上报序列，并内置每类资源饱和形状的真值参数，供拟合结果对照。

验收：
以生成器已知饱和参数与留出时段数据核验拐点、渐近上限及吞吐与P95时延误差，并检查拒绝桶、低置信与失配标注是否正确。

## 实现与运行

项目只暴露一个命令入口 `capacity_eval.py`，依赖 Python 3 与 NumPy。所有种子、
网格参数、资源配置、配额、档位表、缺口阈值与拟合参数都从根目录 `config.json`
读取。

```bash
python3 -m pip install -r requirements.txt
python3 capacity_eval.py run
```

其他命令：

```bash
# 只生成确定性上报序列
python3 capacity_eval.py generate

# 分析已有测量 JSON
python3 capacity_eval.py analyze --input data/measurements.json

# 在临时目录执行完整自检，不污染正式产物
python3 capacity_eval.py selfcheck

# 端到端单元测试
python3 -m unittest discover -s tests -v
```

`run` 默认生成 `data/measurements.json`、`data/raw_measurements.csv`、
`data/truth.json`，并把报告写到 `reports/`。

## 处理逻辑

- 对每条上报按最近网格点对齐；键为终端、资源和逻辑时刻。同键按到达序号保留
  最大者，其他到达进入补传乱序清单，覆盖条数单独统计。
- 缺口按“预期网格槽位减实际对齐槽位”计算，保留逐终端/资源区间，同时汇总为
  资源级缺口比例和缺口时段。
- 分桶统计桶内吞吐中位数、P95 时延和有效样本数。低于 `min_samples` 的桶仍保留
  在 `bucket_points.csv`，但标记拒绝且不参与拟合。
- 吞吐曲线为连续分段模型：拐点前是加权线性段，拐点后是
  `A - (A - f(knee)) * exp(-rate * (u - knee))`。拟合在固定细网格上枚举拐点，
  并要求左右分段有足够桶数；另用邻近桶宽重拟合输出桶数稳定性诊断。
- 时延采用连续 hinge 分段线性模型独立估计斜率突变点，作为背压阈值。最终安全
  水位按 `safety.rule`（默认 `min`）与吞吐拐点保守合并。
- 扩容档位取能让 `peak_utilization / capacity_factor < safe_watermark` 的最小档。
  安全水位余量超过 `no_expansion_headroom_ratio` 时直接给出不扩容结论。
- 缺口敏感性用样本所在时刻的缺口比例对分桶样本降权，重算拐点与渐近上限。缺口
  比例超过资源声明的 `max_fraction` 时，结论为低置信并列出主要缺口时段，档位为
  `null`。
- 留出时段从 `sampling.holdout_start_seconds` 开始，不参与任何拟合。逐桶比较
  预测吞吐、预测 P95 时延与实测值，按 `validation.mismatch_mode`（默认 `mape`）
  判断模型失配，并保留所有残差行。

## 主要产物

- `reports/report.json`：完整审计与结论，包含输入摘要、对齐审计、每类资源的分桶、
  拟合、安全水位、扩容、缺口敏感性、留出校验和真值对照。
- `reports/summary.md`：面向运维员的单页摘要。
- `reports/aligned_samples.csv`：去重后的对齐样本表。
- `reports/gaps.csv`、`reports/late_arrivals.csv`：缺口区间与补传乱序清单。
- `reports/bucket_points.csv`：含拒绝桶和拒绝原因的分桶采样点表。
- `reports/fit_points.csv`、`reports/latency_fit_points.csv`：拟合残差明细。
- `reports/watermarks.csv`、`reports/capacity_recommendations.csv`：安全水位与
  扩容结论。
- `reports/gap_sensitivity.csv`：各扰动强度下的拐点/渐近上限。
- `reports/holdout_buckets.csv`、`reports/holdout_residuals.csv`：留出时段逐桶
  预测与误差。
- `reports/truth_comparison.csv`：拟合结果与生成器内置真值的对照。

## 配置要点

每个 `resources[]` 声明自己的 `bucket`、`quota`、`truth`、`gap` 和 `validation`。
`truth` 仅用于生成器和验收对照；真实现场数据可以不提供该字段。`capacity_tiers`
支持 `capacity_factor`、`multiplier`、`factor`，也可按资源给出
`resource_capacity`，其相对当前 `quota.capacity_rps` 自动换算倍率。

测量 JSON 至少需要 `measurements` 数组，每行包含 `terminal_id`、`resource_id`、
`sample_time_seconds`、`arrival_seq`、`utilization`、`throughput_rps`、
`p95_latency_ms` 和 `online_users`。接入层也兼容常见的 `timestamp_seconds`、
`request_rate_rps`、`latency_p95_ms`、`online_trainers` 等别名；缺失
`arrival_seq` 时按输入文件顺序兜底。

默认数据包含五类终端、峰值与平台期、每台终端不同离线窗口、恢复补传、重复到达，
以及动作评分资源的额外上报扰动。因此默认报告中 `action_scoring` 会因缺口
6.33% 超过 5.5% 上限而标为低置信，不给出档位；GPU 推理最先饱和，建议扩到
`C3` 档。结果由固定种子 `20261203` 可重复生成。
