# 集装箱闸口预约受理服务与混合压力工具

本目录使用 C11 与 POSIX socket/pthread 实现一套可本地启停的闸口预约受理服务、固定种子混合负载客户端、在线修复通道、动态观测解析和多轮验收脚本。

## 目录

- `src/gate_protocol.h/.c`：双方共用的长度前缀二进制协议、序列化、收发包和固定种子请求生成。
- `src/gate_business.h/.c`：常规预约查询与长事务排程计算的确定性业务模型。
- `src/server.c`：常驻 TCP 服务、固定 worker 线程池、连接队列、结构化日志、CPU/线程/FD 统计和 Unix 控制通道。
- `src/client.c`：多持久连接压测客户端，按固定种子生成查询/长事务混合流，逐请求写 CSV 并校验响应语义。
- `scripts/`：启停、连续对照、矩阵、CPU 采样、统计、判定、strace/GDB 取证和资源检查脚本。
- `evidence/`：实际运行产生的 CSV、CPU 轨迹、修复事件、GDB/strace 证据、指标 JSON 和汇总报告。
- `docs/`：诊断归因、在线修复和验收说明。

## 构建与工具

```bash
cd gate-yard
./scripts/build.sh
# 也可以在 PATH 中 cc 被包装脚本污染时显式使用系统编译器：
# make CC=/usr/bin/gcc
```

需要 gcc、make、libc 开发头文件和 pthread。动态取证建议安装：

```bash
sudo apt-get update
sudo apt-get install -y strace gdb linux-perf
```

若 WSL 的 `kernel.yama.ptrace_scope=1` 且不能 sudo attach，本项目的正式在线修复使用服务内置的本地 Unix 控制通道；`strace -k` 与 GDB 取证可由观测工具作为服务启动器完成。脚本也支持通过 `GATE_STRACE`、`GDB_BIN` 指定免 root 解包的工具路径。

## 线协议

每个帧以 4 字节大端长度前缀开始，长度值等于后续 24 字节固定头加 payload 长度：

```text
u32 frame_length
u32 magic = 0x47415431 ("GAT1")
u16 version = 1
u16 message_type: 1=request, 2=response
u32 request_id
u32 payload_length
u32 flags
u32 reserved
payload
```

请求 payload 为 48 字节，包含 `seq`、`op`（1=常规查询，2=长事务排程）、`route_id`、车牌码、排程种子、nonce 和 16 字节车牌字段。响应 payload 为 64 字节，原样回显 `seq/op/route_id/nonce/plate`，并返回确定性 `result_id/result_code`、服务端锁等待和处理耗时。客户端会逐请求校验这些字段，因此修复前后的在途请求不会出现错配响应。

## 本地启停

```bash
./scripts/start_server.sh --name canonical --port 18080 \
  --workers 64 --query-us 120 --long-ms 100 --long-concurrency 1
./scripts/gatectl.py run/canonical-control.sock STATUS
./scripts/stop_server.sh --name canonical
```

启动脚本写入 `run/canonical.pid`，控制套接字为 `run/canonical-control.sock`，服务日志为 `logs/canonical-server.log`。

## 单次压测与统计

```bash
./bin/gate-client --host 127.0.0.1 --port 18080 \
  --connections 32 --duration 120 --seed 20261209 \
  --long-ratio-bp 500 \
  --csv evidence/manual/client-requests.csv \
  --summary evidence/manual/client-summary.json \
  --label manual
python3 scripts/analyze_results.py \
  --csv evidence/manual/client-requests.csv \
  --summary evidence/manual/client-summary.json \
  --window-last-seconds 100 \
  --output evidence/manual/metrics.json
```

`--long-ratio-bp 500` 表示 5.00% 长事务。请求类型由 `splitmix64(seed ^ seq)` 固定生成；同一 seed 和 seq 在任何进程中产生相同请求内容。统计窗口默认取压测最后 100 秒，不丢弃慢请求。

## 在线修复与前后对照

服务默认以 `legacy-global-lock` 模式启动：所有请求共用 `g_legacy_lock`，长事务在持锁期间执行约 100 ms 确定性排程计算，常规查询因此排在长事务之后。

在线修复命令：

```bash
printf 'REPAIR\n' | python3 scripts/gatectl.py run/canonical-control.sock
```

控制线程调用 `apply_online_fix()`，以原子发布方式把后续请求切换到 `fixed-split-locks`：常规查询使用 16 个路由分片锁且临界区只有约 120 µs 短处理；长事务在固定并发槽内执行计算，不再占据常规查询锁。已在途的旧路径请求继续使用原逻辑完成，响应字段和语义不变。

正式主轮使用同一条 240 秒客户端流和同一个 CPU 采样轨迹：前 120 秒为遗留基线，第 120 秒在负载中执行修复；基线窗口为第 20–120 秒，修复后窗口为修复后第 20–120 秒（即后 100 秒）。

```bash
python3 scripts/run_continuous_campaign.py \
  --name S0-default-c32-r05 \
  --out-dir evidence/final/S0-default-c32-r05 \
  --port 18080 --control-socket "$PWD/run/canonical-control.sock" \
  --server-pid "$(cat run/canonical.pid)" \
  --connections 32 --duration 240 --repair-at-seconds 120 \
  --baseline-window-seconds 100 \
  --fixed-window-offset-seconds 20 \
  --fixed-window-seconds 100 \
  --seed 20261209 --ratio-bp 500 --evaluate
```

## 多轮矩阵与取证

```bash
EVIDENCE_ROOT="$PWD/evidence/final" ./scripts/run_matrix.sh
./scripts/collect_strace_evidence.sh evidence/diagnostic/strace-c64-r10 18085 64 1000
./scripts/gdb_sample_attach.sh "$(cat run/canonical.pid)" evidence/diagnostic/gdb-after 6 5
python3 scripts/check_resources.py --pid "$(cat run/canonical.pid)" \
  --duration 30 --output evidence/final/resource-repeat.json
```

矩阵包含：

- `S0-default-c32-r05`：默认 32 连接、5% 长事务、120 秒前后阶段。
- `S1-duration300-c16-r02`：300 秒总轮、16 连接、2% 长事务。
- `S2-duration240-c64-r10`：240 秒总轮、64 连接、10% 长事务。
- `S3-duration360-c48-r20`：360 秒总轮、48 连接、20% 长事务。

每轮自动检查：修复后常规查询 p99 ≤ 200 ms、最大延迟 ≤ 800 ms、常规查询吞吐 ≥ 基线 90%、整机 CPU ≤ 基线 130%、重置/中断/校验不一致均为 0，并核对修复瞬间在途请求。

## 证据阅读入口

- `evidence/final/matrix-summary.md`：多轮四项界限对照表。
- `evidence/final/matrix-summary-final.md`：最终采纳的 S0/S2/S3 全通过轮次对照表。
- `evidence/final/S0-default-c32-r05/comparison.json`：主轮机器判定和逐项检查。
- `evidence/final/S0-default-c32-r05/repair-event.json`：修复时间点、控制应答和相对负载起点。
- `evidence/final/S0-default-c32-r05/repair-continuity.json`：修复时刻重叠在途请求及校验结果。
- `evidence/final/S0-default-c32-r05/client-requests.csv`：逐请求原始记录。
- `evidence/diagnostic/strace-c64-r10/strace-attribution.txt`：反复出现的 futex 阻塞和用户态调用栈。
- `evidence/diagnostic/strace-c64-r10/strace-business-attribution.txt`：修复前后业务锁路径分类。
- `evidence/diagnostic/gdb-c64-r10/gdb-attribution-summary.txt`：五次 GDB 全线程采样的等待者/持有者统计。
- `docs/INCIDENT_REPORT.md`：归因、修复、实测结果和交接说明。
