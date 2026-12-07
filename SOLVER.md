# 连锁门店会话兴趣推荐求解器（离线 · 固定种子 · 可复算）

面向陈列设计师逐店巡场场景：按货架顺序浏览商品并记录点击/停留，一次会话先排查
饮料区、随后转去生鲜区反复停留。本求解器用固定种子合成巡检样本，在本机离线完成
**装载校验 → 会话兴趣与主题转移 → 相邻图像余弦召回 → 陈列几何规则约束重排 →
序列证据分解 → SQLite 快照版本留存**，使每条推荐都能回溯到具体会话事件与主题转移。

仅依赖 Python 3 标准库 + NumPy；SQLite 访问使用标准库 `sqlite3`，无网络与外部服务。

## 快速开始

```bash
# 1) 环境检查（已装 NumPy 时直接通过；缺失则 pip install -r requirements.txt）
bash scripts/setup_env.sh

# 2) 生成固定种子样本（商品识别 / 陈列位规则 / 会话事件 / 真值标注）
python3 -m store_interest.cli generate --config configs/sample_config.json

# 3) 端到端求解并写入 SQLite、输出可核对文本报告与 JSON 报告
python3 -m store_interest.cli run --config configs/sample_config.json --store STORE-GZ-001

# 4) 查询单个推荐项按贡献降序的事件证据
python3 -m store_interest.cli evidence --config configs/sample_config.json \
    --session-id S001 --product-id P-FRESH-012

# 5) 回查会话快照版本
python3 -m store_interest.cli snapshots --config configs/sample_config.json

# 5b) 查看陈列位几何约束清单（层高/眼高/邻接品类/容量/占用）
python3 -m store_interest.cli positions --config configs/sample_config.json

# 6) 追加确定性新事件后重算（产生 v2，旧版本保留）
python3 -m store_interest.cli append-events --config configs/sample_config.json \
    --session S001 --topic T_FRESH --count 3
python3 -m store_interest.cli run --config configs/sample_config.json

# 7) 一键演示 / 独立验收（281 项断言）
bash scripts/run_demo.sh
bash scripts/acceptance.sh
```

`run` 在样本数据缺失时会自动调用生成器；也可加 `--json` 输出完整 JSON 报告、
`--no-db` 只计算不落库。所有路径类配置（`paths.data_dir/db_path/report_dir`）
相对于运行命令时的工作目录解析，CLI 的 `--data-dir/--db/--report-dir` 可覆盖。

## 目录结构

```
configs/sample_config.json      样本配置（种子、主题布局、会话段、求解参数、冲突对）
store_interest/
  config.py                    配置加载与求解参数
  codes.py                      业务码与退出码
  models.py                     Product/Position/SessionEvent/Dataset 数据结构
  generator.py                  固定种子生成器 + 事件追加
  loader.py                     JSON 装载、带标识错误条目、致命预检
  interests.py                 停留归一加权、商品/主题兴趣、主导主题转移序列
  recall.py                     相邻事件余弦召回、多主题合并、证据分解
  constraints.py                容量/邻接冲突/视线高度规则、贪心槽位分配与重排
  storage.py                    SQLite schema、快照版本事务、回查接口
  pipeline.py                   端到端编排与 JSON 报告
  cli.py / __main__.py          命令行入口
tests/acceptance_check.py       独立验收脚本（可直接运行）
tests/test_acceptance.py        pytest 包装
scripts/                        setup_env / run_demo / acceptance
data/sample/                    生成的样例数据（运行 generate 后出现）
output/                         SQLite 库与 JSON 报告（运行 run 后出现）
```

## 合成样本与真值

生成器以 `seed=20261208` 的 `numpy.random.default_rng` 按固定顺序消费随机流：
主题特征中心（QR 正交化 + 噪声 + 共享图像基线，类内余弦约 0.7–0.9、跨主题约
-0.3–+0.2）→ 商品特征/命名/登记位 → 会话事件（按配置的主题段、事件数、停留区间、
点击概率与固定起始时刻生成）。同一配置下两次生成的六个 JSON 文件逐字节一致
（验收第 1 组断言）。

`data/sample/ground_truth.json` 标注每个会话：
- `planned_segments` / `planned_switch_seqs`：配置的已知主题段边界（切换时刻序号）；
- `true_dominant_sequence`：用与求解器相同的权重口径核算的真实主导主题序列；
- `true_switch_seqs`：加权前缀主导发生切换的事件序号。

随仓三个会话的形状：S001 饮料(seq1–6)→生鲜(seq7–16，切换点与计划边界重合)；
S002 饮料→零食→生鲜；S003 饮料→烘焙→生鲜。验收独立复算并要求真实切换贴近
计划边界（容差 3 个事件序号）。

生成器还注入三类脏数据以验证装载容错：`P-DIRTY-NOPS` 引用不存在的
`POS-GHOST-404`（W3001）；`POS-DRINK-02` 在规则表重复登记（W3002，保留首条）；
`P-DRINK-003` 商品标识重复（W3003，保留首条）。错误只进 `load_errors` 表/报告，
不中断整体装载。

## 算法口径

### 1. 事件权重与兴趣（要求 2）

```
dwell_norm_i = dwell_i / max_j dwell_j            # 会话内最大停留归一
weight_i      = dwell_norm_i × click_multiplier   # click 事件额外加权（默认 ×2）
product_interest(p) = Σ_{i: product_i=p} weight_i
topic_interest(t)   = Σ_{i: 商品主主题(product_i)=t} weight_i
topic_share(t)      = topic_interest(t) / Σ topic_interest
dominant@k          = argmax_t Σ_{i≤k, topic_i=t} weight_i   # 平局取主题标识字典序
```

`dominant` 随事件序号形成转移序列；`dominant@k ≠ dominant@k-1` 时记录切换事件序号 k。

### 2. 相邻余弦召回与多主题合并（要求 3）

对相邻事件对 `e_i=(i,i+1)` 计算原始余弦 `edge_cos_i = cos(f_{p_i}, f_{p_{i+1}})`
（原始值写入召回来源与证据，便于核对）。余弦先单调映射为非负强度 `sim01(x)=clip((x+1)/2,0,1)`。
取会话兴趣最高的 `top_topics_k`（默认 2）个主题，候选宇宙为带这些主题标签的全部商品
（商品可有主/副多主题标签，例如果汁饮料同时挂 `T_DRINK/T_FRESH`）。

```
g(c,e_i) = (cos(f_c,f_{p_i}) + cos(f_c,f_{p_{i+1}})) / 2
term(c,τ,e_i) = sim01(edge_cos_i) · sqrt(w_i·w_{i+1}) · sim01(g) · topic_share(τ)
score(c,τ)    = Σ_{e_i 至少一端事件主题为 τ} term(c,τ,e_i)
recall(c)     = Σ_{τ ∈ tags(c) ∩ topTopics} score(c,τ)
```

同一商品在多个主题下的命中在此合并为一个去重候选，`contributing_topics` 与
`topic_scores` 保留各主题贡献；`sources` 列出每条贡献边（事件序号对、边余弦、
是否主题边界、贡献额）。

### 3. 约束重排与推荐位分配（要求 4）

陈列位占用 `occupied(p)` 由商品识别记录中登记到该位的商品数推导；容量上限来自规则表。
候选只在其贡献主题对应的主题区（`positions.zone_topic`）内选择陈列位，多主题商品可
跨区选择——这保证“关注生鲜就推荐生鲜区陈列位”的主题一致性。

- 硬约束 `RULE_CAPACITY_FULL`：`capacity_max - occupied - 本快照已分配数 > 0`；
- 硬约束 `RULE_ADJACENCY_CATEGORY_CONFLICT`：候选品类/主题与位的左右邻接品类按
  `solver.conflict_pairs`（支持主题级配对，经 品类→主题 映射展开）判冲突；
- 视线优先（连续评分，非排除）：
  `eye = clip(1 - |layer_height_cm - eye_height_cm| / eye_band_cm, 0, 1)`；
  `slack = 剩余槽位 / capacity_max`；
  `feasibility = eye_weight·eye + slack_weight·slack`（默认 0.6/0.4）。

按召回排名顺序贪心为每个候选选择可行度最高的位并占用一个槽位；无任何可行配对的候选
进入 `excluded_candidates`，逐条给出规则名与冲突对象（如
`POS-DRINK-01|adjacent=清洁用品`）。最终榜单按

```
final_score = interest_weight · (recall(c)/max_recall) + feasibility_weight · feasibility
```

（默认 0.65/0.35）降序重排，`rank_basis` 字符串完整记录各因子数值。推荐行动标注为
`原位补货`（推荐位即商品登记位）或 `调整至推荐陈列位`。

### 4. 序列证据分解（要求 5）

每条边的 `term` 按两端事件权重比例拆分到事件，聚合为每个事件对推荐项的
`EvidenceRow`：事件序号、事件 ID/类型、停留秒数、归一停留权重、点击倍数、所属主题、
与候选的原始余弦、邻边余弦加权均值、是否流内主题边界/主题转入事件、是否主导切换事件、
**主题转移贡献**（边界边拆分到该事件的贡献额）与总贡献。所有事件贡献之和恒等于该
推荐项的 `recall_score`（验收做守恒断言）。证据按贡献降序编号，可用
`evidence` 子命令对任意推荐项查询完整列表。

## SQLite 留存与版本语义（要求 6）

库文件默认 `output/store_interest.db`，主要表：

- `snapshots`：每会话每版本一行（`snapshot_id=SNAP-<store>-<session>-v<N>`、
  `version`、`input_fingerprint`（规范化事件哈希+配置哈希）、`is_current`、
  `parent_snapshot_id`、`dominant_sequence_json`、`interest_summary_json`）；
- `topic_interest` / `product_interest`：逐会话主题与商品得分、份额、排名；
- `transition_events`：逐事件序号的主导主题、是否切换、入边余弦；
- `recall_candidates`：全量去重候选、多主题贡献、召回来源 JSON；
- `constraint_checks`：每个 候选×主题区位 配对的容量/冲突/眼分/可行度/违规规则；
- `recommendations`：最终推荐榜（位置、层高/眼高、占用/容量、兴趣/可行度/综合分、
  排序依据）；
- `recommendation_evidence`：推荐项的事件级证据；
- `excluded_candidates`：被排除候选的规则与冲突对象；
- `load_errors`：带标识的装载错误；`ground_truth_sequence`：生成器真值；
  `batches`：批次/种子/配置指纹登记。
- `position_rules` / `product_catalog`：按批次+门店留存的陈列位约束清单
  （含推导占用数）与活动商品主题目录，便于不依赖 JSON 直接在库内查询。

重算语义：指纹与当前版本一致 → 返回 `unchanged`，不写新版本（重跑快照逐行一致）；
追加事件或改动配置 → 在单个 `BEGIN IMMEDIATE ... COMMIT` 事务内把旧当前版本置为
`is_current=0`、写入新版本及全部明细并指向父版本；旧版本明细完整保留，可按
`(store_id, session_id, batch_id, version)` 对照回查。验收第 6–7 组覆盖幂等与
v1→v2 演进。

## 业务码与退出码（要求 8）

| 退出码 | 业务码 | 含义 |
| --- | --- | --- |
| 0 | OK | 成功 |
| 1 | E0001/E0002 | 配置缺失/解析失败、样本数据缺失（或其他用法错误） |
| 2 | E1001_SESSION_NO_EVENTS | 声明的会话没有任何事件（诊断含会话标识） |
| 3 | E1002_POSITION_CAPACITY_ZERO | 存在容量上限为 0 的陈列位（诊断含位标识） |
| 4 | E0003 | 持久化等致命错误 |
| 5 | E2001_SNAPSHOT_NOT_FOUND | evidence/snapshots 查询目标不存在 |

装载类告警码 `W3001`–`W3007` 只记录错误条目，不改变退出码。

## 验收如何核对

`python3 tests/acceptance_check.py` 会在临时目录用同一配置重新生成样本并完成：
两次生成逐文件一致；测试内独立实现的权重/主导序列/召回公式与 `ground_truth.json`
及 SQLite 落库逐项比对（281 项断言）；证据守恒与降序；综合分按配置权重复算；
容量/冲突/视线不变量；重跑一致；追加 3 事件后 v2 事务替换且 v1 保留；
空会话/零容量 CLI 子进程退出码 2/3 与业务码；随仓样例 generate+run 冒烟。

也可 `pytest tests/test_acceptance.py`（若已安装 pytest）。

## 已验证的样例结论（seed=20261208）

- S001 主题兴趣生鲜占约 91%，主导切换精确发生在事件 7（饮料段→生鲜段边界）；
  首位推荐为生鲜商品 `P-FRESH-012`，分配到视线层 `POS-FRESH-03`（层高 150cm=眼高）。
- 切换事件 seq7 同时出现在首位推荐证据中，带非零主题转移贡献与
  `主导切换/主题转入` 标记——推荐不再停留在饮料区热度。
- 果汁桥接商品（`P-DRINK-004/008/012`，双主题标签）在多主题合并后进入推荐，
  分别落到饮料区眼层/高层；纯饮料候选因 `POS-DRINK-01` 邻接 `清洁用品`
  触发 `RULE_ADJACENCY_CATEGORY_CONFLICT`，并在槽位耗尽时叠加
  `RULE_CAPACITY_FULL`，排除记录给出完整冲突对象。
