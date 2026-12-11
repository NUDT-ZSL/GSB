# GSB 天窗进度流接入内核

本仓库实现一个常驻 C++17 流式内核，用于消费首尾相接、无统一分帧头的变电所检修进度报文。内核在任意字节分块下维护当前有效作业段、车站区间预算占用和可回读审计证据。

## 构建与运行

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j
ctest --test-dir build --output-on-failure

# 处理一个本地报文流，输出业务快照与性能字段
./build/gsb_stream --audit-dir ./audit input.xml > snapshot.json

# 跨班回读同一轮留存结论
./build/gsb_stream --readback ./audit

# 查看保留的撤销/拒绝历史
./build/gsb_stream --evidence ./audit
```

`gsb_stream` 默认为 64 KiB 读取块。可用 `--chunk-size 1` 或 `--chunk-pattern 1,7,65536,1024` 验证分块不变性。`--no-audit` 只用于诊断性能，正式运行应保留审计目录。

## 报文语法

报文为可拼接的 XML 风格文档。最小合法形态：

```xml
<?xml version="1.0" encoding="GB18030"?>
<progress document-id="doc-1">
  <station name="东站">
    <interval id="I-1">
      <work-section id="S-1"
                    station="东站"
                    interval="I-1"
                    start="2026-12-11T01:00:00+08:00"
                    end="2026-12-11T02:00:00+08:00"
                    status="planned"
                    budget="12"/>
    </interval>
  </station>
  <cancel id="S-1"/>
  <correction id="S-1" start="01:30" end="02:30"/>
</progress>
```

- 多份文档可直接首尾相接；有 XML 声明时以下一份声明为新文档边界，无声明时以顶层根元素闭合为边界。
- 作业段可由属性或同名子元素提供字段，例如 `<id>...</id>`、`<station>...</station>`、`<start>...</start>`。
- 作业段位于 `<station>`/`<interval>` 内时继承最近一层车站名和区间标识；段内嵌套子节点也可覆盖。
- 完整字段、别名和长度字段规则见 [docs/protocol.md](docs/protocol.md)。

## 关键语义

- **字符集**：每个 XML 值按实际完整字节判定。严格 UTF-8 可解且有非 ASCII 字节时按 UTF-8；否则按 GB18030 严格解码。声明为 GB18030 但值实际是 UTF-8 时仍接纳，并在 `recovered_charset_values` 中计数。任何无法无替换解码的值只拒绝所属片段。
- **撤销墓碑**：撤销一旦成功即终止该作业段。撤销之后到达的更正或再次上报都不会复活它。
- **故障隔离**：长度字段不符、字符集错误、结构未闭合等只拒绝对应片段；同文档其它已闭合可接纳作业段继续生效。
- **确定偏移**：`offset`/`relative_offset` 是从当前文档起点到被拒片段起点的字节数；`fault_offset` 指向更精确的故障字节。UTF-8 BOM 计入文档字节。
- **区间预算**：同一 `(station, interval)` 下所有当前有效作业段的 `budget` 求和。撤销或更正时即时增减。
- **非完整片段**：只有完整闭合且校验通过的片段才进入有效集合。流结束或新文档边界出现时，未闭合片段以 `structure_unclosed` 交出。

## 拒绝类别

快照中的 `category` 与 `category_zh` 同时给出：

| `category` | 中文 | 含义 |
| --- | --- | --- |
| `charset_mismatch` | 字符集不符 | 值在 UTF-8 与 GB18030 下均不合法 |
| `broken_continuation` | 续接序列断裂 | 多字节序列缺失或续接字节错误 |
| `length_mismatch` | 长度字段与实际字节不符 | 声明长度与片段载荷/完整字节均不符 |
| `structure_unclosed` | 结构未闭合 | 流或文档边界处仍有未闭合业务片段 |
| `cancel_target_missing` | 撤销指向不存在作业段 | 撤销或更正找不到目标标识 |

## 审计留存

审计目录包含：

- `events-*.jsonl`：撤销、拒绝、撤销后更正等必要历史，按 8 MiB 分段；超过 256 MiB 时从最早分段淘汰。
- `final-snapshot.json`：与在线输出业务字段一致的最终快照，包含每个有效段的 `basis`、当前区间预算和拒绝结果；作为受保护证据不会被淘汰。

当前有效段的依据由 `final-snapshot.json` 中的 `basis`、文档序号与完整字段支撑；已撤销段的依据保留在 `events-*.jsonl` 的撤销记录中。若当前有效证据本身已超过留存上限，则优先保证证据，不再保留可选历史。

## 性能与内存设计

- 解析器只保留未闭合词法单元、当前嵌套栈、有效集合和拒绝列表，不缓存整份文档。
- XML 值在完整闭合后解码，断面落在多字节序列中部不会产生替换字符。
- 最终 JSON 从内部集合直接流式输出，不构造整集合副本。
- 审计采用顺序分段文件，受保护证据在结束时逐条写出，不在内存重复保存 JSON。

本机 Release 构建的参考测量（含默认审计）：

| 负载 | 输入 | 有效段 | 峰值 RSS | 吞吐 |
| --- | ---: | ---: | ---: | ---: |
| 单文档 | 5.4 MiB | 49,900 | 约 11 MiB | 约 29 MiB/s |
| 三倍密度 | 17 MiB | 149,701 | 约 21 MiB | 约 29 MiB/s |
| 高密度 | 33 MiB | 299,403 | 约 37 MiB | 约 24 MiB/s |
| 百万段压力点 | 109 MiB | 998,010 | 约 116 MiB | 约 21 MiB/s |

复现生成器：

```bash
./build/gsb_gen --docs 1 --sections 300000 > /tmp/stream.xml
/usr/bin/time -v ./build/gsb_stream --audit-dir /tmp/audit /tmp/stream.xml > /tmp/out.json
```

## 测试覆盖

`ctest` 中的自测覆盖：任意块长与单字节块、GB18030/UTF-8 混排、真实 GB18030 字节、BOM、跨块注释、嵌套车站区间、撤销后更正、长度异常局部拒绝、缺失撤销目标、空流、缺闭合标记和文档级重同步。
