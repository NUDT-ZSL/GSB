# 水下训练片段检索与字段证据账目（Swim Clip Retrieval）

教练从水下训练视频切分片段中，按「泳姿 + 动作周期 + 计时/划频异常 + 转身」检索目标片段。
本项目把异构元数据归一、自然语言描述解析、四类字段分量、覆盖度/稳定性融合权重、
可解释排序归因、排序指标与低置信查询、SQLite 账目回看和固定种子真值生成做成一条
可重复执行的命令行流水线。只依赖 Python 标准库（`sqlite3`/`json`/`argparse`/`random`）
与 NumPy 向量化计算；无外部数据库、无网络/视频依赖。

## 快速开始

要求 Python 3.10+（开发与验收环境为 WSL Ubuntu、Python 3.14、NumPy 2.5.5、pytest 9）。

```bash
python3 -m pip install -r requirements.txt     # 或 bash scripts/setup_env.sh
python3 swim_search.py run                     # 首次运行自动用固定种子生成 data/ 并完成全流程
```

一条命令跑完「生成数据 → 装载归一 → 解析查询 → 分量 → 权重 → 排序 → 指标 → SQLite」：

```bash
bash scripts/run_acceptance.sh                  # 依赖安装 + 生成 + run + pytest + 两层验收
```

常用分步命令（均在仓库根目录执行）：

```bash
python3 swim_search.py generate --force         # 固定种子 20261207 重新生成 data/
python3 swim_search.py load                    # 装载并归一 data/swim_clips.json
python3 swim_search.py parse-query --text "自由泳 第3周期 50米分段计时超过 29.0 秒"
python3 swim_search.py score-query --text "蝶泳 第10周期 划频高于 60 次/分" --out /tmp/q.json
python3 swim_search.py run --top-k 5 --bootstrap 64
python3 swim_search.py metrics                 # 逐查询指标与汇总
python3 swim_search.py query --query-id Q03    # 从 SQLite 回看单查询完整账目
python3 swim_search.py verify                 # 进程内 10 项验收核对
python3 scripts/verify_acceptance.py           # 独立脚本 11 项复算（不导入 swimret）
```

## 数据与固定种子真值

`swimret/generator.py` 以 `seed=20261207` 的单一 `random.Random` 流按固定顺序构造，
序列化使用排序键 + 固定缩进，**同种子逐字节一致**（`verify` 会在两个临时目录各生成一次
并与 `data/` 现盘文件比对 SHA-256）。

- `data/swim_clips.json`：56 条片段 = 14 个 `(泳姿, 周期)` 场景 × 4 个角色
  （异常目标 A / 正常配对 N / 缺失载体 M / 部分分段 P）。原始记录混用 5 套键名与值形态
  （`stroke_label`/`stroke`/`swim_style`/`stroke_type`/`style`；中英文字段名；
  字典/对象列表/带单位字符串等），并包含泳姿别称、大小写混写、周期短语变体、
  部分区间分段、划频/转身缺失与显式 `missing_fields` 标记。
- `data/swim_queries.json`：18 条查询。`Q01–Q14` 为带全量人工等级（0–3）的标注查询；
  `Q15/Q16` 无标注（参与检索但不计指标，保留在结果中）；`QE1`（空描述）、`QE2`
  （无槽位描述）用于 `E_QUERY` 路径。
- `data/ground_truth.json`：潜真值（每片段真实泳姿/周期/分段/划频/转身）、每条查询的
  意图槽位、**12 对同泳姿同周期但计时/划频/转身方向显著不同的方向核对配对**
  （`direction_pairs`，含 `positive_clip_id/negative_clip_id` 与方向），以及两个
  元数据可靠性挑战 `Q13`（测量离群点 `C0049` 头名但人工等级低）与 `Q14`
  （转身/划频双误报 `C0053` 头名、真目标 `C0054` 转身缺失）。
- `data/generation_manifest.json`：种子、文件字节数与 SHA-256。

## 处理规则与账目口径

**1. 装载与归一（`swimret/normalize.py` + `swimret/vocab.py`）**
- 泳姿映射到 5 个规范名 `freestyle/breaststroke/backstroke/butterfly/medley`，
  覆盖中英文别称、缩写（FR/BR/BK/FL/IM）、大小写与空白混写；无法识别返回
  `E_FIELD`（含 `clip_id`、`field=stroke_label`、原值与原因）。
- 周期支持整数、`第N周期`、中文数字、`Cycle N`、`周期N`、`C0N`；分段区间统一为
  `50m/100m/25m/S1…`；秒值支持 `28.4`、`28.4s`、`1分02.3秒`、`1:02.3`；
  负数计时/划频返回 `E_FIELD`（`field=split_times/stroke_rate`，含片段号）。
- 每条片段输出 `sources`（五个字段各自的原始键与 `clips[i].key` 路径）、
  `traces`（原值→归一值与规则）、`missing` 登记；缺失一律为 `null` + 缺失标记，
  **绝不写成 0**。转身未知词归一为缺失并留痕。
- CLI 遇到 `E_FIELD`：报告仍写入 `normalization_report.json`，命令退出码 `3`。

**2. 查询解析（`swimret/queryparse.py`）**
- 槽位：`stroke`（规范泳姿+原文提及）、`cycle`（周期值+跨度）、
  `timing[]`（`target=split/cadence`、`op=gt/lt/between/near/anomaly`、
  `threshold/threshold2`、`segment`、单位 `s/spm`）、`turn`（`wanted` 极性）。
- 识别区间表达（`A 到 B`、`A~B`、`A-B`）、比较词（超过/大于/高于/>、
  低于/小于/<、偏低/偏慢）、单位（秒/s、次/分、spm）、分段（`50米`、`第3段`、`S2`）
  与转身肯定/否定短语。
- 所有被槽位与领域词吸收的跨度从原文剔除，剩余片段进 `residual`；空描述或无任一
  可执行槽位返回 `E_QUERY` 并原样保留 `raw_text`（如 QE2 残余 `["按日期归档"]`）。
  `parse-query` 对 `E_QUERY` 退出码 `2`。

**3. 四类字段分量（`swimret/components.py`，NumPy 向量化）**
- `stroke`/`cycle`：归一值与查询条件精确匹配 → `1/0`；字段缺失 → 中性 `0.5` +
  `missing=true`。
- `split`/`cadence` 连续分量：先用候选有效值得稳健离散度
  `σ=1.4826·MAD`（退化时回退样本标准差/字段默认尺度并记录），再按条件计算：
  - `gt`：`C=clip(0.5+0.5·tanh((x−t)/σ),0,1)`；`lt` 反向；
  - `between [lo,hi]`：`C=exp(−dist(interval)^2/σ^2)`；`near`：高斯核；
  - 无阈值异常：相对字段中心的稳健离群 `C=1−exp(−0.5·z²)`。
  缺失值统一 `0.5` 并置缺失标记。
- `cadence_turn` 通道把查询激活的子信号（划频连续分、转身匹配分）等权混合，
  并在 `subscores` 中保留子分。
- 每个分量附带 `provenance`：方法、阈值、σ/中心/估计器/样本数、参与离散度的
  `sample_clip_ids` 与训练样本来源说明；`detail` 含每片段原值/z/偏差。

**4. 覆盖度 + 稳定性权重（`swimret/weights.py`）**
- 覆盖度 `cov_f`：查询激活该通道时，候选片段中该通道（或激活子信号）有效比例的均值；
  未被查询激活的通道 `cov=0`。
- 稳定性 `var_f`：以 `sha256(seed|query|field)` 派生的确定性 NumPy 种子做
  `B=64` 次候选 bootstrap 重采样，重算通道分量后取通道均值的样本方差
  （`stability_variance`）。
- 权重：`raw_f = cov_f · (1 + var_f / 0.002)^−1`，`w_f = raw_f / Σ raw`（和为 1，
  含舍入修正）。权重随查询槽位/缺失模式自动变化；权重表逐行给出 `coverage`、
  `stability_variance` 两项来源数值与 `coverage_source`/`stability_source`。
- 全部通道 `raw=0`（无任何「查询激活且候选有效」覆盖）→ `E_WEIGHT`，
  `score-query` 退出码 `4`（夹具 `tests/fixtures/edge_no_coverage.json` 可复现）。

**5. 融合排序、Top-k 与驱动归因（`swimret/ranking.py`）**
- 总分 `S_c=Σ_f w_f·C_{c,f}`，按分数降序、`clip_id` 升序确定性 tie-break。
- 等权基线固定 `w=0.25` 四通道（未激活通道分量为常数中性，不影响次序）。
- Top-k 声明规则：非整数或 `k<1` 回退默认 `5` 并记 `invalid_k*`；`k>N` 裁剪到 `N`
  并记 `k_exceeds_candidate_count`；`top_k_policy` 保存 requested/effective/reasons。
- 对融合名次与等权名次不同的片段，输出 `shifts[]`：双名次、`rank_delta`、
  驱动字段（在查询激活字段中取 `|(w_f−0.25)·C_f|` 最大者）、该字段分量、
  融合/等权权重与加权差值，以及四字段完整 `contribution_account`。

**6. 指标与低置信清单（`swimret/metrics.py`）**
- 对标注查询按有效 Top-k 计算 `Precision@k / Recall@k / Hit@k / MRR / NDCG@k`
  （增益 `2^g−1`，IDCG 用全候选等级理想排序）/ `AP@k`，相关阈值 `grade≥1`；
  `metrics.json` 含逐查询与宏平均汇总。无标注查询 `evaluated=false` 但保留账目。
- 低置信规则（常量 `LOW_CONFIDENCE_GRADE_GAP=2`，独立脚本同值复算）：
  融合第 1 名人工等级比全候选最佳等级低 ≥2 级，或 Top-k 内无 `grade≥1` 命中。
  清单条目带原因、头名/最佳等级与名次、`dominant_field`（权重最大字段）、
  `dominant_weight`、`dominant_component_top1` 及头名全部分量/子分。
  当前数据稳定产出 `Q13`、`Q14` 两条。

**7. 持久化与回看（`swimret/storage.py` + `output/swim_retrieval.sqlite3`）**
- 表：`run_meta`、`clip_records`（原始/来源/归一/痕迹/缺失 JSON）、
  `query_records`、`component_scores`（四列宽表 + 缺失/可用性/细节/子分）、
  `component_provenance`、`weight_rows`、`ranking_rows`、`ranking_meta`、
  `query_metrics`、`query_accounts`（单查询完整账目 JSON）。
- `run_id = sha256(三份输入字节 + 运行参数)[:16]`；同 run_id 重跑先删旧账再写，
  同输入同参数重复执行的权重/排序/指标 JSON 逐字节一致（pytest 与 verify 均验证）。
- `python3 swim_search.py query --query-id Q03` 直接读 SQLite 并写出
  `output/query_lookback_Q03.json`；`output/by_query/Q*.json` 为每查询完整账目。

## 输出文件

| 文件 | 内容 |
| --- | --- |
| `data/swim_clips.json` / `swim_queries.json` / `ground_truth.json` / `generation_manifest.json` | 固定种子数据集、查询+人工等级、真值配对/挑战、哈希清单 |
| `output/normalization_report.json` | 逐片段来源清单、转换痕迹、缺失登记、`E_FIELD` 错误、覆盖度 |
| `output/query_parses.json` | 18 条描述的槽位、残余、状态 |
| `output/components.json` | 每查询每片段四分量、缺失/可用标记、bootstrap 稳定性、来源说明 |
| `output/weights.json` | 每查询四字段权重表与覆盖度/方差两项来源 |
| `output/rankings.json` | Top-k 策略、全量融合排序、等权基线、移位驱动归因 |
| `output/metrics.json` | 逐查询指标、宏汇总、低置信清单 |
| `output/by_query/Q*.json`、`output/query_lookback_*.json` | 按查询回看的完整账目 |
| `output/swim_retrieval.sqlite3` | 上述全部账目的 SQLite 持久化 |
| `output/acceptance_report.json` | `swim_search.py verify` 的 10 项核对结果 |
| `output/independent_verification.json` | 独立脚本 11 项复算结果 |
| `artifacts/acceptance_report.json`、`artifacts/independent_verification.json` | 验收报告副本 |

## 验收结果（当前种子 20261207）

- `python3 -m pytest`：**27 passed**（词典/生成器确定性/归一错误码/解析槽位/方向配对/
  权重 `E_WEIGHT`/Top-k 裁剪/指标手算/低置信规则/归因公式/端到端 DB 与幂等）。
- `python3 swim_search.py verify`：**10/10 checks passed**，覆盖生成器逐字节复现、
  `E_FIELD/E_QUERY/E_WEIGHT` 夹具、解析槽位对真值、12 对分量方向、权重公式复算、
  排序与归因复算、指标/低置信复算、SQLite↔JSON 一致、两次临时目录重跑账目一致。
- `python3 scripts/verify_acceptance.py`：**11/11 checks passed**（纯标准库、不导入
  `swimret`），独立复算指标与低置信清单、方向配对、挑战场景、等权/融合排序与驱动归因、
  权重算术、归一痕迹、SQLite 回读与 CLI 错误码黑盒。
- 检索汇总（k=5，14 条标注查询宏平均）：`Precision@5=0.9857`、`Hit@5=1.0`、
  `MRR=1.0`、`NDCG@5=0.9619`；低置信查询 `Q13/Q14` 均带主导字段分量；
  当前权重下等权基线对比共产生 53 条移位归因记录（集中在 Q01–Q03 的计时字段驱动）。

## 目录结构

```
swim_search.py            # CLI 入口（generate/load/parse-query/score-query/run/query/metrics/verify）
swimret/                  # 核心包
  vocab.py                # 泳姿/周期/分段/秒/划频/转身归一词典与原语
  generator.py             # 固定种子生成器 + 逐字段真值/方向配对/挑战场景
  normalize.py            # 元数据装载、归一痕迹、缺失登记、E_FIELD
  queryparse.py           # 描述槽位解析、区间阈值、残余、E_QUERY
  components.py           # NumPy 四字段分量 + 稳健离散度 + bootstrap 稳定性
  weights.py              # 覆盖度×稳定性权重、归一、E_WEIGHT
  ranking.py              # 融合排序、Top-k 裁剪、等权基线、驱动归因
  metrics.py              # 排序指标 + 低置信清单规则
  storage.py              # SQLite 建表/写入/按查询回看
  pipeline.py             # 端到端编排与 JSON 落盘
  verify.py               # 进程内验收核对
scripts/
  setup_env.sh            # 环境与 NumPy 安装
  run_acceptance.sh       # 一键验收
  verify_acceptance.py    # 独立复算脚本（仅标准库）
tests/                    # pytest 套件 + 错误路径夹具
data/ output/             # 生成数据与账目产物（首次运行自动创建）
```

## 需求对照

1. 装载归一与 `E_FIELD`：`swimret/normalize.py`、`swimret/vocab.py`、
   `output/normalization_report.json`、`tests/test_normalize.py`、`tests/fixtures/bad_clips.json`。
2. 描述解析三槽位与残余/`E_QUERY`：`swimret/queryparse.py`、`output/query_parses.json`、
   `tests/test_queryparse.py`。
3. 四类字段分量、中性缺失标记与训练样本来源：`swimret/components.py`、
   `output/components.json`（`scores_matrix/missing_matrix/provenance`）。
4. 覆盖度+稳定性权重、两项来源、随查询变化、归一、`E_WEIGHT`：`swimret/weights.py`、
   `output/weights.json`、`tests/test_components_weights.py`。
5. 融合排序/Top-k 裁剪记录/移位驱动字段与分量差值：`swimret/ranking.py`、
   `output/rankings.json`（`top_k_policy`、`shifts`）、`tests/test_ranking_metrics.py`。
6. 逐查询指标+汇总+低置信清单（带主导字段分量），无标注保留：`swimret/metrics.py`、
   `output/metrics.json`。
7. 固定种子生成器与逐字段真值/成对方向核对：`swimret/generator.py`、`data/`、
   `tests/test_generator.py`。
8. SQLite 持久化、按查询回看、同输入重复执行账目一致：`swimret/storage.py`、
   `output/swim_retrieval.sqlite3`、`swim_search.py query`、`tests/test_pipeline_db.py`。

> 说明：原始任务书随初始提交保存在 git 历史的 `README.md` 中；本文件为实现与使用文档。
