# 隧道巡检 HTTP 缓存验证内核

纯 Python 标准库（`http.server`、`http.client`、`hashlib`、`json`、
`argparse`、`email.utils`、`threading` 等）实现，可在本机离线运行。源
服务器、缓存代理、规则模拟器与巡检客户端共用同一套缓存语义代码，因此
真实代理行为与离线模拟器判定来自同一条决策链。

## 目录结构

```
tunnel_cache_lab/
├── origin_server.py        # 源服务器入口（独立运行）
├── proxy_server.py         # 缓存代理入口（独立运行）
├── cache_simulator.py      # 缓存规则模拟器入口（离线，无 socket）
├── generate_sequence.py    # 固定种子请求/响应序列生成器
├── run_cache_lab.py        # 总控：真实链路 + 模拟器 + 双跑一致性
├── selftest.py             # 关键场景断言
├── cachekernel/            # 决策内核（被入口脚本共用）
│   ├── clock.py            # 虚拟时钟，保证两次运行时间口径一致
│   ├── headers.py          # 头部解析、原序快照、脱敏摘要
│   ├── rules.py            # 可缓存性/新鲜期/年龄/决策（RFC 9111 子集）
│   ├── storage.py          # URI+Vary 缓存键、容量上限、LRU 淘汰
│   ├── origin_state.py     # 源站状态与条件请求（304/200）判定
│   ├── proxy_core.py       # 协议无关代理决策引擎
│   ├── simulator.py        # 离线重放，直连源站对照
│   ├── http_servers.py     # http.server 前端
│   ├── client.py           # http.client 巡检设备客户端
│   ├── generator.py        # 固定种子序列与资料体夹具
│   ├── evidence.py         # 脱敏证据落盘、差异告警
│   ├── audit.py            # 代理/模拟器逐请求核对、逐字节比对
│   └── runner.py           # 端到端编排
├── data/
│   ├── sequence.json       # 固定种子序列（设计日志，含期望摘要）
│   └── bodies/             # 资料体夹具（仅源站/客户端读取，不入证据）
└── output/                 # 状态与决策记录（run1、run2、双跑指纹）
```

## 运行

```bash
python3 generate_sequence.py     # 生成固定种子序列与资料体
python3 run_cache_lab.py         # 完整验证，退出码 0 表示全部通过
python3 selftest.py              # 关键场景断言
```

独立进程模式（用于手工观察真实 HTTP 行为）：

```bash
python3 origin_server.py --port 8311
python3 proxy_server.py  --origin-port 8311 --port 8312
python3 cache_simulator.py       # 离线模拟器证据
```

## 缓存语义

- **可缓存性**：解析 `Cache-Control`、`Expires`、`ETag`、`Last-Modified`、
  `Vary` 与状态码；`no-store`/`private`/`Vary: *` 不可缓存，`no-cache`
  或零新鲜期存储但每次须验证。
- **新鲜期**：`s-maxage` → `max-age` → `Expires - Date`；年龄按
  `Age + (now - stored_at)` 计算，时间来自共享虚拟时钟。
- **缓存键**：`URI` 加 `Vary` 所指请求头的有序组合，缺失的 Vary 头以空
  值参与键构造，因此不同组合互不覆盖，缺头请求也不会误取他组条目。
- **新鲜条目**直接以缓存应答并附 `Age`、`X-Cache: HIT`，保留与源响应
  一致的 `ETag`、`Last-Modified` 与原始头部顺序。
- **条件验证**：过期或须验证时优先用 `If-None-Match`，否则用
  `If-Modified-Since`；304 仅刷新元数据/新鲜期并回放缓存体，200 以新体
  与元数据整条替换。
- **LRU 淘汰**：超容量时按 `(last_used, sequence)` 选出候选顺序并淘汰，
  记录候选顺序、被淘汰键、释放与淘汰后占用字节；被淘汰键的后续请求回源。
- **上传**：`PUT` 成功后使该 URI 的全部 Vary 变体失效，后续 GET 回源。

## 命中类别

`HIT`（新鲜直答）、`REVALIDATE_HIT`（304 回放）、`REVALIDATE_MISS`
（验证得 200 整条替换）、`MISS`（未命中回源）、`BYPASS`（不可缓存或
`no-store` 绕过）、`UPLOAD_INVALIDATE`（上传失效）。

## 脱敏与可复核

- 证据中只记录头部原文与体的 SHA-256 摘要、长度，绝不写入原始资料体或
  业务真值字段；自检会扫描全部产物，确认夹具体字节不出现于证据。
- 差异告警仅含缓存键摘要、两侧体摘要与首个差异偏移量，足以定位且不泄密。
- `data/sequence.json` 作为设计生成器日志，为每个 GET 钉住期望体摘要与
  长度，用于逐字节口径对齐。

## 产物（每个 run 目录）

- `proxy_evidence.json` / `proxy_decisions.jsonl`：真实代理两份证据，
  含逐请求原序头部快照、头部事实、条件验证、淘汰记录与缓存快照。
- `simulator_evidence.json` / `simulator_decisions.jsonl`：模拟器同构证据。
- `rule_audit.json`：逐请求决策核对、淘汰核对、字节差异与生成器对齐告警。
- `eviction_report.json`：代理与模拟器淘汰记录对照。
- `statistics.json`：命中率、节省字节、回源字节、淘汰次数。
- 上层 `determinism_check.json`：两次运行全部产物的 SHA-256 指纹比对。
