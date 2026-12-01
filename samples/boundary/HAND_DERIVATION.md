# 人工边界样本与手工推导对照

所有时间为整数逻辑时刻，区间一律半开 `[start, end)`：**恰好在边界时刻完成合法**（`finish <= boundary`），
边界关闭后 1 个 tick 才完成即越界。传输 tick 公式：`recv_ticks = ceil(size / link_rate)`；
耗电 = `recv_ticks × battery_drain_per_tick`；站点累计存储 = 台账 `storage_used` + 已排包 `staging_need` 之和，
必须 `<= storage_capacity`；同一转码单元内区间不得重叠。

运行核对：

```bash
python3 cli.py boundary            # 运行全部样本并与 expected.json 逐项比对
python3 -m unittest discover -s tests -v
```

## b01_storage_exact —— 存储恰好耗尽 + 存储触发回退

窗口 `EV1=[0,30)`、速率 10；终端电量 100、耗电 1/tick。
站点 `E1` 容量 100、台账已用 60（剩余 40，路由优先级 1）；`E2` 容量 100、已用 0（优先级 2）。

| 包 | size | 传输tick | 截止 | 排序序 | 手工推导 |
| --- | --- | --- | --- | --- | --- |
| P1 | 40 | 4 | 50 | 1（截止最早） | 首选 E1：存储 60+40=**100 恰好等于上限**；接收 `[0,4)`；转码 5 tick `[4,9)` ≤50 → 排 E1 |
| P2 | 30 | 3 | 60 | 2 | 首选 E1 动态存储 100+30=130>100（**突破 30**，触发 `storage_overflow`）→ 回退 E2：接收 `[4,7)`（链路串行游标=4），转码 `[7,10)` → 排 E2，生成 FB 回退记录 |
| P3 | 50 | 5 | 70 | 3 | E1 台账剩余仅 40<50（静态即不可选）；E2 累计 30+50=80≤100：接收 `[7,12)`，转码 `[12,16)` → 排 E2 |

手工账目：E1 = 1 包、累计存储 100/100（剩余 0）、转码工时 5；E2 = 2 包、累计存储 80/100（剩余 20）、
转码工时 3+4=7；事件链路合计接收 4+3+5=12≤30。无超限、无重复排程，回退 1 次（P2：E1→E2，`storage_overflow`）。

## b02_window_edge —— 窗口恰好关闭于完成前一瞬

唯一站点 E1（容量 1000）；窗口 `EV1=[100,106)`（长 6）、速率 10。

- `P_OVER` size=70 → `ceil(70/10)=7` tick，最早接收完成 `100+7=107 = window_end+1`
  （窗口在排程完成前 1 tick 关闭）→ 链路窗口放不下；编解码/存储/电量均满足，
  故首要原因 **WINDOW_EXPIRED**，候选阻断码 `link_window_too_short`（证据 `would_finish_at=107`）。
- `P_EXACT` size=60 → 6 tick，接收 `[100,106)`，**恰在关闭时刻 106 完成**（半开区间合法）；
  转码 4 tick `[106,110)` ≤ 截止 200 → 排 E1。

排序时 P_OVER 截止 150 更早先尝试且不产生占用；P_EXACT 随后使用同一窗口从 100 开始。
手工结论：1 成功（recv_end=106）、1 窗口过期；E1 账目 1 包、存储 60、转码工时 4。

## b03_partial_capability —— 站点只具备部分能力

同一基站 BS1 后有两站：`E_PARTIAL` 路由优先级 1（首选），可收 HEIC/JPEG，
但转码规则只有 `HEIC|10bit → JPEG|8bit`，采样精度台账仅 `[8,10]`；
`E_FULL` 优先级 2，具备 `HEIC|12bit → JPEG|8bit`，精度 `[8,12]`，2 个转码单元。

- `P_NEED` 声明 `HEIC 12bit → JPEG 8bit`：E_PARTIAL 上转换元组不匹配
  （`codec_conversion_unsupported`）且源精度 12 不在其精度表（`sample_precision_unsupported`），
  即“能收格式但做不了规定转换”的部分能力站；E_FULL 全部子检查通过 → 排 E_FULL：
  接收 `[0,4)`（size40/rate10），转码 `[4,14)`（10 tick）≤ 截止 200。
- `P_NOCAP` 声明 `RAW 14bit → JPEG 8bit`：两站 `ingest_codecs` 均不含 RAW、
  转码规则也无该转换 → 没有任何可达站点具备能力 → 首要原因 **CAPABILITY_MISSING**，
  两站候选均带 `codec_ingest_unsupported` / `codec_conversion_unsupported` 证据。

手工结论：P_NEED 匹配 E_FULL（不是首选 E_PARTIAL）；P_NOCAP 能力缺失；
E_PARTIAL 排程包数 0、账目保持 0/500；E_FULL 1 包、存储 40、工时 10。

## b04_deadline_edge —— 转码恰好截止 / 差 1 tick

窗口 `EV1=[0,10)`、速率 10；E1 单转码单元、服务时段 `[0,1000]`。
两包 size=10 → 传输均 1 tick，接收 `[0,1)`。

- `P_LATE` 转码工时 10、截止 10：空资源理论最早完成 `1+10=11 > 10`（差 1 tick）
  → 静态判定 `deadline_unreachable` → **WINDOW_EXPIRED**（截止不可达）。
- `P_OK` 转码工时 9、截止 10：转码 `[1,10)`，**恰在截止时刻完成**（`deadline_slack=0`）→ 排 E1。

P_LATE 截止/优先级排序在前，尝试失败不提交占用，因此 P_OK 仍能从单元空闲态开始。

## b05_battery_exact —— 终端电量累计边界（附加）

T1 电量预算 5、`battery_drain_per_tick=1`；窗口宽裕（`[0,100)`、速率 10）。

- `P_A` size40 → 4 tick → 耗电 4 ≤ 5：接收 `[0,4)`、转码 `[4,9)` → 排程，终端累计耗电 4。
- `P_B` size20 → 2 tick → 单包口径耗电 2 ≤ 5（静态可行），但同终端累计 `4+2=6 > 5`
  → 动态 `battery_cumulative_exhausted`，唯一站点放置失败 → 归为 **CAPACITY_INSUFFICIENT**
  （电量是终端侧容量约束；三类原因中并入“容量不足”，细粒度码保留）。

已提交终端账目 `battery_used=4 ≤ 5`；E1 仅 1 包、存储 40、工时 5。

## 不变量核对（每个样本都由 verify 独立回放）

- 每个包至多出现一次排程（无重复排程）；
- 事件链路接收区间按序不重叠、不越窗、时长符合 `ceil(size/rate)`；
- 站点 `storage_used(基线) + Σ staging_need ≤ capacity`，且账目字段与已排包累加完全一致；
- 转码按 `(站点, 单元)` 分组区间不重叠、开始 ≥ 接收完成、结束 ≤ 截止、落在服务时段内；
- 每个已排包用 `evaluate_candidate` 重算仍全部可行（匹配站点确实满足声明需求）；
- 回退记录的触发码、首选/选中站点窗口与最终排程一致；
- 未匹配包的首要原因与 `expected.json` 手工推导一致，`all_reasons` 包含首要类，且附运维说明。
