一场跨区远程会议在双讲频繁、网络抖动突增的时段出现声音断续，散会后画面延迟又已累积到数秒，参会者反映听不清也说不上卡顿发生在哪一发言段。会议系统技术员手上有这场会议按固定种子生成的音视频包到达时刻序列、网络抖动与丢包记录、带起止时刻的双讲发言事件时间线，以及本轮允许的初始缓冲水位、追赶速率上限与回声消除处理时延配置，但还没有工具能判断各时段缓冲水位该抬到多高、何时该用加速播放把延迟追回来，也说不清某一次断续是水位不足还是追赶过头造成。技术员需要一套本地可反复运行的水位与追赶决策内核，产出逐时段水位决策、追赶速率曲线、欠载卡顿与累积延迟账目，并在双讲区间核对回声消除与画面同步仍然对齐。

任务环境与准备：
在 WSL Ubuntu 上准备 Python 3 运行环境，并安装 NumPy 与 matplotlib 用于水位与倍率曲线绘图。
工作目录从零创建，运行入口读取配置与固定种子参数，输出水位决策表、追赶速率曲线、欠载与延迟账目、双讲同步告警清单、曲线图片与带版本号快照。

业务要求：
1. 按到达间隔序列统计各时段的网络抖动与丢包，逐时段估算维持连续播放所需的最小缓冲水位，抖动按到达间隔偏离名义发包间隔的绝对值做分段加权统计，抖动突增段的最小水位须随突增幅度抬升，并输出各时段的最小水位与抖动、丢包统计明细。
2. 结合双讲发言事件与回声消除处理时延，确定各时段的缓冲水位上下限与目标水位：双讲区间的下限须不低于回声消除处理时延所要求的最小时长，上限受累积延迟允许阈值约束，若某时段下限超过上限则标记该时段为不可满足并说明冲突来源，不得自行放宽任一侧约束。
3. 在水位偏离目标时生成追赶播放速率曲线，追赶速率限制在配置上限内且整段累计变速量受约束，使追赶后音调偏移落在给定容差内；提速仅以有理数倍率表达并以整数采样步进实现，输出逐时段倍率与由倍率换算的音调偏移估计。
4. 重放到达序列核算欠载卡顿次数与累积播放延迟，逐次欠载须归因到当时水位不足、追赶速率过高或丢包超限中的一项，欠载明细与累积延迟账目须与水位决策表和速率曲线逐时段对得上。
5. 在双讲区间内核对追赶播放下的回声消除与画面同步：按双讲事件时间线与加速倍数重算音画相对偏移，偏移超容差的时段列入同步告警清单，并给出由变速引起的偏移增量。
6. 提供确定性会议场景生成器，以固定种子生成含双讲重叠、抖动突增与丢包的包到达序列、发言事件与网络记录，同一组参数重复生成内容完全一致，并输出场景摘要供决策与核验复用。
7. 将逐时段水位决策、追赶速率曲线与双讲区间按统一时间轴绘制成图并落盘为图片文件，图中须能定位某一发言时段对应的水位偏离与倍率，供技术员判断调整是否带来可感知延迟。
8. 每轮决策结果与卡顿延迟账目保存为带版本号的快照，新一轮调整后须能与上一版快照对比同一双讲时段的水位、欠载次数与累积延迟变化，水位决策改动而发言事件未变的时段须能被识别出来。

验收：
以固定种子到达序列与发言事件核验水位不跌破连续播放最小水位、追赶倍率不超上限且音调偏移在容差内，并核对欠载归因与双讲同步告警一致。

---

## 实现与运行

本目录已实现一个本地可反复运行的确定性内核。运行环境为 Python 3 + NumPy +
matplotlib：

```bash
python3 -m pip install -r requirements.txt
python3 run.py
```

指定种子或配置：

```bash
python3 run.py --seed 20261203 --config config/default.json
python3 -m streamguard --seed 20261203
```

运行测试：

```bash
python3 -m unittest discover -v
```

默认输出位于 `artifacts/latest/`，带版本号的不可变快照位于
`artifacts/snapshots/vNNNN.json`。每次运行会自动读取上一版快照，并将当前双讲区间
的水位、欠载次数、末态累积延迟和同步告警与上一版逐项对比。

## 决策口径

- 抖动：对同一时段内相邻接收包的到达间隔，计算
  `abs(到达间隔 - 名义发包间隔)`。只在序号连续的接收包之间取样，避免把丢包缺口
  重复计入抖动；丢包由 `loss_rate`、`max_loss_run` 单独统计。段内采用递增线性
  权重的加权平均值，并另外输出 P95。
- 连续播放最小水位：
  `base + jitter_factor * weighted_jitter + loss_guard`，其中
  `loss_guard = max(2, max_consecutive_losses) * nominal_audio_interval +
  loss_rate_guard * loss_rate`。抖动幅度提高时，该时段最小水位单调抬升。
- 水位上下限：
  `lower = max(minimum_buffer, aec_required)`；双讲时
  `aec_required = aec_delay + aec_margin`。
  `upper = max(0, max_cumulative_delay - cumulative_delay_at_slot_start)`。
  可行时 `target = clip(lower + target_headroom, lower, upper)`。
  若 `lower > upper`，该时段标记为 `infeasible`，说明网络最小水位、AEC 下限和
  延迟预算的冲突来源；此时保持 `target = lower`，不放宽任一侧约束。
- 追赶倍率：有效上限取 `min(max_speedup_rate, 2^(pitch_tolerance/1200))`。
  倍率以 `rate_num / rate_den` 表达，并按
  `source_samples = (accumulator + chunk_samples * rate_num) // rate_den`
  做整数采样步进。累计计划/实际变速时间均不得超过配置上限。
- 重放账目：水位低于 `lower` 时进入欠载/重新缓冲。每次欠载只归入
  `packet_loss_exceeded`、`catchup_rate_too_high`、`insufficient_buffer` 之一，
  优先级按该顺序。每个时段满足
  `end_delay = start_delay + stall - catchup`，并与倍率曲线、欠载清单逐时段对应。
- 双讲同步：对每个双讲事件从事件起点重算音画偏移。每个时段的偏移增量由
  `(rate - 1) * overlap_duration * (1 - video_speedup_follow_ratio)` 得到；
  偏移超过 `av_sync_tolerance_ms`，或水位下限不满足 AEC 要求时，写入
  `sync_warnings.csv`，并记录变速引起的增量。

## 产物

| 文件 | 内容 |
| --- | --- |
| `scenario.json` / `packets.csv` | 固定种子包到达、抖动/丢包标记、发言与双讲事件 |
| `scenario_summary.json` | 场景摘要、事件签名和场景指纹 |
| `network_stats.csv` | 音视频逐时段加权抖动、P95、丢包率、最大连续丢包 |
| `decision_table.csv` | 最小/下/上/目标水位、AEC 约束、状态、冲突原因、倍率与音调偏移 |
| `rate_curve.csv` | 有理倍率、整数步进实际倍率、计划/实际变速累计量 |
| `latency_ledger.csv` | 起止水位、停播、追赶、累积延迟积分和逐时段欠载数 |
| `underruns.csv` | 逐次欠载时刻、单一归因、触发时水位/倍率/丢包情况 |
| `sync_checks.csv` / `sync_warnings.csv` | 双讲区全部同步复核与超容差告警 |
| `validation.json` | 确定性、约束、倍率、账目和同步告警一致性验收结果 |
| `comparison.json` / `comparison.csv` | 与上一版快照的双讲区间及水位决策变化 |
| `decision_changes.json` / `decision_changes.csv` | 发言事件未变但水位决策改变的时段 |
| `timeline.png` | 水位、倍率、累积延迟、欠载与双讲区间统一时间轴 |
| `artifacts/snapshots/vNNNN.json` | 不可变、带版本号的决策与账目快照 |

`timeline.png` 上半部分同时绘制最小、下界、目标、上界和实际观测最低水位；中部
绘制计划/实际倍率、倍率上限与音调偏移；下半部分绘制累积延迟、末态水位、延迟
预算和三类欠载标记。所有子图共享时间轴，双讲与发言事件以底色和事件编号标注。

## 验收语义

- `target_buffer_ms >= minimum_buffer_ms` 对所有时段成立；不可满足时段仍保持
  `target = lower`。
- `rate_num/rate_den <= effective_max_rate`，且
  `abs(1200 * log2(rate)) <= pitch_tolerance_cents`。
- 欠载原因只能是三类之一；`latency_ledger.csv` 的逐时段欠载计数之和等于
  `underruns.csv` 行数。
- 每个时段的延迟账目按 `start_delay + stall - catchup` 精确积分。
- `sync_warnings.csv` 与每个双讲时段重算后的超容差/AEC 冲突结果完全一致。
- 同一组配置和种子重复生成 `scenario.json` 内容完全一致；快照版本号递增，
  决策内容保持确定性。
