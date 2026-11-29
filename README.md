# 多版本市政校验模型驻留与显存仲裁器

本项目用于在单卡推理节点上离线核定三版市政数据质量校验/标签推断模型的
驻留方案。实现仅使用 Python 3 标准库，不依赖外部数据、网络或第三方包。

核心流程：

1. 归一化三版模型清单，校验同一共享层组的张量形状、dtype 与激活估算。
2. 按固定种子生成请求流、版本清单和可注入事件。
3. 按逻辑时刻推进，执行共享槽位命中、私有层装载、显存仲裁与数据域保底隔离。
4. 版本切换时按活跃版本引用计数回收零引用共享层组。
5. 对每条执行请求与独立的全量重装载基准比较选版和输出摘要。
6. 从分配记录复算显存曲线，并从装载/回收/切换记录独立重建驻留表。

## 快速开始

```bash
python3 --version
python3 main.py selftest
python3 main.py run --seed 20261130 --output artifacts/latest
```

默认 `run` 会生成 36 条确定性请求，运行完整调度并打印摘要。退出码：

- `0`：审计与基准核对均通过。
- `2`：命令行参数、输入文件或请求格式错误。
- `3`：模型清单业务校验失败，错误对象包含 `E_*` 错误码。
- `4`：运行时审计或基准核对失败。

## 常用命令

### 运行主流程

```bash
python3 main.py run \
  --seed 20261130 \
  --request-count 36 \
  --time-horizon 10 \
  --device-memory 12582912 \
  --shared-slots 5 \
  --output artifacts/latest
```

`--device-memory` 单位为字节。默认设备上限为 12 MiB，共享驻留槽位为 5。

### 注入版本切换与请求高峰

```bash
python3 main.py run \
  --seed 20261130 \
  --switch 4:population:v3 \
  --switch 6:transport:v2 \
  --peak 5:transport:4 \
  --peak 5:enterprise:3 \
  --output artifacts/injected
```

- `--switch TIME:DOMAIN:VERSION`：在逻辑时刻 `TIME` 切换指定数据域的活跃版本。
- `--peak TIME:DOMAIN:COUNT`：在逻辑时刻 `TIME` 注入 `COUNT` 条同数据域请求。
- 两个参数均可重复。版本切换事件先于高峰事件处理；高峰事件先于普通到达请求处理。
- 请求按 `期限等级降序 → 截止时刻升序 → 到达时刻升序 → 请求标识` 稳定排序。

也可从 JSON 文件读取事件：

```json
{
  "events": [
    {
      "event_id": "SW-001",
      "kind": "version_switch",
      "time": 4,
      "order": 10,
      "domain": "population",
      "version": "v3"
    },
    {
      "event_id": "PEAK-001",
      "kind": "request_peak",
      "time": 5,
      "order": 20,
      "domain": "transport",
      "count": 4
    }
  ]
}
```

```bash
python3 main.py run --seed 20261130 --events examples/events.json
```

### 导出固定种子样本

```bash
python3 main.py generate --seed 42 --request-count 12 --output artifacts/generated
```

输出：

- `model_manifest.json`：三版模型原始清单。
- `model_graph.json`：归一化层组依赖图。
- `requests.json`：以到达顺序编号的确定性请求流。
- `events.json`：规范化注入事件。
- `bundle_meta.json`：种子与样本计数。

相同种子、相同的请求数量和事件参数会生成逐字节一致的样本。

### 校验模型清单

```bash
python3 main.py validate --catalog artifacts/generated/model_manifest.json \
  --output artifacts/generated/graph.json
```

如果同一层组在不同版本间形状或 dtype 不一致，命令以退出码 `3` 拒绝清单，
并输出 `E_SHAPE_CONFLICT` 及首次冲突版本、两边 shape/dtype 详情。

### 使用自定义清单和请求流

```bash
python3 main.py run \
  --catalog artifacts/generated/model_manifest.json \
  --requests artifacts/generated/requests.json \
  --events artifacts/generated/events.json \
  --output artifacts/custom-run
```

### 单元测试

```bash
python3 -m unittest discover -s tests -v
```

## 报告文件

`run` 输出目录包含：

- `model_manifest.json`：输入模型清单。
- `model_graph.json`：层组参数字节、激活峰值估算、所属版本、初始引用计数、
  版本依赖边、组依赖边及校验状态。
- `requests.json`：请求标识、数据域、数据集、字段组合摘要、输入长度、
  到达时刻、期望输出长度、期限等级和截止时刻。
- `events.json`：稳定排序后的注入事件。
- `decisions.json`：每次请求尝试的选版、共享命中、共享装载、私有装载、
  可用显存、保底消耗、裁决状态和理由。
- `executions.json`：被裁决为执行请求的最终记录及输出摘要。
- `memory_curve.json`：逐逻辑时刻的起始占用、批量峰值、释放后占用、
  设备上限、越界标记、槽位占用与当刻裁决请求。
- `allocations.json`：每一次共享装载、私有装载、激活分配、回收和批量释放
  的有符号字节增量。
- `shared_lifecycle.json`：共享层组的装载/回收生命周期，用于独立重建驻留表。
- `version_switches.json`：切换前后版本、回收清单、留驻清单、槽位状态、
  引用计数对账与零引用残留检查。
- `snapshots.json`：每个事件前后的驻留表、活跃版本、显存和批次状态快照。
- `baseline.json`：独立逐请求全量重装载基准。
- `consistency_report.json`：逐请求选版和输出摘要比对；不一致时给出首个
  不一致请求两侧差异。
- `audit.json`：分配复算、峰值、驻留重建、槽位/引用计数和基准核对总审计。
- `run_report.json`：上述内容的聚合报告。

## 计算口径

### 参数字节与激活

每个层组的参数字节为：

```text
parameter_bytes = product(shape) * dtype_bytes
```

清单中的 `activation_peak_bytes` 是参考输入长度
`reference_input_length` 下的激活估算。请求激活按输入长度线性缩放并向上取整：

```text
request_activation = ceil(sum(group.activation_peak_bytes)
                          * input_length / reference_input_length)
```

### 单请求显存

请求获得执行时，其增量占用为：

```text
new_shared_group_params + private_group_params + request_activation
```

共享组参数在驻留槽位中跨逻辑时刻保留；私有参数和请求激活在逻辑时刻批次
结束后释放。

### 选版规则

候选版本首先按数据域过滤。每个版本清单提供
`deadline_priority[期限等级]`，数值越小优先级越高；同优先级按清单顺序。
调度器与基准各自实现该规则，避免核对共享同一选版路径。

### 保底与裁决

每个数据域具有 `floor_quotas`。检查高期限请求时，其他数据域尚未消耗的
保底额度会从可用显存中扣除，因此高期限请求不能挤占。
保底额度按请求的私有参数与激活占用核销；共享驻留参数全局计入显存，
由共享槽位和活跃版本引用计数统一管理。

- `EXECUTE`：资源、槽位、显存和保底检查均通过。
- `WAIT`：主要受其他数据域保底额度保护；进入下一时刻重试。
- `QUEUE`：共享槽位或当前批次显存暂时不足；进入下一时刻重试。
- `REJECT`：无适配版本、理论需求不可满足或到达截止时刻仍未获得资源。

每条非执行尝试都会重新记录裁决，最终状态取该请求的最后一条 `final` 记录。

### 版本切换与引用计数

活跃版本集合来自各数据域当前的活跃版本。共享驻留组的动态引用计数等于
活跃版本集合中引用该层组的版本数。切换事件后：

```text
动态引用计数 = 0  → 回收并释放槽位
动态引用计数 > 0  → 留驻并更新计数
```

装载发生在请求执行阶段；回收发生在版本切换阶段。审计器按生命周期记录
重放槽位，并对每个事件后的快照比较组成员、槽位和引用计数。

## 手工核算样例

`python3 main.py selftest` 使用 350 字节设备上限、`A/B` 两个数据域和三个
小版本：

- `R-A1` 期限 1 选 `m1`；
- `R-A2/R-A3` 期限 3 选 `m2`；
- `R-B1/R-B2/R-B3/R-B5` 期限 3 选 `m3`；
- `R-B4` 期限 1 选 `m2`，但截止时刻前仍无法获得资源；
- 时刻 0 三个请求分别装载共享参数 `100 + 50 + 50` 与各自
  `20` 字节私有参数、`30` 字节激活，峰值恰为 `350`；
- 时刻 1 的 `R-B3` 因 `A` 域 80 字节保底未用尽而被保护，记录
  `DOMAIN_FLOOR_PROTECTED` 并等待；
- `R-B4` 在截止时刻仍无法满足，记录 `DEADLINE_EXPIRED`；
- `A` 域从 `m1` 切到 `m2` 后，只有 `m1` 引用的 `alpha` 组归零并回收，
  与 `m3` 共用的 `core/beta` 保留。

自检输出会同时列出预期值、实际值和逐次裁决。

## 代码结构

- `main.py`：命令行入口、报告落盘。
- `residency_sim/catalog.py`：清单校验、层组归一化、依赖图。
- `residency_sim/generator.py`：固定种子样本与事件生成。
- `residency_sim/scheduler.py`：调度、仲裁、驻留、分配与快照。
- `residency_sim/baseline.py`：独立全量重装载选版和摘要基准。
- `residency_sim/audit.py`：显存复算、驻留重建、总审计。
- `residency_sim/fixtures.py`：人工可复算的小规模样例。
- `tests/`：标准库 `unittest` 测试。
