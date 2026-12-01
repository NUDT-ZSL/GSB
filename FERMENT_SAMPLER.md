# 发酵批次主动选样组件

本地可反复运行的主动学习选样组件：根据温度曲线与已有的感官品质评定训练
品质等级概率模型，对未评定批次计算“先送哪一个”的排序，压制同一菌群下
重复度高的候选，并逐轮打印送检清单、不确定性剩余量与停止轮次。

仅依赖 **Python 3 + NumPy**，数据由固定种子生成器内置产生，无需外部数据
或在线服务。

## 快速开始

```bash
pip install -r requirements.txt

# 生成数据并执行逐轮选样（工作目录可写，记录落盘）
python3 -m ferment_sampler run --workdir ferment_workspace
# 或
./run.sh ferment_workspace default

# 按轮次回看整轮清单
python3 -m ferment_sampler inspect --workdir ferment_workspace --round 2
# 按轮次 + 批次回看入选 / 降权 / 未入选依据
python3 -m ferment_sampler inspect --workdir ferment_workspace --round 3 --batch B084

# 复读已有轮次记录（不重算、不消耗预算）
python3 -m ferment_sampler replay --workdir ferment_workspace

# 验收测试
python3 -m unittest tests.test_pipeline -v
```

所有参数都可通过命令行覆盖，例如
`--batch_size 3 --annotation_budget 18 --accuracy_target 0.9`；完整字段见
`ferment_sampler/config.py`。

## 工作目录结构

```
ferment_workspace/
├── curves/B001.txt          # 温度曲线文本（采样秒,温度；含缺失/越界缺陷）
├── ratings.csv              # 初始已评定批次等级（训练标签）
├── heldout.csv              # 固定预留留出批次及真实等级
├── truth.csv                # 全部批次真实等级与人工构造标记（验收留档）
├── manifest.json            # 数据资产清单与固定种子配置指纹
└── runs/<run-name>/state.json  # 可复读的逐轮记录（送检/评分/降权/指标）
```

重新运行同名 `run-name` 时先读取 `state.json`：已完成则原样复读，中断过
则从下一编号轮次继续；配置指纹不一致会直接报错，避免混用不同配置。

## 业务要求与实现对照

1. **样本池构建与可复算划分** — `generate.py` 用 `np.random.default_rng(seed)`
   分层切分训练/留出/候选池；`data.build_sample_pool` 打印规模、等级计数与
   采样点数统计，重复载入得到相同划分。
2. **等间隔重采样 + 概率模型 + 熵 + 不可查询规则** — `data.parse_curve` 在
   评分前把空字段（缺失）、超出 `[temp_min, temp_max]`（越界）、合法点不足
   的批次标为不可查询；`data.resample` 线性插值到固定点数；
   `model.SoftmaxClassifier` 输出各等级概率，`normalized_entropy` 给熵分量。
3. **分层多折分歧（平均总变差距离）与加权合成** —
   `model.stratified_folds` 按批次等级分层，`average_total_variation` 计算折
   对平均 TVD；`composite_score` 按 `entropy_weight/disagreement_weight`
   合成，输出同时列出两个分量。
4. **最小最大归一化欧氏距离、同群、冗余惩罚** — `similarity.SimilarityIndex`
   逐特征 min-max 归一化后算两两欧氏距离，低于阈值连边并以并查集求连通群；
   `apply_penalty` 按同群内已入选/已评定参照的历史查询分施加惩罚，记录每个
   被降权批次的幅度与参照来源批次。
5. **贪心选样、预算约束、并入重训** — `selector.ActiveSelector.run` 按惩罚后
   分数降序贪心，清单长度同时受 `batch_size`、剩余预算与候选池规模约束；
   入选批次移出候选池、揭示真实等级并入训练集后下一轮重训。
6. **不确定性总量、缩减比例与停滞标记** — 每轮以候选池原始查询分均值作为不
   确定性总量；缩减为负或低于 `stagnation_epsilon` 计一次“无实质下降”，连
   续两轮（或 `strict_negative_stop=True` 时负缩减立即）标记采集停滞并停轮，
   不静默继续消耗预算。
7. **留出准确率与停止条件** — 每轮在固定预留留出集上评估准确率；达到
   `accuracy_target`、预算耗尽、采集停滞、达到最大轮次或候选池空时停止，
   输出停止轮次、原因、末轮准确率与逐轮准确率曲线。
8. **可复读记录与回看** — 每轮的送检清单、评分分量、降权记录、不确定性与
   留出指标全量写入 `state.json`；`inspect` 支持按轮次号回看任意批次的入选
   或降权依据；中断续跑经测试与一次跑完逐轮数值完全一致。

## 验收数据设计

固定种子数据集中人工构造了三类特殊批次（标记在 `truth.csv`）：

- `hard`：相邻等级模板近似等权混合的真实高不确定批次，分布在候选池与留出集；
- `duplicate`：6 个同群簇，簇内曲线仅含极小噪声，用于验证降权与不重复入选；
- `invalid`：含缺失点、72.4℃ 越界点或两者皆有的批次，验证不可查询规则。

`tests/test_pipeline.py` 断言：首轮最高分清单全部命中候选池 `hard` 批次、
同群簇至多一个批次入选、降权均带参照来源与距离、不可查询批次永不入选、
截断续跑与一次跑完逐轮一致。
