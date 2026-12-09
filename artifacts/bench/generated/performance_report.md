# 吞吐与峰值常驻内存观测记录

所有配置在独立子进程运行；峰值 RSS 取 Linux `ru_maxrss` 与 `/proc/self/status` `VmHWM` 的较大值（MB）。
`byte_calls` 表示外部逐字节调用 `feed_byte`，内部按 `coalesce_bytes` 聚合；`byte_iterable` 是等价字节源快路径。
验收口径为 100 MB 批次上 `byte_calls_coalesced_64k` / `whole_64k_blocks` ≥ 0.70，且逐字节路径峰值 RSS ≤ 128 MB。

| 批次 | 模式 | 内部窗口 | 外部块 | 字节数 | 文档数 | 事件数 | 耗时(s) | 吞吐(MB/s) | 吞吐比 | 峰值RSS(MB) | 裁决 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| large_100mib_generated | whole_64k_blocks | 65536 | 65536 | 104857996 | 132750 | 4490524 | 23.4603 | 4.4696 | 1.000 | 23.477 | closed |
| large_100mib_generated | byte_calls_coalesced_64k | 65536 | 1 | 104857996 | 132750 | 4490524 | 32.3298 | 3.2434 | 0.726 | 23.551 | closed |

## 验收判定

- 100 MB 字节数：104857996（≥100,000,000：True）
- 文档数：132750（≥5,000：True）
- 严格逐字节调用吞吐比：0.7257（阈值 0.70：True）
- 字节源快路径吞吐比：0.7257
- 逐字节路径峰值 RSS：23.551 MB（上限 128 MB：True）
- 总判定：通过
