# 山地救援离线回传诊断台

本工程用于在多雨后蜂窝链路失效、临时隧道经多级中继回传的场景中，
逐请求还原离线资料分片的匹配、封装、分片、链路事件、重传和失败原因，
并把可回溯明细写入 SQLite。另提供本机 tkinter 只读诊断视图。

项目只使用 Python 3 标准库，不访问网络、不启动外部服务。当前环境已验证
Python 3.14 与 tkinter 8.6；若系统解释器缺少 tkinter，可安装 `python3-tk`。

## 快速启动

```bash
# 1) 生成固定种子工程与解析真值
python3 app.py generate --seed 20261205

# 2) 装载、LPM/冲突裁决、分片与链路仿真、写入 SQLite、独立核对
python3 app.py run

# 3) 打开只读诊断视图
python3 app.py gui

# 4) 查询账目
python3 app.py accounting --terminal T-R02 --material 影像 \
  --from-us 1000 --to-us 2000

# 5) 单独重跑独立验收核对
python3 verify.py
```

`python3 app.py` 不带参数时等价于 `python3 app.py run`。
`main.py` 是同一入口的兼容别名。

## 样本与解析真值

- `data/rescue_tunnel_engineering.json`：固定种子 20261205 生成的工程。
- `data/parser_truth.json`：生成器同步输出的解析真值，包括归一化地址、
  策略前缀、逐请求的参考最长前缀匹配结果、冲突中继与预期运行期诊断。
- 生成器 `rescue_tunnel/sample_generator.py` 不导入生产装载器、匹配器或
  仿真器；真值使用独立的 `ipaddress` 逻辑计算。相同种子输出逐字节一致。

样本覆盖：

| 场景 | 请求/对象 | 预期 |
| --- | --- | --- |
| 良性普通回传 | `Q-NORMAL-01`、`Q-NORMAL-02` | 成功，后者拆 2 片 |
| 等长 `/52` 前缀 | `Q-NORMAL-01` | RED 优先级 90 胜过 BLUE 70 |
| 等长 `/56` 前缀 | `Q-EQUAL-01/02` | 按优先级与策略序号裁定 RED |
| 更长前缀 | `Q-SPEC-01/02` | BLUE `/64` 胜过 `/52` |
| 黑洞前缀 | `Q-BLACKHOLE-01` | 命中但无下一跳，归入前缀无匹配 |
| 真无匹配 | `Q-NOMATCH-01` | `PREFIX_NO_MATCH` |
| 封装互斥 | `R-C1` | RED/GRE 对 BLUE/双层，请求拒绝 |
| 分片超限 | `Q-FRAG-01` | 需 7 片，策略上限 4 |
| 瞬断重传 | `Q-RETRY-01` | 重传 2 次，上限 1，失败并建议绕行 |
| 持续降级 | `Q-DEGRADE-01` | 超时，建议避降级链路绕行 |
| 装载隔离 | `T-MAL/T-BAD/T-INV` | `E_LOAD`，不进入运行期 |

## 输入约定

工程文件主要字段：

```json
{
  "seed": 20261205,
  "time_unit": "microsecond",
  "teams": [{"code": "RED", "name": "红队", "priority": 90}],
  "terminals": [{"terminal_id": "T-R01", "ipv6": "...", "team": "RED"}],
  "topology": {
    "dispatch_center": {"node_id": "DC", "ipv6": "..."},
    "gateways": [{"gateway_id": "GW-R1", "ipv6": "...", "team": "RED"}],
    "relays": [{"relay_id": "R-A1", "team": "RED"}],
    "links": [{"link_id": "L-1", "from": "GW-R1", "to": "R-A1",
               "base_latency_us": 80, "bytes_per_us": 500}]
  },
  "policies": [{
    "policy_id": "P-RED-EDGE",
    "team": "RED",
    "sequence": 10,
    "prefix": "2001:db8:1000::/52",
    "ingress_gateway_id": "GW-R1",
    "path_relays": ["R-A1", "R-A2"],
    "encapsulation": "gre",
    "mtu_bytes": 1400,
    "max_fragments_per_request": 4,
    "max_retries": 2,
    "retry_backoff_us": 400,
    "encap_us_per_fragment": 40,
    "request_timeout_us": 20000,
    "effective_scope": {"from_us": 0, "to_us": 1000000},
    "route_state": "route"
  }],
  "requests": [{
    "request_id": "Q-1",
    "terminal_id": "T-R01",
    "material_type": "影像",
    "destination": "2001:db8:1000::a1",
    "payload_bytes": 2600,
    "requested_at_us": 1000
  }],
  "link_events": [{
    "event_id": "EV-1",
    "link_id": "L-E1-E2",
    "type": "degrade|outage|recover",
    "at_us": 10200,
    "duration_us": 500,
    "latency_multiplier": 60,
    "reason": "..."
  }]
}
```

封装开销固定映射：原生转发 `0` 字节、GRE 类 `24` 字节、双层封装
`48` 字节、拒绝转发不进入传输。最大分片载荷为
`max(0, mtu_bytes - 封装开销)`。

## 裁决规则

### 装载期 `E_LOAD`

装载器对 IPv6 地址/前缀做以下归一：

1. 展开压缩写法为 8 段 16 位十六进制；
2. 按显式前缀长度清除主机位；
3. 输出原文、展开地址、规范前缀与规范前缀长度。

以下情况输出 `code=E_LOAD`、终端标识和字段路径：

- 终端/网关地址非法、终端或实体标识重复；
- 策略引用不存在的网关、中继或拓扑链路；
- 链路事件引用不存在的链路，或逻辑时刻相对文件顺序回退（非单调）；
- 请求引用不存在终端、目的地址或载荷/时刻非法。

受错误影响的终端进入 `excluded_terminals`，其请求不会出现在运行期表、
诊断统计或账目里。装载错误只写入 `load_errors` 和隔离清单，不混入五类
运行期原因。

### 最长前缀匹配

在请求逻辑时刻生效的有效策略中，按目的地址做最长前缀匹配：

1. 只保留命中前缀，记录全部候选；
2. 最长前缀长度相同者形成等长候选集；
3. 救援队优先级数值高者胜；
4. 优先级相同则策略序号数值小者胜；
5. 仍相同则策略标识字典序升序唯一裁定。

SQLite 的 `match_candidates` 保存每条请求的全部候选、排名、是否等长、
是否胜出；`requests` 保存命中前缀原文、归一形式、长度、下一跳和可读
裁决依据。

### 封装冲突

对每个中继节点收集引用它的策略。不同救援队、不同封装方式、生效时间
区间有重叠时判为互斥冲突。冲突记录包含：

- 中继节点；
- 两条策略来源（策略、队伍、优先级、序号、封装、来源前缀）；
- 两条策略各自生效范围及交集；
- 冲突标识。

路径经过冲突中继的请求直接拒绝，诊断 `POLICY_ENCAPSULATION_CONFLICT`，
不会静默采用优先级更高的某一条策略。

### 分片与运行期

- 载荷不超过最大分片载荷时单片发送；否则均衡拆成
  `ceil(载荷/最大载荷)` 片。
- 分片数超过 `max_fragments_per_request` 时拒绝，
  诊断 `FRAGMENT_OVER_CAPACITY`，并保留计划片数与每片载荷。
- 请求按逻辑时刻排序，同一入口网关串行处理，因此可产生“排队等待”。
- 逐跳传输时延为
  `(链路基础时延 + ceil(分片字节/链路吞吐)) * 降级倍数`，整数微秒。
- 若传输区间与瞬断区间相交，重传在瞬断恢复后再加退避继续；
  等待计入“重传等待”。
- 重传次数超过策略上限时失败，`RETRY_LIMIT`，记录最后失败跳/链路/原因。
- 降级导致累计时延超过请求超时，`SUSTAINED_DEGRADATION`，标记超时。
- 冲突、降级或瞬断失败会按拓扑图避开冲突节点/故障链路，给出
  最短基础时延绕行路径和依据。

## 诊断类别

| 类别 | 含义 |
| --- | --- |
| `PREFIX_NO_MATCH` | 无前缀命中，或命中显式黑洞前缀但无下一跳 |
| `FRAGMENT_OVER_CAPACITY` | 封装后容量不足或拆分片数超策略上限 |
| `POLICY_ENCAPSULATION_CONFLICT` | 路径中继存在跨队互斥封装规则 |
| `RETRY_LIMIT` | 瞬断触发重传次数超限 |
| `SUSTAINED_DEGRADATION` | 链路持续降级导致请求超时 |

## SQLite 回溯与账目

主要表：

- `terminals`、`load_errors`：归一化终端和装载期隔离。
- `policies`、`link_events`、`link_intervals`：有效策略与事件的归一区间。
- `requests`：逐请求主记录、匹配结果、封装、分片、状态与四类时延。
- `match_candidates`：候选前缀全集与等长/胜出标记。
- `request_hops`：逐片、逐跳、逐次尝试的传输与瞬断等待。
- `request_fragments`：每片载荷与成功/失败状态。
- `conflicts`、`request_conflicts`：冲突定义及请求关联来源。
- `accounting_summary`：终端 + 资料类型汇总账目。

汇总字段：

- 成功分片数 = 成功 `request_fragments` 的行数与载荷之和；
- 传输字节 = 成功分片载荷之和；
- 重传次数 = 请求重传计数的合计；
- 失败率 = 非成功请求数 / 请求数；
- 平均时延 = 全部请求总时延之和 / 请求数（拒绝请求按 0 微秒计入）。

`audit_accounting` 会从 `requests`、`request_hops`、`request_fragments`
逐条重算总时延、传输字节、成功分片、重传次数和分组汇总。任何偏差会
输出 `status=mismatch` 及导致偏差的 `bad_request_ids`。样本全量勾稽通过。

按终端、资料类型、时间区间查询：

```bash
python3 app.py accounting --terminal T-R02 --material 影像 \
  --from-us 1000 --to-us 2000
```

## tkinter 诊断视图

```bash
python3 app.py gui
```

界面为只读展示：

- 左侧终端列表，显示参与裁决或 `E_LOAD` 隔离状态；
- 逐请求列表可按诊断原因和是否超时过滤；
- 详情展示候选前缀全集、等长裁决依据、封装开销/最大载荷、分片计划、
  冲突两条来源、四类时延与逐跳明细、诊断结论、最后失败跳和绕行建议；
- “账目汇总”页可按终端、资料类型、起止微秒查询并显示勾稽状态。

## 输出文件

`python3 app.py run` 生成：

- `artifacts/rescue_tunnel.sqlite3`
- `artifacts/summary.json`
- `artifacts/load_errors.json`
- `artifacts/excluded_terminals.json`
- `artifacts/conflicts.json`
- `artifacts/requests.json`
- `artifacts/accounting.json`
- `artifacts/accounting_audit.json`
- `artifacts/verification_report.json`

## 验收与测试

```bash
python3 -m unittest discover -s tests -v
python3 verify.py
```

独立核对器不导入生产匹配器/仿真器，重新完成 IPv6 归一、LPM 与等长候选、
冲突来源、黑洞/无匹配诊断、逐跳事件重放、四类时延还原和账目勾稽。
当前固定样本核对结果：`status=ok`，324 项检查全部通过。

## 目录

```text
app.py                           本机入口
main.py                          兼容入口
verify.py                        独立验收核对器
rescue_tunnel/
  ipv6.py                        地址/前缀归一
  model.py                       领域模型与诊断常量
  sample_generator.py            固定种子样本与解析真值
  loader.py                      装载校验与 E_LOAD 隔离
  matcher.py                     LPM、等长裁决、封装冲突
  engine.py                      分片、链路事件、重传、诊断、绕行
  storage.py                     SQLite、账目查询与勾稽
  reporting.py                   JSON 报告导出
  gui.py                         tkinter 只读诊断视图
  cli.py                         命令行
tests/test_system.py             业务与验收回归
data/                            固定样本与解析真值
artifacts/                       运行产物
```
