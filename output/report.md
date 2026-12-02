# 朗读上传平台链路质量归因报告

本报告由离线归因内核基于固定种子输入、事件序号排序和同一处理结果生成。

## 1. 运行元信息

- 结果标识：`RESULT-5d994b990e18`
- 内核版本：`1.0.0`
- 固定种子：`20261203`
- 拓扑版本：`GSB-TOPO-20261203-v1`
- 拓扑文件 SHA256：`92c8b5b934d481d5924a08e3608e782d6c0688a405c129e307fe36ec387faa33`
- 滑动窗口：`window_ms=4000`，健康阈值 `< 0.75`，最短暂化区间 `1000ms`
- 归因权重：重叠时长 `0.6`，丢弃比例 `0.4`
- 快照标识：`SS-8f4bbd4c786c`

## 2. 拓扑装载与校验

- 有效节点：9；有效链路段：16；拒绝记录：0
- 必需角色齐备：`{'forward_proxy': True, 'job_queue': True, 'reverse_proxy': True}`

| 节点标识 | 角色 | 地址 | 端口 |
| --- | --- | --- | --- |
| forward-proxy-a | forward_proxy | 10.20.1.10 | 8080 |
| job-queue-primary | job_queue | 10.20.3.30 | 6379 |
| reverse-proxy-a | reverse_proxy | 10.20.2.20 | 8443 |
| teacher-T01 | teacher | 10.20.0.11 | 40013 |
| teacher-T02 | teacher | 10.20.0.12 | 40026 |
| teacher-T03 | teacher | 10.20.0.13 | 40039 |
| teacher-T04 | teacher | 10.20.0.14 | 40052 |
| teacher-T05 | teacher | 10.20.0.15 | 40065 |
| teacher-T06 | teacher | 10.20.0.16 | 40078 |

- 本次装载没有被拒绝的节点或链路段。

## 3. 请求到链路段序列映射

| 请求 | 教师端 | 上行序列（客户端→队列） | 下行序列（队列→客户端） |
| --- | --- | --- | --- |
| REQ-0001 | T01 | e-up-T01-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T01 |
| REQ-0002 | T02 | e-up-T02-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T02 |
| REQ-0003 | T03 | e-up-T03-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T03 |
| REQ-0004 | T04 | e-up-T04-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T04 |
| REQ-0005 | T05 | e-up-T05-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T05 |
| REQ-0006 | T06 | e-up-T06-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T06 |
| REQ-0007 | T01 | e-up-T01-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T01 |
| REQ-0008 | T02 | e-up-T02-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T02 |
| REQ-0009 | T03 | e-up-T03-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T03 |
| REQ-0010 | T04 | e-up-T04-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T04 |
| REQ-0011 | T05 | e-up-T05-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T05 |
| REQ-0012 | T06 | e-up-T06-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T06 |
| REQ-0013 | T01 | e-up-T01-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T01 |
| REQ-0014 | T02 | e-up-T02-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T02 |
| REQ-0015 | T03 | e-up-T03-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T03 |
| REQ-0016 | T04 | e-up-T04-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T04 |
| REQ-0017 | T05 | e-up-T05-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T05 |
| REQ-0018 | T06 | e-up-T06-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T06 |
| REQ-0019 | T01 | e-up-T01-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T01 |
| REQ-0020 | T02 | e-up-T02-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T02 |
| REQ-0021 | T03 | e-up-T03-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T03 |
| REQ-0022 | T04 | e-up-T04-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T04 |
| REQ-0023 | T05 | e-up-T05-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T05 |
| REQ-0024 | T06 | e-up-T06-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T06 |
| REQ-0025 | T01 | e-up-T01-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T01 |
| REQ-0026 | T02 | e-up-T02-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T02 |
| REQ-0027 | T03 | e-up-T03-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T03 |
| REQ-0028 | T04 | e-up-T04-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T04 |
| REQ-0029 | T05 | e-up-T05-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T05 |
| REQ-0030 | T06 | e-up-T06-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T06 |
| REQ-0031 | T01 | e-up-T01-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T01 |
| REQ-0032 | T02 | e-up-T02-fp → e-up-fp-rp → e-up-rp-q | e-down-q-rp → e-down-rp-fp → e-down-fp-T02 |

## 4. 健康劣化区间

| 链路段 | 方向 | 区间ID | 逻辑时刻(ms) | 时长(ms) | 平均健康 |
| --- | --- | --- | --- | --- | --- |
| e-down-fp-T01 | downlink | - | - | - | 无 |
| e-down-fp-T02 | downlink | - | - | - | 无 |
| e-down-fp-T03 | downlink | - | - | - | 无 |
| e-down-fp-T04 | downlink | - | - | - | 无 |
| e-down-fp-T05 | downlink | - | - | - | 无 |
| e-down-fp-T06 | downlink | - | - | - | 无 |
| e-down-q-rp | downlink | - | - | - | 无 |
| e-down-rp-fp | downlink | DEG-e-down-rp-fp-01 | 33000–47000 | 14000 | 0.570365 |
| e-up-T01-fp | uplink | - | - | - | 无 |
| e-up-T02-fp | uplink | - | - | - | 无 |
| e-up-T03-fp | uplink | - | - | - | 无 |
| e-up-T04-fp | uplink | - | - | - | 无 |
| e-up-T05-fp | uplink | - | - | - | 无 |
| e-up-T06-fp | uplink | - | - | - | 无 |
| e-up-fp-rp | uplink | DEG-e-up-fp-rp-01 | 10000–24000 | 14000 | 0.528569 |
| e-up-rp-q | uplink | DEG-e-up-rp-q-01 | 60000–68000 | 8000 | 0.680593 |

## 5. 逐请求双向分段核算总览

| 请求 | 教师 | 状态 | 上行ms | 下行ms | 双向总ms | 丢弃字节 | 归因状态 | 主因段 | 方向 | 得分 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| REQ-0001 | T01 | completed | 485 | 35 | 520 | 7661 | unattributed | 未归因/不适用 | - | 0.0 |
| REQ-0002 | T02 | completed | 835 | 27 | 862 | 18117 | unattributed | 未归因/不适用 | - | 0.0 |
| REQ-0003 | T03 | completed | 649 | 41 | 690 | 24182 | unattributed | 未归因/不适用 | - | 0.0 |
| REQ-0004 | T04 | completed | 822 | 42 | 864 | 7055 | unattributed | 未归因/不适用 | - | 0.0 |
| REQ-0005 | T05 | setup_failed | 0 | 0 | 0 | 0 | setup_failed_not_attributed | 未归因/不适用 | - | 0.0 |
| REQ-0006 | T06 | completed | 1074 | 26 | 1100 | 278271 | attributed | e-up-fp-rp | uplink | 0.650162777 |
| REQ-0007 | T01 | completed | 2023 | 38 | 2061 | 1033601 | attributed | e-up-fp-rp | uplink | 0.658076572 |
| REQ-0008 | T02 | completed | 1557 | 33 | 1590 | 693143 | attributed | e-up-fp-rp | uplink | 0.653011909 |
| REQ-0009 | T03 | completed | 1777 | 36 | 1813 | 832075 | attributed | e-up-fp-rp | uplink | 0.654312364 |
| REQ-0010 | T04 | interrupted | 833 | 0 | 833 | 21875 | attributed | e-up-fp-rp | uplink | 0.601168415 |
| REQ-0011 | T05 | completed | 1440 | 42 | 1482 | 13489 | attributed | e-up-fp-rp | uplink | 0.424452727 |
| REQ-0012 | T06 | completed | 757 | 37 | 794 | 11261 | unattributed | 未归因/不适用 | - | 0.0 |
| REQ-0013 | T01 | completed | 1441 | 38 | 1479 | 22611 | unattributed | 未归因/不适用 | - | 0.0 |
| REQ-0014 | T02 | completed | 604 | 42 | 646 | 4372 | unattributed | 未归因/不适用 | - | 0.0 |
| REQ-0015 | T03 | completed | 1438 | 43 | 1481 | 28777 | attributed | e-down-rp-fp | downlink | 0.20297581 |
| REQ-0016 | T04 | interrupted | 1122 | 246 | 1368 | 8592 | attributed | e-down-rp-fp | downlink | 0.64238806 |
| REQ-0017 | T05 | completed | 844 | 397 | 1241 | 22842 | attributed | e-down-rp-fp | downlink | 0.634155598 |
| REQ-0018 | T06 | completed | 605 | 469 | 1074 | 13962 | attributed | e-down-rp-fp | downlink | 0.647802198 |
| REQ-0019 | T01 | completed | 884 | 417 | 1301 | 7083 | attributed | e-down-rp-fp | downlink | 0.647042641 |
| REQ-0020 | T02 | completed | 1579 | 412 | 1991 | 22607 | attributed | e-down-rp-fp | downlink | 0.600723764 |
| REQ-0021 | T03 | completed | 756 | 30 | 786 | 18841 | attributed | e-down-rp-fp | downlink | 0.60109589 |
| REQ-0022 | T04 | completed | 859 | 31 | 890 | 11741 | unattributed | 未归因/不适用 | - | 0.0 |
| REQ-0023 | T05 | completed | 787 | 32 | 819 | 13476 | unattributed | 未归因/不适用 | - | 0.0 |
| REQ-0024 | T06 | completed | 808 | 34 | 842 | 4475 | unattributed | 未归因/不适用 | - | 0.0 |
| REQ-0025 | T01 | completed | 533 | 38 | 571 | 8997 | unattributed | 未归因/不适用 | - | 0.0 |
| REQ-0026 | T02 | completed | 1083 | 31 | 1114 | 12425 | unattributed | 未归因/不适用 | - | 0.0 |
| REQ-0027 | T03 | completed | 1524 | 25 | 1549 | 332266 | unattributed | 未归因/不适用 | - | 0.0 |
| REQ-0028 | T04 | interrupted | 979 | 0 | 979 | 340596 | attributed | e-up-rp-q | uplink | 0.628766368 |
| REQ-0029 | T05 | completed | 1882 | 40 | 1922 | 568435 | attributed | e-up-rp-q | uplink | 0.629524003 |
| REQ-0030 | T06 | completed | 1669 | 21 | 1690 | 224246 | attributed | e-up-rp-q | uplink | 0.6124999 |
| REQ-0031 | T01 | completed | 936 | 32 | 968 | 18491 | attributed | e-up-rp-q | uplink | 0.600439596 |
| REQ-0032 | T02 | completed | 836 | 46 | 882 | 24089 | unattributed | 未归因/不适用 | - | 0.0 |

不变量校验：`all_segment_sums_match=True`；每个正常请求的双向总时延等于其全部链路段分段时延之和。

## 6. 瓶颈段排序与方向归因

### REQ-0006 → `e-up-fp-rp` (uplink)

| 排名 | 链路段 | 方向 | 端到端重叠ms | 段内重叠ms | 丢弃字节 | 丢弃比例 | 加权得分 | 劣化区间 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | e-up-fp-rp | uplink | 1100 | 653 | 272961 | 0.125407 | 0.650163 | DEG-e-up-fp-rp-01 |

### REQ-0007 → `e-up-fp-rp` (uplink)

| 排名 | 链路段 | 方向 | 端到端重叠ms | 段内重叠ms | 丢弃字节 | 丢弃比例 | 加权得分 | 劣化区间 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | e-up-fp-rp | uplink | 2061 | 865 | 1012643 | 0.145191 | 0.658077 | DEG-e-up-fp-rp-01 |

### REQ-0008 → `e-up-fp-rp` (uplink)

| 排名 | 链路段 | 方向 | 端到端重叠ms | 段内重叠ms | 丢弃字节 | 丢弃比例 | 加权得分 | 劣化区间 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | e-up-fp-rp | uplink | 1590 | 653 | 684287 | 0.132530 | 0.653012 | DEG-e-up-fp-rp-01 |

### REQ-0009 → `e-up-fp-rp` (uplink)

| 排名 | 链路段 | 方向 | 端到端重叠ms | 段内重叠ms | 丢弃字节 | 丢弃比例 | 加权得分 | 劣化区间 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | e-up-fp-rp | uplink | 1813 | 775 | 803864 | 0.135781 | 0.654312 | DEG-e-up-fp-rp-01 |

### REQ-0010 → `e-up-fp-rp` (uplink)

| 排名 | 链路段 | 方向 | 端到端重叠ms | 段内重叠ms | 丢弃字节 | 丢弃比例 | 加权得分 | 劣化区间 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | e-up-fp-rp | uplink | 833 | 395 | 15619 | 0.002921 | 0.601168 | DEG-e-up-fp-rp-01 |

### REQ-0011 → `e-up-fp-rp` (uplink)

| 排名 | 链路段 | 方向 | 端到端重叠ms | 段内重叠ms | 丢弃字节 | 丢弃比例 | 加权得分 | 劣化区间 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | e-up-fp-rp | uplink | 1048 | 301 | 2717 | 0.000403 | 0.424453 | DEG-e-up-fp-rp-01 |

### REQ-0015 → `e-down-rp-fp` (downlink)

| 排名 | 链路段 | 方向 | 端到端重叠ms | 段内重叠ms | 丢弃字节 | 丢弃比例 | 加权得分 | 劣化区间 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | e-down-rp-fp | downlink | 500 | 13 | 3 | 0.001025 | 0.202976 | DEG-e-down-rp-fp-01 |

### REQ-0016 → `e-down-rp-fp` (downlink)

| 排名 | 链路段 | 方向 | 端到端重叠ms | 段内重叠ms | 丢弃字节 | 丢弃比例 | 加权得分 | 劣化区间 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | e-down-rp-fp | downlink | 1368 | 231 | 142 | 0.105970 | 0.642388 | DEG-e-down-rp-fp-01 |

### REQ-0017 → `e-down-rp-fp` (downlink)

| 排名 | 链路段 | 方向 | 端到端重叠ms | 段内重叠ms | 丢弃字节 | 丢弃比例 | 加权得分 | 劣化区间 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | e-down-rp-fp | downlink | 1241 | 381 | 90 | 0.085389 | 0.634156 | DEG-e-down-rp-fp-01 |

### REQ-0018 → `e-down-rp-fp` (downlink)

| 排名 | 链路段 | 方向 | 端到端重叠ms | 段内重叠ms | 丢弃字节 | 丢弃比例 | 加权得分 | 劣化区间 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | e-down-rp-fp | downlink | 1074 | 439 | 87 | 0.119505 | 0.647802 | DEG-e-down-rp-fp-01 |

### REQ-0019 → `e-down-rp-fp` (downlink)

| 排名 | 链路段 | 方向 | 端到端重叠ms | 段内重叠ms | 丢弃字节 | 丢弃比例 | 加权得分 | 劣化区间 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | e-down-rp-fp | downlink | 1301 | 388 | 171 | 0.117607 | 0.647043 | DEG-e-down-rp-fp-01 |

### REQ-0020 → `e-down-rp-fp` (downlink)

| 排名 | 链路段 | 方向 | 端到端重叠ms | 段内重叠ms | 丢弃字节 | 丢弃比例 | 加权得分 | 劣化区间 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | e-down-rp-fp | downlink | 1991 | 381 | 3 | 0.001809 | 0.600724 | DEG-e-down-rp-fp-01 |

### REQ-0021 → `e-down-rp-fp` (downlink)

| 排名 | 链路段 | 方向 | 端到端重叠ms | 段内重叠ms | 丢弃字节 | 丢弃比例 | 加权得分 | 劣化区间 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | e-down-rp-fp | downlink | 786 | 10 | 10 | 0.002740 | 0.601096 | DEG-e-down-rp-fp-01 |

### REQ-0028 → `e-up-rp-q` (uplink)

| 排名 | 链路段 | 方向 | 端到端重叠ms | 段内重叠ms | 丢弃字节 | 丢弃比例 | 加权得分 | 劣化区间 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | e-up-rp-q | uplink | 979 | 389 | 330263 | 0.071916 | 0.628766 | DEG-e-up-rp-q-01 |

### REQ-0029 → `e-up-rp-q` (uplink)

| 排名 | 链路段 | 方向 | 端到端重叠ms | 段内重叠ms | 丢弃字节 | 丢弃比例 | 加权得分 | 劣化区间 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | e-up-rp-q | uplink | 1922 | 952 | 549013 | 0.073810 | 0.629524 | DEG-e-up-rp-q-01 |

### REQ-0030 → `e-up-rp-q` (uplink)

| 排名 | 链路段 | 方向 | 端到端重叠ms | 段内重叠ms | 丢弃字节 | 丢弃比例 | 加权得分 | 劣化区间 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | e-up-rp-q | uplink | 1690 | 874 | 196142 | 0.031250 | 0.612500 | DEG-e-up-rp-q-01 |

### REQ-0031 → `e-up-rp-q` (uplink)

| 排名 | 链路段 | 方向 | 端到端重叠ms | 段内重叠ms | 丢弃字节 | 丢弃比例 | 加权得分 | 劣化区间 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | e-up-rp-q | uplink | 968 | 372 | 4749 | 0.001099 | 0.600440 | DEG-e-up-rp-q-01 |

## 7. 连接中断与局部重建比对

| 请求 | 结果状态 | 中断时刻ms | 中断段 | 阶段 | 事件 |
| --- | --- | --- | --- | --- | --- |
| REQ-0005 | setup_failed | 9938 | e-up-T05-fp | connection_setup | EVT-0005-031 |
| REQ-0010 | interrupted | 22148 | e-up-fp-rp | forwarding | EVT-0010-031 |
| REQ-0016 | interrupted | 35510 | e-down-rp-fp | forwarding | EVT-0016-031 |
| REQ-0028 | interrupted | 61815 | e-up-rp-q | forwarding | EVT-0028-031 |

- 受影响请求：REQ-0005, REQ-0010, REQ-0016, REQ-0028
- 快照重建请求：REQ-0005, REQ-0010, REQ-0016, REQ-0028
- 建连失败单独列出：REQ-0005
- 其余请求沿用原结果：28 个
- 局部重建 vs 全量重算：`matched=True`，比对请求 32 个、链路段 186 个、差异 0 条。

## 8. 快照版本与历史保留策略

- 逐请求链路段快照采用整文件原子替换，最新指针为 `output/snapshots/segment_snapshot.json`。
- 每次运行另存不可变快照：`output/snapshots/runs/<snapshot_id>.json`。
- 快照记录 `topology_version` 与 `topology_file_sha256`；恢复时若与当前拓扑不一致，内核拒绝混用并写出 `output/version_conflict.json`。
- 历史归因记录追加写入 `output/attribution_history.jsonl`，不覆盖既有结论。
- 中断请求在中断前一刻的逐段状态保存在快照 `requests.<id>.pre_interruption_state`，重建后仍可追溯。

## 9. 诊断视图用法

```bash
python run_attribution.py query --output-dir output --request REQ-0005
python run_attribution.py query --output-dir output --edge e-up-fp-rp --format json
python run_attribution.py history --output-dir output --request REQ-0005
```

查询视图直接读取 `output/analysis_result.json`，因此其中的分段、丢弃、劣化区间和主因方向与本报告完全一致。
