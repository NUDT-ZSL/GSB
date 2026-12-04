# 跨省流动分区裁剪核验内核 — 运行手册

面向人口流动研究数据管理员的本机核验内核：固定种子生成登记记录与写法各异的查询
模板，按「流入省份 × 统计月份」建立两级分区，对绑定参数做可追溯归一，生成裁剪
谓词并逐分区判定命中/裁剪，再以**全量分区扫描**为独立基准逐查询核对人数汇总与
年龄段分组，全部过程落 SQLite 账目并支持中断续跑。

仅使用 Python 标准库与 `sqlite3`，无外部数据库服务、无第三方依赖。

## 环境

- Python 3.10+（开发验证：Python 3.14.4 + SQLite 3.46.1）
- 在仓库根目录执行命令（本目录即包含 `flowkernel/` 包与 `main.py`）

```bash
python3 --version
python3 -c "import sqlite3; print(sqlite3.sqlite_version)"
```

## 一键全流程（推荐验收路径）

```bash
python3 main.py all
# 等价于：python3 -m flowkernel all
```

`all` 依次执行：固定种子生成 → 两级分区建立 → 逐查询归一/裁剪/基准核对/落账 →
分区摘要交叉核对 → 紧凑诊断表。退出码 `0` 表示 26 条查询全部 `MATCH` 且摘要
交叉核对全部一致；出现 `MISMATCH` 返回 `2`。

## 分阶段子命令

所有子命令都支持 `--config <配置路径>`（默认 `config/generator_config.json`）。

| 命令 | 作用 | 对应需求 |
| --- | --- | --- |
| `python3 main.py generate` | 按配置中的固定种子生成 6000 行登记记录与 26 条查询模板，写 `config/generator_config.json`、`config/query_templates.json`、`data/records.jsonl`，重建 `data/flow_kernel.db` 与原始记录表 `flow_records` | 6 |
| `python3 main.py partition` | 读取 `flow_records`，按流入省份（两位编码）× 统计月份（YYYYMM）建立 96 个叶子分区物理表，持久化分区键、行数、人数合计、年龄段分布与分区归属 | 1 |
| `python3 main.py run` | 逐查询归一参数、生成裁剪谓词、逐分区判定、裁剪聚合 + 全量基准聚合、逐键核对并写账目；默认跳过已完成查询 | 2–5、8 |
| `python3 main.py report` | 逐查询诊断视图（原始参数/归一参数与分支/谓词/命中分区/扫描行数/基准行数/回退码/核对结论） | 7 |
| `python3 main.py report --decisions` | 额外列出全部 96 个分区的命中或裁剪判定依据 | 3 |
| `python3 main.py report --table` | 26 行紧凑汇总表 | 7 |
| `python3 main.py report --json` | 账目 JSON 导出 | 7 |
| `python3 main.py partitions` | 分区摘要表（分区键/省份/月份/物理表/行数/人数/各年龄段人数） | 1、验收手工推算 |
| `python3 main.py partitions --province 44 --month 202307` | 按省份编码/名称与月份过滤摘要 | 验收 |
| `python3 main.py crosscheck` | 只用 `partition_registry` 摘要重新推算命中分区与扫描行数，与 `query_account` 账目逐条比对 | 验收第二条 |

常用续跑/重算：

```bash
python3 main.py run                  # 中断后续跑：已 completed 的查询跳过，不重复计费
python3 main.py run --limit 3        # 本轮只处理 3 条待办
python3 main.py run --query-id Q001 # 显式重算单条（无论是否已完成，attempts+1）
python3 main.py run --force          # 全部查询重新求值并覆盖账目
```

## 配置与可复现性

- 配置文件：`config/generator_config.json`，关键字段：
  - `seed: 20230707`：记录生成随机种子（模板覆盖矩阵为固定规格，随机补足部分使用 `seed ^ 0x5EED1234` 独立流）。
  - `record_count: 6000`、`month_start: 202301`、`month_end: 202308`：数据规模与多月份跨度。
  - `provinces`：12 个省份的两位编码（GB/T 2260 前两位）、全称、简称与偏斜权重（广东 18 最高，陕西/云南/广西 3–4 最低）。
  - `age_bands`：`0-17 / 18-29 / 30-44 / 45-59 / 60+` 五段口径与权重。
  - `default_bare_month_year: 2023`：裸整数月份（如 `7`）补全年份的口径，该转换以独立分支 `month_bare_integer_default_year` / `month_bare_digit_string_default_year` 留痕，不会被静默改写。

复现验证：连续两次 `generate` 后，`config/generator_config.json`、`config/query_templates.json`、`data/records.jsonl` 的 MD5 完全一致（已验证）。

## 参数归一分支

月份统一折算为整数 `YYYYMM`：

| 原始写法示例 | 归一值 | 分支名 |
| --- | --- | --- |
| `"2023-07"`、`"2023-7"` | 202307 | `month_dash_string` |
| `202307`（整数） | 202307 | `month_yyyymm_integer` |
| `"202307"`（纯数字串） | 202307 | `month_yyyymm_digit_string` |
| `"2023/07"` | 202307 | `month_slash_string` |
| `"2023.07"` | 202307 | `month_dot_string` |
| `"2023年7月"` | 202307 | `month_cn_string` |
| `7`（裸整数月份） | 202307 | `month_bare_integer_default_year` |
| `"7"`（裸数字串月份） | 202307 | `month_bare_digit_string_default_year` |
| `"2023-13"`、`202313`、`13`、`"abc"` | 失败 | `month_invalid` → `E_PARAM_UNNORMALIZED` |
| 缺省 | `None` | `month_absent`（不施加月份条件） |

省份统一折算为两位编码：

| 原始写法示例 | 归一值 | 分支名 |
| --- | --- | --- |
| `"广东省"`、`"上海市"`、`"广西壮族自治区"` | `44/31/45` | `province_full_name` |
| `"广东"`、`"广西"`、`"北京"` | `44/45/11` | `province_short_name` |
| `"44"` | `44` | `province_code_string` |
| `44`（整数） | `44` | `province_code_integer` |
| `"广东省份"`、`"99"`、`99`（不在分区描述表） | 失败 | `province_unknown` → `E_PROVINCE_UNKNOWN` |
| 缺省 | `None` | `province_absent` |

年龄段接受标准键（`18-29`）、中文标签（`30-44岁`）与年龄整数（`25` 落入 18-29）。

## 裁剪与安全回退语义

- 正常谓词例如 `province_code = '44' AND stat_month = 202307`；区间例如 `province_code = '32' AND stat_month BETWEEN 202302 AND 202306`。
- 对 `partition_registry` 中全部 96 个分区逐项求值 `province_ok` / `month_ok`：命中分区记录 `scan_rows = partition_registry.row_count`；未命中分区写入具体裁剪依据（哪个键、分区键值与归一值如何不符），不做静默省略。
- 任一绑定参数无法归一或省份编码不在分区描述表时，裁剪**安全回退为全分区扫描**，谓词显式退化为 `1 = 1`，账目记录 `fallback_code`（`E_PARAM_UNNORMALIZED` / `E_PROVINCE_UNKNOWN`）与回退原因、`fallback_count=1`；已成功归一的兄弟条件（如 Q025 的省份 44）仍参与聚合，失败条件按安全策略丢弃并在诊断中可见。回退查询同样执行基准核对。
- 本批 26 条模板中 Q020–Q022、Q026 为月份非法回退，Q023–Q024 为省份未知回退，Q025 为区间端点非法但保留省份条件；其余 19 条为正常裁剪（含全国/单维宽查询）。

## 基准核对与不一致定位

- 裁剪路径：仅扫描命中叶子表，按 `age_band` 聚合 `SUM(person_count)` 与行数。
- 基准路径：扫描全部 96 个叶子表，施加同一套有效过滤条件后同样聚合（全量分区扫描，独立于裁剪决策）。
- 核对粒度到 `分区 × 年龄段键`，并核对人数汇总、五段年龄分布（零填充）与匹配行数；任一不符则 `check_verdict=MISMATCH`、`result_released=0`（拒绝输出裁剪结果），`mismatch_json` 给出 `partition_id / age_band / pruned_people / baseline_people / delta`。
- 本仓库固定种子输入下 26/26 全部 `MATCH`，`crosscheck` 26/26 一致。

## 账目与续跑（SQLite）

数据库 `data/flow_kernel.db` 主要表：

- `flow_records`：生成器写入的原始登记记录表；
- `province_dict`：省份字典；
- `partition_registry`：分区归属 + 摘要（键、路径、物理表名、行数、人数合计、年龄分布 JSON）；
- `partition_age_summary`：分区 × 年龄段人数/行数明细；
- `query_templates`：持久化查询模板与原始绑定参数；
- `query_account`：逐查询账目（查询标识、原始/归一参数、归一过程 JSON、谓词表达式、回退码/原因/次数、命中分区清单、扫描行数、基准行数、双路汇总与年龄分组、核对结论、不一致明细、放行标志、`run_status`、`attempts`、时间戳）；
- `query_partition_decisions`：26×96 条逐分区判定流水；
- `query_run_events`：阶段事件台账。

每条查询在**单个事务**内写入账目与判定流水；进程中断时未提交的查询没有 `run_status='completed'` 账目，下次 `run` 自动重算；已完成查询默认跳过，`attempts` 不增加，实现“续跑且不重复计费”。

## 验收对照（手工推算）

以 Q001（`province="广东省", month="2023-07"`）为例：

```bash
python3 main.py partitions --province 44 --month 202307
# P_44_202307 | 44 广东省 | 202307 | rec_p44_202307 | 行数=135 | 人数合计=757
# 年龄分布 0-17=122, 18-29=251, 30-44=197, 45-59=111, 60+=76
python3 main.py report --query-id Q001
# 命中仅 P_44_202307(行=135)；裁剪=基准=757；五段分布逐项一致；结论 MATCH
python3 main.py crosscheck
# 摘要推算命中数/扫描行与账目 26/26 一致
```

独立 SQL 复核（不经过内核聚合）：

```sql
SELECT COUNT(*), SUM(person_count) FROM flow_records
WHERE province_code='44' AND stat_month=202307;          -- 135 行 / 757 人
SELECT age_band, SUM(person_count) FROM flow_records
WHERE province_code='44' AND stat_month=202307 GROUP BY age_band;
```

## 测试

```bash
python3 -m unittest discover -s tests -v
```

15 个用例覆盖：全部月份/省份归一分支与非法识别、查询级回退码、26 条端到端 `MATCH` 与账目落库、回退全扫、Q001 手工口径、裸月份与横杠字符串收敛、谓词表达式、不一致的分区×年龄段定位与拒绝放行、中断续跑/跳过/单条重算，以及子进程 CLI 全流程。

## 目录结构

```text
config/generator_config.json   # 固定种子与生成参数（仓库内配置）
config/query_templates.json    # 固定种子生成的 26 条查询模板
data/records.jsonl             # 生成的登记记录（审计副本）
data/flow_kernel.db            # SQLite：原始表/分区表/摘要/账目
flowkernel/                    # 内核包（config/generator/normalize/partitions/prune/engine/accounting/report/cli）
tests/test_kernel.py           # 单元与集成测试
main.py                        # 根目录 CLI 入口
RUNBOOK.md                     # 本手册
```
