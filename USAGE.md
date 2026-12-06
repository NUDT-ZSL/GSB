# 渡轮验票 B+Tree 离线索引内核 — 使用与验收说明

仅使用 Python 3 标准库（`sqlite3`、`json`、`random`、`pathlib`、`unittest` 等），
不安装任何第三方包。开发验证环境：WSL Ubuntu + Python 3.14（Python 3.9+ 可运行）。

## 一键运行

```bash
cd /home/liang/feedback/uid42a8691e-default-1063
python3 run.py                      # 固定种子 20261207 全量场景 + 验收 + 重跑核对
python3 verify_acceptance.py        # 同上，并额外运行 tests/ 全部单元/随机对账测试
python3 -m unittest discover -s tests -v
```

常用参数：

```bash
python3 run.py --seed 20261207 --leaf-capacity 6 --internal-capacity 4 \
               --fill-factor 0.5
python3 run.py --quiet              # 只打印验收清单
python3 run.py --skip-rerun         # 跳过第二次重跑逐项比对
```

退出码为 `0` 表示规范场景全部校验/比对通过；结构校验失败或参考比对不一致时为 `1`。

## 目录结构

```
run.py                         # 主入口：生成样本 -> 逐操作运行 -> 人工样本 -> 重跑核对
verify_acceptance.py           # 独立验收入口（含单元测试）
requirements.txt               # 仅标准库说明
ferrybtree/
  model.py                     # 验票事件结构、JSONL 解析、行号级错误清单
  generator.py                 # 固定整数种子生成事件流与操作脚本
  sqlite_store.py              # sqlite 本地票务库与回表路径
  btree.py                     # 主 B+Tree 内核（页号/分裂/借用/合并/叶链/查询/校验/快照）
  reference.py                 # 独立参考 B+Tree（独立节点与流程，同策略参数）
  compare.py                   # 结构指纹与逐操作深层差异、查询结果比对
  manual_cases.py              # 人工构造样本执行器（断言分支事件与落点）
  pipeline.py                  # 操作序列编排、停止规则、JSON 持久化
  acceptance.py                # 固定种子重跑逐项一致性核对
  app.py                       # CLI 与验收报告汇总
samples/
  ticket_events.jsonl          # 种子生成的 182 行事件流（含 6 条缺陷行）
  operation_script.json        # 24 条补传插入 + 34 条撤回删除 + 13 个跨页查询
  generation_meta.json        # 种子与计数元数据
  manual/
    page_full.json             # 人工页满 -> 叶分裂 -> 根分裂/树高升高（含精确断言）
    branch_borrow_merge.json   # 人工低填充 -> 左借用 -> 左合并 -> 根塌缩（精确字段断言）
    low_fill.json              # 48 键对称满页树全量撤回：级联合并/内部旋转/两次根塌缩
    cross_page_query.json       # 跨页/等值/窄范围/空区间/全量查询路径断言
tests/test_btree.py            # 解析、分支、10 组随机差分、故障停止、确定性测试
output/                        # 主运行产物（每次运行重建）
output_recheck/                # 同种子第二次完整运行，用于逐项一致性比对
```

## 记录结构与键

每条验票事件为 JSON 对象，字段：

| 字段 | 含义 |
| --- | --- |
| `serial` | 验票流水号（票务库主键，全局唯一） |
| `voyage_id` | 船次编号，如 `V01` |
| `dock_id` | 码头编号，如 `D03` |
| `logic_time` | 验票逻辑时刻，紧凑整数 `YYYYMMDDHHMM` |
| `ticket_type` | 票种：`ADULT/CHILD/SENIOR/GROUP` |
| `status` | 终端状态：`VERIFIED/RECHECKED/VOID` |

B+Tree 复合键为 `(voyage_id, logic_time)`，按元组字典序比较；叶页项保存
`serial` 作为回表指针，完整事件落在 `output/ticket_library.db` 的
`ticket_event` 表（撤回操作把该行 `status` 更新为 `WITHDRAWN`，索引键删除）。

输入缺陷行（重复流水号 2 条、船次缺失 2 条、同船次同时刻键重复 2 条）
连同原始文件行号写入 `output/error_report.json`，错误记录不进索引、不入库。

## 结构策略（主内核与参考实现共同遵守）

- 叶页容量 `leaf_capacity=6`，内部页分隔键容量 `internal_capacity=4`，填充因子 `0.5`。
- 分裂触发：叶页插入后键数 `> leaf_capacity`（即原页已满再插入）；
  分裂落点 `split_left = round_half_up(n * fill_factor)`；叶分裂提升右页首键，
  内部分裂提升中位分隔键并从本页移除；根分裂新建内部根，树高 +1。
- 下溢阈值：叶页 `floor(capacity*fill)=3`（键数 `<3` 触发），内部页 `2`。
  再平衡顺序：先向左兄弟借用（移动边界键并回写父分隔键），再向右兄弟旋转借用；
  均不可借时优先与左兄弟合并，否则与右兄弟合并；内部页下溢执行对称旋转/合并，
  并沿父链递归；根内部页只剩一个子页时塌缩，树高 -1。
- 内部节点约定：`keys[j]` 是 `children[j+1]` 子树的最小键（右子树包含下界），
  因此查找/删除/范围起始下行统一使用 `bisect_right` 选择子页。
- 全部叶页由 `prev_leaf/next_leaf` 组成按键序的双向链表。

## 产物文件怎么看

- `output/run_summary.json`：种子、配置、输入错误计数、操作总数、最终树高/页数/键数、
  各类结构事件计数、校验与参考比对结论、13 个查询的落点页与命中数。
- `output/error_report.json`：带 `line_no/code/message` 的结构化错误清单与全部接受记录。
- `output/structural_events.json`：按时间顺序的全部
  `leaf_split/internal_split/root_split/leaf_borrow/leaf_merge/internal_borrow/internal_merge/root_collapse`
  事件，含触发条件、页号、拆分键集合、提升键、移动键、父分隔键前后值、子页变化。
- `output/tree_snapshots.json`：每个操作序号后的完整树快照
  （根、树高、叶链、每个页的键集合/流水号/子页/父节点/叶链指针/父给定键范围）。
- `output/operation_trace.jsonl`：每行一个操作（共 247 行），含请求、本次结构事件、
  完整校验报告、参考比对差异、查询路径（下行比较、起止落点、逐页访问序列、命中记录、
  每条命中的 `table_lookup` 回表 SQL/rowid/ sqlite 记录）。
- `output/validation_report.json`：逐操作校验摘要、`first_failure`（本规范运行为 null）、
  最终校验明细与违规项。
- `output/reference_comparison.json`：主内核与 `ferrybtree.reference.ReferenceBTree`
  逐操作的高度、叶页键分组、各层内部键、父键范围、查询结果集比对结论与首个差异。
- `output/manual_cases_report.json`：4 个人工样本的逐步断言结果与事件明细。
- `output/rerun_check.json`：同种子重跑后 7 类 JSON/JSONL/文本产物逐项比对结论与样本哈希。
- `output/acceptance_report.json`：汇总所有验收项的 `overall_passed`。
- `output/report.txt` 与 `output/tree_structure_final.txt`：管理员可读的文本报告与最终 ASCII 树。

## 停止规则

每个操作后立即执行结构校验；一旦报告非空，管线把首个失败操作序号、违规类型、
节点页号与期望范围写入 `validation_report.json` 并停止后续序列（见
`tests/test_btree.py::test_pipeline_stops_at_first_validation_failure` 的故障注入测试）。
与独立参考实现出现首个不一致时同样中止并记录两侧深层差异。

## 复现性

所有随机数来自 `random.Random(seed)` 专用实例，不使用全局随机状态；页号按创建顺序
确定性分配；JSON 序列化不含时间戳。`python3 run.py` 重复运行会重建相同的
`samples/` 与 `output/`，`output/rerun_check.json` 证明第二次完整运行的快照与日志逐项一致。
