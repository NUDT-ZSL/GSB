# 鱼道配置订阅分发诊断视图

核算逻辑时刻：180

断面数：7；待发通知：6；不一致：4；墓碑：5（保护 2、清理 2、延迟 1）



## 断面 S01 · 鱼道入口断面
河流：清溪河；逻辑核算时刻：180

### 版本谱系
- `S01.trigger_threshold`（声学触发阈值，单位 dB）：当前有效 v4@110，来源 v2，沿用链 1→2→4
  - v1 @10 `V101` parent=ROOT chain=[1] value={'threshold_db': 12.0, 'sensitivity': 'medium'}
  - v2 @20 `V102` parent=1 chain=[1→2] value={'threshold_db': 15.0}
  - v3 @30 `V103` parent=2 chain=[1→2→3] value={'threshold_db': 18.0, 'sensitivity': 'high'}
  - v4 @110 `V104` parent=2 chain=[1→2→4] value={'threshold_db': 16.5, 'sensitivity': 'calibrated'}
  - 墓碑 `TMB:S01.trigger_threshold:W101`：protected / LIVE_READ_REFERENCE，存活引用 2，残留引用 2

### 差异通知与适配结果
| 终端 | 配置 | 类型 | 版本差异 | 裁决依据 | 送达与适配 | 核验 |
| --- | --- | --- | --- | --- | --- | --- |
| T-S01-A | `S01.trigger_threshold` | modify | v3 → v4 | WITHDRAW_THEN_RESUBMIT_WINS | 未匹配 / - | 通知遗漏或未达 `NOTIFICATION_MISSED` |
| | | | | 依据：终端读版本 v3@30 之后同时命中撤回 W101@70 与恢复提交 V104@110；因提交逻辑时刻 110 晚于撤回时刻 70，按逻辑时刻先后裁决，最终应收到 modify 通知 至 v4，撤回被后续恢复覆盖。 | | |
| T-S01-C | `S01.trigger_threshold` | modify | v3 → v4 | WITHDRAW_THEN_RESUBMIT_WINS | delivered / failed | 终端读版本适配失败 `READ_VERSION_ADAPTATION_FAILED` |
| | | | | 依据：终端读版本 v3@30 之后同时命中撤回 W101@70 与恢复提交 V104@110；因提交逻辑时刻 110 晚于撤回时刻 70，按逻辑时刻先后裁决，最终应收到 modify 通知 至 v4，撤回被后续恢复覆盖。 | | |

### 终端订阅、读版本与生效快照
| 终端 | 订阅状态/有效期 | 读版本 | 快照生效 | 适配错误 | 诊断 |
| --- | --- | --- | --- | --- | --- |
| T-S01-A | active / exp=220 | v3 | active:3 | - | 通知遗漏或未达 `NOTIFICATION_MISSED`：已裁决应下发 modify 至 4，但送达账目没有匹配通知记录，终端仍停留在旧读版本。 |
| T-S01-B | active / exp=220 | v4 | active:4 | - | 一致：终端最终生效配置与最近一次裁决通知/谱系当前状态一致。 |
| T-S01-C | active / exp=220 | v3 | active:3 | READ_ADAPTATION_FAILED: 新阈值校准字段适配失败，读版本回退 v3 | 终端读版本适配失败 `READ_VERSION_ADAPTATION_FAILED`：目标通知已送达并被终端确认，但终端生效快照仍为旧版本或适配状态失败，属于终端读版本/配置适配失败。 |

### 墓碑保护与清理依据
- `TMB:S01.trigger_threshold:W101` @70 状态 **protected**（LIVE_READ_REFERENCE）；引用计数 2，窗口已过=True，替代完备=True
  - 保护依据：终端 T-S01-A 的存活订阅 SUB:T-S01-A:S01.trigger_threshold:SUB-S01-A 仍读取被撤回版本 v3，订阅有效期至逻辑时刻 220
  - 保护依据：终端 T-S01-C 的存活订阅 SUB:T-S01-C:S01.trigger_threshold:SUB-S01-C 仍读取被撤回版本 v3，订阅有效期至逻辑时刻 220
  - 读引用：T-S01-A 读取 v3，订阅=active，计入=True，替代 v4 `V104`
  - 读引用：T-S01-C 读取 v3，订阅=active，计入=True，替代 v4 `V104`

## 断面 S02 · 洄游通道断面
河流：清溪河；逻辑核算时刻：180

### 版本谱系
- `S02.sampling_rate`（声学采样率，单位 Hz）：当前有效 v3@85，来源 v1，沿用链 1→3
  - v1 @12 `V201` parent=ROOT chain=[1] value={'sample_rate_hz': 4}
  - v2 @22 `V202` parent=1 chain=[1→2] value={'sample_rate_hz': 8}
  - v3 @85 `V203` parent=1 chain=[1→3] value={'sample_rate_hz': 12}
  - 墓碑 `TMB:S02.sampling_rate:W201`：cleaned / CLEANED_IN_PRIOR_RUN，存活引用 0，残留引用 1

### 差异通知与适配结果
- 本断面当前存活订阅没有待下发差异通知。

### 终端订阅、读版本与生效快照
| 终端 | 订阅状态/有效期 | 读版本 | 快照生效 | 适配错误 | 诊断 |
| --- | --- | --- | --- | --- | --- |
| T-S02-A | active / exp=240 | v3 | active:3 | - | 一致：终端最终生效配置与最近一次裁决通知/谱系当前状态一致。 |
| T-S02-B | active / exp=230 | v3 | active:3 | - | 一致：终端最终生效配置与最近一次裁决通知/谱系当前状态一致。 |
| T-S02-C | expired / exp=70 | v2 | active:2 | - | 订阅已失效/退订 `SUBSCRIPTION_INACTIVE`：订阅状态为 expired，不计入当前分发一致性结论；该旧读引用由墓碑引用账目与清理安全检查跟踪。 |

### 墓碑保护与清理依据
- `TMB:S02.sampling_rate:W201` @45 状态 **cleaned**（CLEANED_IN_PRIOR_RUN）；引用计数 0，窗口已过=True，替代完备=True
  - 读引用：T-S02-C 读取 v2，订阅=expired，计入=False，替代 v3 `V203`
  - 已清理：逻辑时刻 180；引用计数已归零且保留窗口超过 40 ticks；清理扫描发现 1 个终端仍保留旧读版本引用，全部可从版本谱系取得替代配置，已随账目保留残留说明。

## 断面 S03 · 下游监测断面
河流：清溪河；逻辑核算时刻：180

### 版本谱系
- `S03.enable_flag`（采集启用标志，单位 -）：当前已撤回：W301@60，撤回目标 v1，最后已接受 v1
  - v1 @15 `V301` parent=ROOT chain=[1] value={'enabled': True, 'debounce_ms': 500}
  - 墓碑 `TMB:S03.enable_flag:W301`：delayed / ALTERNATIVE_CONFIG_MISSING，存活引用 0，残留引用 2

### 差异通知与适配结果
- 本断面当前存活订阅没有待下发差异通知。

### 终端订阅、读版本与生效快照
| 终端 | 订阅状态/有效期 | 读版本 | 快照生效 | 适配错误 | 诊断 |
| --- | --- | --- | --- | --- | --- |
| T-S03-A | expired / exp=80 | v1 | active:1 | - | 订阅已失效/退订 `SUBSCRIPTION_INACTIVE`：订阅状态为 expired，不计入当前分发一致性结论；该旧读引用由墓碑引用账目与清理安全检查跟踪。 |
| T-S03-B | unsubscribed / exp=200 | v1 | active:1 | - | 订阅已失效/退订 `SUBSCRIPTION_INACTIVE`：订阅状态为 unsubscribed，不计入当前分发一致性结论；该旧读引用由墓碑引用账目与清理安全检查跟踪。 |

### 墓碑保护与清理依据
- `TMB:S03.enable_flag:W301` @60 状态 **delayed**（ALTERNATIVE_CONFIG_MISSING）；引用计数 0，窗口已过=True，替代完备=False
  - 延迟依据：终端 T-S03-A 仍引用旧读版本 v1，但版本谱系中没有撤回后的活跃替代配置
  - 延迟依据：终端 T-S03-B 仍引用旧读版本 v1，但版本谱系中没有撤回后的活跃替代配置
  - 读引用：T-S03-A 读取 v1，订阅=expired，计入=False，无替代
  - 读引用：T-S03-B 读取 v1，订阅=unsubscribed，计入=False，无替代

## 断面 S04 · 枢纽出口断面
河流：支流-北港；逻辑核算时刻：180

### 版本谱系
- `S04.trigger_threshold`（声学触发阈值，单位 dB）：当前已撤回：W401@75，撤回目标 v3，最后已接受 v3
  - v1 @10 `V401` parent=ROOT chain=[1] value={'threshold_db': 10.0}
  - v2 @20 `V402` parent=1 chain=[1→2] value={'threshold_db': 14.0}
  - v3 @35 `V406` parent=2 chain=[1→2→3] value={'threshold_db': 19.0}
  - 拒绝 `V403`：`DUPLICATE_VERSION`；配置项 S04.trigger_threshold 的版本号 2 重复；保留规范记录 V402，本条拒绝入谱
  - 拒绝 `V404`：`PARENT_UNRESOLVABLE`；父版本 99 在配置 S04.trigger_threshold 的可解析版本序列中不存在
  - 拒绝 `V405`：`LOGICAL_TIME_REGRESSION`；版本 4 提交时刻 18 不晚于父版本 2 的 20
  - 拒绝 `V407`：`DUPLICATE_VERSION`；配置项 S04.trigger_threshold 的版本号 3 重复；保留规范记录 V406，本条拒绝入谱
  - 墓碑 `TMB:S04.trigger_threshold:W401`：protected / LIVE_READ_REFERENCE，存活引用 2，残留引用 2

### 差异通知与适配结果
| 终端 | 配置 | 类型 | 版本差异 | 裁决依据 | 送达与适配 | 核验 |
| --- | --- | --- | --- | --- | --- | --- |
| T-S04-A | `S04.trigger_threshold` | withdraw | v3 → 撤回事件 | WITHDRAW_ONLY | delivered / applied | 一致 |
| | | | | 依据：终端读版本 v3@35 之后仅出现撤回事件 W401@75，应收到撤回通知。 | | |
| T-S04-B | `S04.trigger_threshold` | withdraw | v3 → 撤回事件 | WITHDRAW_ONLY | delivered / applied | 一致 |
| | | | | 依据：终端读版本 v3@35 之后仅出现撤回事件 W401@75，应收到撤回通知。 | | |

### 终端订阅、读版本与生效快照
| 终端 | 订阅状态/有效期 | 读版本 | 快照生效 | 适配错误 | 诊断 |
| --- | --- | --- | --- | --- | --- |
| T-S04-A | active / exp=220 | v3 | withdrawn:∅ | - | 一致：终端最终生效配置与最近一次裁决通知/谱系当前状态一致。 |
| T-S04-B | active / exp=220 | v3 | withdrawn:∅ | - | 一致：终端最终生效配置与最近一次裁决通知/谱系当前状态一致。 |

### 墓碑保护与清理依据
- `TMB:S04.trigger_threshold:W401` @75 状态 **protected**（LIVE_READ_REFERENCE）；引用计数 2，窗口已过=True，替代完备=False
  - 保护依据：终端 T-S04-A 的存活订阅 SUB:T-S04-A:S04.trigger_threshold:SUB-S04-A 仍读取被撤回版本 v3，订阅有效期至逻辑时刻 220
  - 保护依据：终端 T-S04-B 的存活订阅 SUB:T-S04-B:S04.trigger_threshold:SUB-S04-B 仍读取被撤回版本 v3，订阅有效期至逻辑时刻 220
  - 读引用：T-S04-A 读取 v3，订阅=active，计入=True，无替代
  - 读引用：T-S04-B 读取 v3，订阅=active，计入=True，无替代

## 断面 S05 · 产卵场断面
河流：支流-南溪；逻辑核算时刻：180

### 版本谱系
- `S05.enable_flag`（采集启用标志，单位 -）：当前有效 v2@25，来源 v1，沿用链 1→2
  - v1 @15 `V501` parent=ROOT chain=[1] value={'enabled': True}
  - v2 @25 `V502` parent=1 chain=[1→2] value={'enabled': True, 'mode': 'active'}

### 差异通知与适配结果
| 终端 | 配置 | 类型 | 版本差异 | 裁决依据 | 送达与适配 | 核验 |
| --- | --- | --- | --- | --- | --- | --- |
| T-S05-B | `S05.enable_flag` | add | ∅（无读版本） → v2 | FIRST_SUBSCRIPTION_ADD | 未匹配 / - | 通知遗漏或未达 `NOTIFICATION_MISSED` |
| | | | | 依据：终端 T-S05-B 订阅 S05.enable_flag 于逻辑时刻 30，且无已解析读版本；谱系当前有效版本为 v2@25，按首次订阅生成新增通知。 | | |

### 终端订阅、读版本与生效快照
| 终端 | 订阅状态/有效期 | 读版本 | 快照生效 | 适配错误 | 诊断 |
| --- | --- | --- | --- | --- | --- |
| T-S05-A | active / exp=220 | v2 | active:2 | - | 一致：终端最终生效配置与最近一次裁决通知/谱系当前状态一致。 |
| T-S05-B | active / exp=220 | ∅ | absent:∅ | - | 通知遗漏或未达 `NOTIFICATION_MISSED`：已裁决应下发 add 至 2，但送达账目没有匹配通知记录，终端仍停留在旧读版本。 |

### 墓碑保护与清理依据
- 本断面没有撤回墓碑。

## 断面 S06 · 补偿放流断面
河流：主流；逻辑核算时刻：180

### 版本谱系
- `S06.trigger_threshold`（声学触发阈值，单位 dB）：当前有效 v2@20，来源 v1，沿用链 1→2
  - v1 @10 `V601` parent=ROOT chain=[1] value={'threshold_db': 11.0}
  - v2 @20 `V602` parent=1 chain=[1→2] value={'threshold_db': 13.0}
  - 拒绝 `V603`：`PARENT_UNRESOLVABLE`；父版本 99 在配置 S06.trigger_threshold 的可解析版本序列中不存在

### 差异通知与适配结果
- 本断面当前存活订阅没有待下发差异通知。

### 终端订阅、读版本与生效快照
| 终端 | 订阅状态/有效期 | 读版本 | 快照生效 | 适配错误 | 诊断 |
| --- | --- | --- | --- | --- | --- |
| T-S06-A | active / exp=230 | v2 | active:3 | - | 版本提交缺失/被拒绝 `VERSION_SUBMISSION_MISSING`：终端实际生效或最近投递目标版本 [3] 不在版本谱系中；对应提交被拒绝或缺失，属于版本提交错误，不是通知投递或终端适配问题。 |

### 墓碑保护与清理依据
- 本断面没有撤回墓碑。

## 断面 S07 · 闸下监测断面
河流：主流；逻辑核算时刻：180

### 版本谱系
- `S07.enable_flag`（采集启用标志，单位 -）：当前已撤回：W701@70，撤回目标 v1，最后已接受 v1
  - v1 @12 `V701` parent=ROOT chain=[1] value={'enabled': True}
  - 墓碑 `TMB:S07.enable_flag:W701`：cleaned / CLEANED_IN_PRIOR_RUN，存活引用 0，残留引用 0

### 差异通知与适配结果
| 终端 | 配置 | 类型 | 版本差异 | 裁决依据 | 送达与适配 | 核验 |
| --- | --- | --- | --- | --- | --- | --- |
| T-S07-A | `S07.enable_flag` | withdraw | ∅（无读版本） → 撤回事件 | SUBSCRIPTION_AFTER_WITHDRAWAL | delivered / applied | 一致 |
| | | | | 依据：终端 T-S07-A 订阅时，S07.enable_flag 已由撤回事件 W701@70 撤回；按当前谱系状态生成撤回通知。 | | |

### 终端订阅、读版本与生效快照
| 终端 | 订阅状态/有效期 | 读版本 | 快照生效 | 适配错误 | 诊断 |
| --- | --- | --- | --- | --- | --- |
| T-S07-A | active / exp=220 | ∅ | withdrawn:∅ | - | 一致：终端最终生效配置与最近一次裁决通知/谱系当前状态一致。 |

### 墓碑保护与清理依据
- `TMB:S07.enable_flag:W701` @70 状态 **cleaned**（CLEANED_IN_PRIOR_RUN）；引用计数 0，窗口已过=True，替代完备=True
  - 已清理：逻辑时刻 180；引用计数归零、订阅存续窗口已超过，且未发现任何残留旧读版本引用。
