# 高校实验室采集链路确定性队列推演

仅依赖 Python 3 标准库，沿 **仪器 → 采集网关 → 汇聚节点 → 归档端** 路径，
按逻辑时隙做整数队列推演，回答四个监控盲区：

- 积压先在哪个节点、哪个逻辑时刻形成；
- 哪些仪器在离线切换窗口内丢数、缺口区间多长；
- 改接备用网关后能否在承接上界内消化、何时消解积压；
- 恢复后哪些缺口可补传、策略变更后增量重算是否与全量重算一致。

## 环境

- Linux / WSL Ubuntu，Python 3.10+（开发环境为 Python 3.14）；
- 零第三方依赖，不执行 `pip install`。

## 快速开始

```bash
# 1. 固定种子生成台账、上报序列、健康分与维护故障事件
python3 main.py generate --input-dir data

# 2. 全量推演（入口接受输入目录与策略声明文件路径）
python3 main.py run --input-dir data --policy data/policy.json --output-dir out/run

# 3. 策略参数变更：增量重算并与全量重算逐节点逐仪器逐时隙比对
python3 main.py incremental --input-dir data --policy data/policy.json --output-dir out/inc

# 4. 内置 unittest 验收套件（24 个用例）
python3 main.py selftest
```

`run` 在守恒校验失败时返回非零退出码；`incremental` 在增量与全量结果出现
任一差异时返回非零退出码，并在报告中给出首个差异节点、仪器与时隙。

## 项目结构

```
labflow/
  model.py        数据模型、原因码、策略声明（含参数 tweak）
  queueing.py     确定性整数 FIFO 队列（缓冲上限、健康分折算、溢出拒绝）
  validation.py   台账/序列校验，错误带对象标识与逻辑时刻，不中断其余推演
  backup.py       备用网关承接上界贪心指派与承接结果汇总
  engine.py       两级队列主推演、路由表、丢失明细、drain 排空与守恒基础数据
  attribution.py  滑动窗口劣化识别与三类成因唯一归因
  gaps.py         逐仪器缺口区间合并与缺失报文清单
  actions.py      补传/改接动作建议与稳定排序
  retransmit.py   恢复时刻补传结算（时间窗 + 网关余量 + 原因码）
  conservation.py 仪器级/网关级/节点入口守恒校验
  incremental.py  受影响范围识别、增量重算与全量基准比对
  pipeline.py     端到端编排
  generator.py    固定种子场景生成（覆盖突增、能力下降、回压、离线、溢出）
  reporting.py    JSON 报告落盘
  io_utils.py     输入目录与策略文件读写
  cli.py          命令行入口
tests/            unittest 套件
main.py           入口脚本
```

## 策略声明

`policy.json` 字段：

- `switch_window`：故障切换窗口时隙数，窗口内报文按漏报处理；
- `retransmit_window`：恢复后允许补传的时间窗；
- `surge_ratio` / `health_floor` / `health_window` / `baseline_window`：
  突增与劣化判定阈值及滑动窗口长度；
- `overrides`：按网关覆盖 `takeover_rate`、`buffer_cap`、`service_rate`；
- `tweaks`：增量重算的参数变更声明列表，例如
  `{"param": "takeover_rate", "gateway_id": "GWB1", "value": 30}`。

## 输出报告

| 文件 | 内容 |
| --- | --- |
| `validation_errors.json` | 不一致台账错误清单（含对象标识、逻辑时刻、错误码） |
| `node_accounts.json` | 每个网关/汇聚节点逐时隙到达、服务、拒绝、占用、时延与积压片段，含首个积压节点 |
| `instrument_accounts.json` | 逐仪器应到/成功/丢失序列与原因码 |
| `loss_ledger.json` | 每条丢失明细（仪器、节点、时隙、数量、原因、事件） |
| `degradation_and_attribution.json` | 劣化区间与每个积压起点的唯一归因节点、候选成因标签 |
| `gap_report.json` | 逐仪器缺口区间起止、期望上报次数与缺失报文数 |
| `takeover_report.json` | 备用网关到达速率、占用、积压消解时刻与超限仪器 |
| `retransmit_report.json` | 可补传/不可补传缺口清单及原因码 |
| `action_plan.json` | 带触发条件、目标网关、预期收敛量的动作建议序列 |
| `conservation_report.json` | 仪器级/网关级/节点入口三级守恒校验 |
| `incremental_diff_report.json` | 受影响范围、首个差异定位、增量与全量守恒结果 |
| `summary.json` | 关键指标汇总 |

## 关键业务规则

- **整数队列**：缓冲占用、服务量、拒绝量全部为整数；同一时隙先按健康分
  折算有效速率，再按仪器标识升序确定性接纳，缓冲不足即拒绝。
- **积压归因**：优先级为下游回压 → 处理能力下降 → 上报突增；冷启动与
  历史基线不足的时隙标记为 `CAPACITY_LIMIT`，避免误报。
- **承接指派**：仪器按重要度、窗口需求、标识稳定排序，备用网关按标识
  升序逐个尝试，同一仪器全局只指派一次；速率上界与缓冲上限分别校验。
- **补传结算**：恢复时刻先校验补传时间窗，再依次检查主用、备用网关
  余量，返回 `OK` / `WINDOW_EXPIRED` / `NO_CAPACITY_MARGIN`。
- **守恒**：仪器级 `应到 = 成功 + 缺口`；网关入口 `到达 = 服务 + 拒绝`
  （drain 时隙保证缓冲最终排空）；节点逐时隙
  `到达 = 服务 + 拒绝 + 占用增量`。

## 验收口径

`python3 main.py selftest` 以独立全量推演为基准，核对：

- 首个积压节点与时隙、三类归因标签与劣化区间；
- 逐仪器缺口区间、缺失报文数与补传原因码；
- 备用承接不突破速率上界，缓冲溢出仪器带超限起始时刻；
- 增量重算与全量重算逐网关、逐仪器、逐时隙零差异；
- 三级应到量守恒全部平衡。

