# 口语作业合批与成本核算内核

这是一个仅依赖 Python 3.10+ 标准库的本机合批器。它读取固定种子生成器产出的录音提交事件流，按逻辑批窗聚合、切分、拆批或顺延作业，输出批次时间线、逐批成本账目、逐条决策原因，并把全部结果写入 SQLite 供按提交标识或批窗编号回查。

## 快速开始

```bash
# 完整运行；默认写入 artifacts/speech_batch.sqlite
./batchctl run \
  --config sample_config.json \
  --seed 2026 --count 48 \
  --inject-bad-samples \
  --output artifacts/sample_run.json

# 也可以使用模块入口
python -m speech_batch run --cost-limit 40

# 按提交标识回查
./batchctl query --job-id J0016

# 按批窗编号回查
./batchctl query --window 3

# 用独立核算器复核所有批次与成本
./batchctl verify

# 修改成本上限后做局部/全量逐批对照
./batchctl compare --cost-limit 35

# 修改批窗长度后做局部/全量逐批对照
./batchctl compare --window-length 13

# 运行验收测试
python -m unittest discover -s tests -v
```

`python -m speech_batch` 与 `./batchctl` 等价。所有命令只使用 Python 标准库。

## 项目结构

- `speech_batch/generator.py`: 固定种子事件生成器与坏样本注入。
- `speech_batch/validation.py`: 逐事件校验；坏事件不会中断其他批窗。
- `speech_batch/scheduler.py`: 合批、容量切分、成本决策、守恒校验、局部/全量对照。
- `speech_batch/storage.py`: SQLite 规范化表、批次/候选/决策持久化与回查。
- `speech_batch/reference.py`: 独立重算批次指标的参考实现。
- `speech_batch/cli.py`: `run`、`query`、`compare`、`verify` 入口。
- `tests/`: 标准库 `unittest` 验收用例。

## 输入

每条事件包含：

```json
{
  "job_id": "J0001",
  "arrival_time": 3,
  "audio_duration": 2.5,
  "target_text_length": 18,
  "priority": 6
}
```

- `arrival_time`: 非负逻辑时刻。
- `audio_duration`: 非负音频时长。
- `target_text_length`: 非负目标文本长度，随事件保留并参与批次追溯。
- `priority`: 非负；数值越大优先级越高。
- `job_id`: 提交标识。

可用 `--events-file path.json` 读取外部数组，或以 `--inject-bad-samples` 注入负时长、负到达时刻、超过理论上限的样本。配置可从 `--config` 指定的 JSON 文件读取，命令行显式参数优先；`sample_config.json` 是完整示例。

## 核算口径

批窗 `w` 的起止为：

```text
window_start = (w - 1) * window_length
window_end   = w * window_length
origin_window = floor(arrival_time / window_length) + 1
```

每个批窗中，待处理作业按原始到达时刻、`job_id` 排序；累积自上一批窗的顺延作业保留原始到达时刻。候选批成员数超过 `capacity` 时按到达顺序切块，后续块在同批窗内安排，并给出 `CAPACITY_SHORTAGE` 原因。

对成员数为 `n` 的批次：

```text
occupied_duration  = max(audio_duration)       # 批次占用时长
effective_duration = sum(audio_duration)       # 有效时长
fill_duration      = n * occupied_duration     # 填充时长
hole_duration      = fill_duration - effective_duration
hole_rate          = hole_duration / fill_duration
fill_cost          = fill_duration * cost_unit_price
```

其中 `n <= capacity`。批内短作业会被拉到最长音频的占用时长，空洞和填充成本因此可逐批追溯。

每个成员的填充成本分摊：

```text
cost_allocation = occupied_duration * cost_unit_price
hole_allocation = (occupied_duration - audio_duration) * cost_unit_price
fill_contribution = audio_duration / fill_duration
```

同一批成员的各 `cost_allocation` 之和等于该批 `fill_cost`。

### 超成本决策

若候选批 `fill_cost > cost_limit`，系统按以下保留顺序重排：

```text
priority 降序
fill_contribution 降序
原始到达时刻升序
job_id 升序
event_seq 升序
```

然后依次尝试放入已有子批（选择加入后成本最低且仍不超限的子批）；若无法放入：

1. 若已有子批中存在更高优先级成员，该作业顺延到下一批窗，原因 `PRIORITY_EVICTION`。
2. 否则，若子批数量未达到 `max_split_children`，拆出一个新子批。
3. 否则顺延到下一批窗，原因 `COST_OVERFLOW_DEFERRED`。

所有已落盘子批在落盘前再次断言 `fill_cost <= cost_limit`。顺延作业保留 `original_arrival_time` 和 `origin_window_no`；最终安排后，决策中的 `target_window_no` 指向实际安排窗口。若排空窗口结束仍有待处理作业，则以 `WINDOW_CLOSED` 拒收，目标窗口指向已关闭的下一批窗。

候选批中会输出每个作业的 `fill_contribution`、优先级和 `retention_rank`，顺延历史也会记录当时的贡献、排名、成本上限和父候选编号，因此拆批/顺延决策可复算。

## 守恒校验

`batches` 与 `cost_ledger` 汇总每批有效时长、填充时长、空洞率、填充成本和成员分摊。`conservation` 同时检查：

- 每个候选批：父候选成本与最终子批成本之和。
- 每个批窗：该窗全部候选成本与该窗实际批次成本之和。

差异超过 `cost_tolerance` 时状态为 `MISMATCH`，`details` 中列出具体子批、成员成本分摊、被顺延成员及父/子占用时长。拆批改变最长音频会导致成本变化，这是预期可诊断差异，不代表账目丢失。

## 局部重算与全量对照

`compare` 从 SQLite 读取原事件流和原配置，构造新配置后：

- `window_length`、`capacity`、单价、排空窗口数或最大拆分子批数变化：所有批窗都受影响，执行全量重算。
- `cost_limit` 变化：定位首个受影响批窗，沿用其前的批窗；从该窗起重算，因为顺延作业会传递到后续批窗。
- 仅容差变化或配置完全一致：直接沿用全部原批窗。

局部结果会和同配置下的全量重算逐批比较，批签名覆盖批编号、父批、成员顺序、占用/有效/填充/空洞/空洞率/成本与决策。输出：

```json
{
  "status": "CONSISTENT",
  "first_mismatch_window_no": null,
  "reused_window_numbers": [1],
  "recomputed_window_numbers": [2, 3, 4],
  "message": "逐批一致"
}
```

若不一致，`status` 为 `MISMATCH`，并给出首个不一致批窗及双方签名。

## SQLite 回查

数据库包含 `runs`、`candidates`、`batches`、`batch_members`、`jobs`、`decisions`、`validation_errors`、`conservation_checks` 表，同时保存当次完整结果快照。

```bash
./batchctl query --job-id J0016
./batchctl query --window 3
./batchctl query --job-id BAD0049
./batchctl query --run-id <RUN_ID> --job-id J0016
```

按提交标识回查会返回：

- 原始作业字段、最终决策、原因和目标批窗。
- 目标批次及其全部成员成本分摊。
- 顺延历史与校验错误。

按批窗编号回查会返回该窗候选、最终批次、相关决策、成员成本分摊和守恒检查。查询内容直接来自持久化记录，与当次 `run` 输出一致。

## 业务错误码

配置级致命错误会输出 JSON 并以退出码 `2` 结束，不抛出 traceback：

- `E_WINDOW_LENGTH_ZERO` / `E_WINDOW_LENGTH_NEGATIVE`
- `E_CAPACITY_ZERO`
- `E_COST_UNIT_PRICE_NEGATIVE`
- `E_COST_LIMIT_NEGATIVE`

事件级错误逐条输出到 `validation_errors`，其余事件和批窗继续处理：

- `E_NEGATIVE_ARRIVAL_TIME` / `E_NEGATIVE_DURATION`
- `E_NEGATIVE_TEXT_LENGTH` / `E_NEGATIVE_PRIORITY`
- `E_DUPLICATE_JOB_ID` / `E_MISSING_FIELD` / `E_INVALID_NUMBER`
- `E_COST_LIMIT_BELOW_THEORETICAL_COST`（该单条音频的最低理论成本超过上限）

每条事件错误都包含 `job_id`、`event_seq`、`field`、`value` 和错误信息。

## 验收覆盖

测试覆盖：

- 固定种子可重复性与短长混排空洞核算。
- 成本恰好等于上限、略超上限拆批、子批成本约束。
- 优先级逆序、四类顺延/拒收原因。
- 坏样本注入后其余批窗继续运行。
- 拆分前后守恒差异定位。
- 局部/全量重算逐批一致与首个不一致批窗报告。
- SQLite 按作业/批窗回查与运行输出一致。
- 独立参考核算器复核。

