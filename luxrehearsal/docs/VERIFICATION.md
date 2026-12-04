# 验证记录与手工推演锚点

本文件记录验收口径、手工推演数值与实际执行结果。所有数字对应固定种子
`20261205` 生成的 `data/input`（314 个严格递增事件、15 台终端、8 个展项）。

## 1. 执行环境与命令

```bash
cd luxrehearsal
bash scripts/setup_env.sh          # uv 安装 CPython 3.11.18 并建 .venv
./scripts/run_all.sh                # generate → evaluate → 25 个单测 → verify（146 项核对）
# 等价：
.venv/bin/python -m unittest discover -s tests -t .   # Ran 25 tests OK
.venv/bin/python scripts/verify.py                  # 146 通过 / 0 失败，ACCEPTANCE OK
```

同一套测试与验收在系统 `python3`（CPython 3.14.4，无第三方包）下同样全部通过，
且 `reports/report.json` 在 3.11 与 3.14 下逐字节一致。

## 2. 逐终端状态与原因（内嵌真值核对）

判定口径见 `docs/DESIGN.md` 第 4 节；`data/ground_truth.json#terminal_states`
由独立 oracle 从最终事件流重算，`tests/test_sample_acceptance.py` 与
`scripts/verify.py` 逐终端比对 `state/reason_code/decision_tick`，全部一致。

| 终端 | 展区/周期 | 脚本情形 | 最终状态 | 原因分类 | 判定时刻 |
| --- | --- | --- | --- | --- | --- |
| LT-A-CTRL | A / 300 | 终端目标 v7→v8，t=4050 确认（时限 4500） | confirmed | CONFIRMED_APPLIED | 4050 |
| LT-A01 | A / 600 | CH_A1→v13(r=0.60)，t=4290 确认（时限 5400） | confirmed | CONFIRMED_APPLIED | 4290 |
| LT-A02 | A / 600 | CH_A2→v09(r=1.25)，t=4700 确认 | confirmed | CONFIRMED_APPLIED | 4700 |
| LT-A03 | A / 900 | CH_A2 应提亮未回报，时限 6300 到 | propagation_failed | FAIL_CONFIRM_TIMEOUT | 6300 |
| LT-A04 | A / 1800 | 时限 9000 > 评估截止 8800，仍在窗口 | unconfirmed | PENDING_CONFIRM | 8800 |
| LT-A05 | A / 600 | t=4180 已确认；周期回报止于 t=4670，过期窗 1200 | stale | STALE_REPORT_EXPIRED | 5870 |
| LT-A06 | A / 700 | 经 CH_A2→CH_AUX-A 下游中继间接影响，t=4020 确认 | confirmed | CONFIRMED_APPLIED | 4020 |
| LT-B00 | B / 300 | 总线中继终端目标+CH_B2，无确认，时限 4500 | propagation_failed | FAIL_CONFIRM_TIMEOUT | 4500 |
| LT-B01 | B / 600 | CH_B1→v21(r=0.55)，t=4400 确认 | confirmed | CONFIRMED_APPLIED | 4400 |
| LT-B02 | B / 600 | CH_B1，t=5000 确认（时限 5400） | confirmed | CONFIRMED_APPLIED | 5000 |
| LT-B03 | B / 900 | 上游 LT-B00 失败；自身无确认 | propagation_failed | FAIL_UPSTREAM_UNCONFIRMED | 6300 |
| LT-B04 | B / 600 | CH_B2→v12(r=0.85)，t=4780 确认 | confirmed | CONFIRMED_APPLIED | 4780 |
| LT-C01 | C / 600 | CH_C1→v06(r=1.10)，t=4250 确认 | confirmed | CONFIRMED_APPLIED | 4250 |
| LT-C02 | C / 900 | CH_C2→v04(r=0.92)，t=5600 确认（时限 6300） | confirmed | CONFIRMED_APPLIED | 5600 |
| LT-LG01 | C / 600 | 目标通道 CH_LEGACY 已于 t=3000 停用 | propagation_failed | FAIL_CHANNEL_MISSING | 3600 |

四类最终状态与三层失败原因在同一样本中全部出现；`test_three_failure_layers_present`
对原因集合做了断言。最小数据集测试 `tests/test_kernel.py` 对每种状态/原因分别构造
手工场景并断言判定时刻（如超时 deadline=400、过期 onset=260+200=460、
通道缺失判定=下发 100、上游层优先于超时层）。

## 3. 展项风险等级手工推演

权重/比例模型见 `docs/DESIGN.md` 第 2、5 节。风险分 = 幅度分（≤50）+ 时长分（≤50），
阈值 70/40，超阈比 8%，满幅偏差 30%，满时长 3600 tick。实际内核与 oracle 分值逐位一致：

| 展项 | 设计 lux | 关键手工推演 | max\|d\| | 超阈样本/窗 | 风险分 | 等级 |
| --- | --- | --- | --- | --- | --- | --- |
| EX-A1 | 488.25 | t=4200 采样早于 LT-A01(4290)/LT-A02(4700) 确认，单峰 d≈+0.207；其后全正常 | 0.2029 | 1 / 600 | 42.1446 | medium |
| EX-A2 | 700.00 | LT-A03(权重0.5,r1.25) 未生效 → 稳态 d=0.5·(1/1.25−1)/1.25 口径下模型偏差 −0.10；首点叠加 LT-A02 未确认 −0.20 | 0.2011 | 12 / 7200 | 83.5190 | high |
| EX-A3 | 415.80 | LT-A04(权重0.40) 窗口内未确认 → 稳态 d≈−0.101；其余绑定已生效 | 0.1046 | 12 / 7200 | 67.4363 | medium |
| EX-B1 | 357.50 | 新档 r=0.55 全部按时确认；t=4359 采样在 B01(4400)/B02(5000) 前，d≈+0.818；t=4959 仅 B02 未生效 d≈+0.327；仅 2 点超阈 | 0.8219 | 2 / 1200 | 66.6667 | medium |
| EX-B2 | 410.80 | LT-B00(0.15)+LT-B03(0.45) 两台 CH_B2 未生效（r=0.85）→ 稳态模型偏差 +0.1139；首点叠加 LT-B04 确认前成分 | 0.1489 | 12 / 7200 | 74.8215 | high |
| EX-B3 | 350.40 | 两绑定均确认；t=4465 采样早于 B04(4780)/B02(5000)，单峰 d≈+0.37 | 0.3705 | 1 / 600 | 58.3333 | medium |
| EX-C1 | 440.00 | 唯一绑定 LT-C01 t=4250 已确认（首个采样 t=4518），仅种子噪声 | 0.0045 | 0 / 0 | 0.75 | low |
| EX-C2 | 275.04 | LT-LG01(权重0.30,r=0.40) 通道缺失保持基准 → 归因 +0.2356；LT-C02 确认前两点另有 +0.06 成分 | 0.3139 | 12 / 7200 | 100.00 | high |

等级分布：高 3（EX-A2、EX-B2、EX-C2）、中 4（EX-A1、EX-A3、EX-B1、EX-B3）、低 1（EX-C1）。
`tests/test_sample_acceptance.py` 对每个等级与分值区间/精确值做断言；
`verify.py` 对 8 个展项逐一比对 oracle 的等级、分值（1e-6）、最大偏差与持续窗。

多终端归因示例（EX-B2，末次采样）：
`LT-B01/CH_B1 w=0.20 e=0.55 r=0.55 → 0`；
`LT-B00/CH_B2 w=0.15 e=1 r=0.85 → +0.0285`；
`LT-B03/CH_B2 w=0.45 e=1 r=0.85 → +0.0854`；
`LT-B04/CH_B2 w=0.20 e=0.85 r=0.85 → 0`；合计 +0.1139，与观测末次 +0.1113 的残差 −0.0026 为噪声。

## 4. 回滚差异手工推演

回滚 15 步按依赖序执行；RB14（LT-A02/CH_A2 恢复 v08）在窗口内无回滚确认，
判定 `ROLLBACK_CONFIRM_TIMEOUT`（t=14900），其绑定保持前向新档 e=1.25；
RB15（LT-LG01/CH_LEGACY）通道停用，判定 `rollback_failed_channel_missing`（t=14100），
但其前向本就未生效、e=1，故不产生基准残留。其余 13 步均收到时限内回滚确认并恢复 e=1。

基准快照 `baseline_lux` 为无变更推演的 `baseline_lux(E)`（权重模型下全部 e=1）。
回滚后相对基准差率 = Σ w·(e−1)，仅 LT-A02 绑定非基准：

| 展项 | LT-A02 权重 | 计算 | diff_ratio | 容忍(5%) |
| --- | --- | --- | --- | --- |
| EX-A1 | 0.15 | 0.15×(1.25−1) | +0.0375 | within_tolerance（可容忍） |
| EX-A2 | 0.50 | 0.50×(1.25−1) | +0.1250 | intolerable（不可容忍） |
| 其余 6 展项 | — | 全部绑定 e=1 | 0.0000 | within_tolerance |

报告 `baseline_comparison` 与 oracle `ground_truth.rollback` 完全一致：
首个差异展项 `EX-A1`（可容忍，路径 `CH_A2 → LT-A02 → EX-A1`）；
首个不可容忍展项 `EX-A2`（路径 `CH_A2 → LT-A02(回滚超时停留 v09) → EX-A2`，
post=630.0 vs baseline=560.0）；失败步骤 `[RB14, RB15]`。

## 5. 审批与监控清单

同展区（A/B/C 全部涉及）+ 同类型 `dimming_reparam` 命中历史记录 H-01…H-06 共 6 条：
池化终端 52（确认 42、未确认 7、失败 3）→ 未确认率 10/52 = **0.1923**；
受影响展项 26、偏离 9 → 照度偏离率 **0.3462**。分区：ZONE_A 0.1364/0.1818，
ZONE_B 0.3529/0.6667（历史薄弱区），ZONE_C 0.0769/0.1667。

规则轨迹命中：R1（通道缺失 LT-LG01）、R2（高风险 3 个 ≥ 阈值 3）、
R3（不可容忍回滚差异 1 ≥ 阈值 1）为 block 级；R5/R6/R7/R8 为 conditional 级；
R4 因池化未确认率 0.1923 < 0.30 未命中（双指标共振不成立，但偏离率已偏高）；
R9 未命中。综合结论 **block（阻断）**，理由是风险面、生效链、历史基线、回滚可恢复性
多个独立信号同时越线，而非单一指标。

监控清单（内核评分与内嵌顺序一致）：

| 序 | 终端 | 监控分 | 核心入选理由 |
| --- | --- | --- | --- |
| 1 | LT-LG01 | 100.0 | 通道不存在失败；致 EX-C2 +0.2356 归因、高风险；回滚同样失败 |
| 2 | LT-B03 | 71.6 | 上游未确认失败；EX-B2 归因 +0.0854；ZONE_B 历史未确认 35.3%/偏离 66.7% |
| 3 | LT-A03 | 66.73 | 确认超时；EX-A2 归因 −0.10、高风险 |
| 4 | LT-B00 | 63.91 | 中继超时（连带 B03）；EX-B2 归因 +0.0285；ZONE_B 差历史 |
| 5 | LT-A02 | 42.23 | 前向已确认但 RB14 回滚无确认，造成 EX-A1/EX-A2 基准残留（3.75%/12.5%） |
| 6 | LT-A04 | 40.83 | 评估时仍未确认；EX-A3 归因 −0.101、中风险 |
| 7 | LT-A05 | 24.73 | 确认后状态回报过期（stale），配置虽已生效但监控盲区 |

## 6. 复现性与异常码验证

- `verify.py` 第 1 阶段：用当前生成器在两个临时目录各生成一次，9 个输入文件与
  `ground_truth.json` 两两逐字节相同，且与仓库 `data/` 内提交样本逐字节相同。
- 第 2 阶段：同一输入两次 `evaluate` 写出的报告 JSON 逐字节相同；
  交付 `reports/report.json` 由验收脚本以当前代码重新生成。
- 异常码单元测试（`tests/test_kernel.py`）覆盖：`E_IO`（目录不存在，CLI 退出 2，
  stderr 为归一 JSON）、`E_REF_TERMINAL`、`E_REF_CHANNEL`、`E_CYCLE_TOPO`、
  `E_EVENT_ORDER`（逆序事件）、`E_ROLLBACK_CYCLE`（RB1↔RB2 环）。
- 最小数据集测试还锁定风险公式手工值（0.15 偏差/3600 窗 → 75 分 high；
  0.05/600 → 16.6667 low；容忍边界 0.05 判可容忍）与两次运行 canonical JSON 相等。

## 7. 复现实验命令（可直接复核）

```bash
cd luxrehearsal
make generate
make evaluate
python scripts/query_exhibit.py EX-A2 --section chain
make test
python scripts/verify.py
```
