# 酒店高峰 SLA 与容量规划工作台

该项目回答：在当前管家/服务台坐席、技能与班次约束下，送物、清洁、维修请求在高峰窗口内有多大比例能在 SLA 等待时间内被接单；如果不足，每个班次最少增加多少人，以及缺口和到达率敏感性在哪里。

项目只使用仓库内固定种子生成的样本，不连接真实酒店系统。仿真与校验逻辑使用 Python 标准库，NumPy 仅用于分位数计算和批量结果整理。

## 快速开始

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python run.py --output outputs/latest
```

也可以安装为命令行工具：

```bash
python -m pip install -e .
hotel-capacity --output outputs/latest
```

默认输入：

- `samples/requests.jsonl`：364 条固定种子 NHPP 请求，字段为 `request_id/category/arrival_time/service_minutes/required_skill`
- `samples/shifts.json`：4 条班次，字段为 `shift_id/start/end/headcount/skills`
- `config/capacity.json`：高峰窗口、类别 SLA、技能优先级、增配上限、检验阈值与敏感性设置

重新生成同一种子样本：

```bash
python scripts/generate_sample.py
```

## 输出

每次运行写入 `--output` 指定目录：

- `capacity_ledger.json`：完整结构化容量账目，含输入指纹、拒绝清单、需求检验、仿真、解析近似、最小增配、缺口、敏感性与参考校验
- `summary.md`：运营主管可读摘要
- `wait_metrics.csv`：当前配置各类别等待均值、P50/P90/P95 与 SLA
- `analytic_metrics.csv`：仅通过指数性检验类别的 Erlang C 结果
- `staffing_recommendations.csv`：每个班次的当前人数、建议增配与建议人数
- `gap_register.csv`：类别×小时缺口排序，含超标次数、超时幅度、类别/共享坐席差、涉及班次与优先级
- `sensitivity_curve.csv`：热点类别 ±20% 到达率曲线
- `rejections.csv`：非法请求/班次原始记录及拒绝原因
- `reference_validation.json`：主仿真与独立朴素仿真的逐请求和最小坐席一致性

相同输入重跑的 `run_fingerprint` 和账目结构保持一致。敏感性倍数为 `1.0` 时直接复用主结果，确保增量重算与主结果对齐。

## 方法

1. **输入校验**：检查请求到达时间单调性、类别与技能合法性和班次技能覆盖。非法记录和覆盖空洞不会静默丢弃，全部写入拒绝/覆盖清单。
2. **需求估计与检验**：高峰窗口内直接计算每小时到达数与到达率、服务时长均值与分位数；对到达间隔和服务时长分别做拟合指数分布的 KS 检验，按要求不使用平滑或截断。
3. **主离散事件仿真**：使用事件堆和完整请求轨迹。同一时刻先释放完成事件、再接收同时到达；按类别优先级、到达时刻和 `request_id` 确定性排队；坐席按“最早班次结束，再按 agent_id”选择，释放后立即接下一等待请求。
4. **独立参考仿真**：使用独立的朴素全事件扫描，不调用主仿真事件循环。相同种子/输入下逐请求比较等待时间、分位与最小坐席；差异超过 `reference_tolerance_minutes` 会定位到类别和请求。
5. **Erlang C 交叉近似**：类别仅在到达间隔与服务时长两项检验都通过时才生成解析结果。共享容量按高峰窗口内技能可用坐席比例折算；未通过类别进入 `not_applicable`，解析结果不会替代仿真结论。
6. **最小增配**：在总增配和单班次上限内，对相关班次的所有弱组合按总增配数从 0 开始精确搜索；找到首个可行总人数后，在该总人数下选择 SLA 余量最大的分配。超出上限时输出不可达类别与原因。
7. **缺口与敏感性**：类别×小时缺口同时报告观测超标和两类方向性坐席差：技能有效坐席差与共享负载坐席差。敏感性只改变高峰窗口内热点类别到达数，服务时长保留或按确定性分层抽样复用原类别经验值（分布不变），班次表不变。

## 关键假设

- 默认不抢占正在进行的服务；`preemption.enabled=true` 时，新到高优先级请求可在所有适配坐席都忙时抢占最低优先级在服务任务，被抢占任务保留剩余服务时长。
- 坐席在班次结束后不再接新任务，但已开始任务允许完成；不建模住客放弃。
- Erlang C 假设泊松到达、指数服务、单一队列和固定容量，无法完整表示多类别共享坐席、技能约束和班次边界，因此仅作快速交叉近似。
- 覆盖率检验针对请求到达时刻的技能可用性；若高峰队列在班次结束后无任何未来技能坐席，仿真不会截断，而会把请求列入 `unresolved_requests`，SLA 按失败计。

## 测试

```bash
python -m unittest discover -s tests -v
```

测试覆盖非法记录拒绝、同刻优先级确定性、可选抢占、Erlang C 公式一致性、主/参考仿真一致性、最小增配、敏感性基准对齐、完整重跑一致性和 CLI 输出。
