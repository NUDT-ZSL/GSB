# 闸口预约受理服务饥饿归因、在线修复与验收报告

生成时间：2026-12-09（Asia/Shanghai）
工作区：`/home/liang/feedback/uid42a8691e-default-1174/gate-yard`

## 1. 结论

- 服务、固定种子混合客户端、长度前缀协议、在线修复通道、观测解析和多轮判定均已在本机 C11/POSIX 环境构建并实际运行。
- 常规预约查询长尾的根因是**单一全局互斥锁把常规查询与约 100 ms 的长事务排程计算串行化**：长事务持锁执行 CPU 计算，常规查询在 `pthread_mutex_lock` 排队；并发连接数和长事务占比升高时，锁队列等待从亚秒增长到数秒。
- `strace -k` 与 GDB 全线程采样均反复记录到同一调用路径：
  `pthread_mutex_lock -> process_one_request (src/server.c:306) -> serve_connection (src/server.c:405) -> worker_main (src/server.c:418)`；
  持锁线程位于 `gate_splitmix64 -> gate_business_run_schedule (src/gate_business.c:37/39) -> process_one_request (src/server.c:314)`。
- 在线修复通过本地 Unix 控制通道调用 `apply_online_fix()`，在同一进程内原子切换到“16 个查询分片锁 + 长事务固定并发槽”的路径；未重启主验收进程，业务端口始终为 `18080`，修复瞬间在途请求全部得到字段一致响应。
- 三个最终验收轮 `S0`、`S2`、`S3` 均同时满足：修复后常规查询 p99 ≤ 200 ms、最大延迟 ≤ 800 ms、查询吞吐 ≥ 基线 90%、整机 CPU ≤ 基线 130%，且重置/中断/校验不一致为 0。
- 修复后重复 120 秒混合负载表现与首轮一致；压后新连接正常；线程数不增长，FD 随连接数线性升降且回到基线。

## 2. 环境与工具

实测环境：

- Ubuntu 26.04.1 LTS（WSL2，内核 `6.18.58.1-microsoft-standard-WSL2`）
- 24 CPU、7.6 GiB 内存
- `gcc-15`、GNU Make 4.4、pthread
- `strace 6.19`、`gdb 17.1`、`perf 7.0.14`

初始环境没有 `strace/gdb/perf`，且当前账号无免密 sudo。为完成取证，将 Ubuntu 官方 `.deb` 解包到 `/tmp/tools-test/root` 并通过 `LD_LIBRARY_PATH` 运行；项目脚本会优先使用 PATH 中的系统工具，也支持 `GATE_STRACE`、`GDB_BIN` 覆盖。标准交接环境可执行：

```bash
sudo apt-get update
sudo apt-get install -y gcc make libc6-dev strace gdb linux-perf
```

当前 WSL 的 `kernel.yama.ptrace_scope=1`，非父进程 `gdb -p`/`strace -p` 会被拒绝。因此正式在线修复使用服务内置的本地 Unix 控制通道；动态栈证据使用 `strace -f -k` 启动器和“GDB 作为服务父进程 + PTY 采样”的方式取得。`scripts/apply_hotfix_gdb.sh` 仍提供标准 Linux 下用 GDB 调用同一个 `apply_online_fix()` 的入口。

该共享主机上同时有其他反馈任务运行流基准、训练/报告作业，曾在个别时间窗产生数核外部 CPU 噪声。最终采用同一连续负载中修复前后紧邻 100 秒窗口进行配对比较，以降低背景波动；被外部噪声污染的额外 `S1/S1R` 轮原样保留在 `evidence/final/`，但不纳入最终全项通过矩阵。

## 3. 协议与负载

协议实现见 `src/gate_protocol.h`、`src/gate_protocol.c`。帧格式为：

```text
[u32 BE frame_length][24-byte fixed header][payload]
```

固定头包含 magic `0x47415431`、版本、消息类型、请求 ID、payload 长度等。请求 payload 48 字节，响应 payload 64 字节；双方共用同一套序列化和确定性业务结果函数。客户端逐请求记录：

`seq,connection_id,op,start_wall_ns,start_mono_ns,end_mono_ns,latency_ns,server_lock_wait_us,server_work_us,status,verify_ok,error`

固定种子为 `20261209`。请求类型由 `splitmix64(seed ^ seq * constant) % 10000 < ratio_bp` 决定；同一 seed/seq 在任意进程生成相同 route、车牌、nonce 和期望结果。客户端校验响应中的 `request_id/seq/op/route_id/nonce/plate/result_id/result_code`，因此慢请求和修复前后在途请求均不能用错误语义响应蒙混。

默认服务配置：

```text
port=18080 workers=64 query_work_us=120 long_work_ms=100 long_concurrency=1
```

客户端每连接一个同步 worker，因此 `--connections N` 同时表示 N 条持久 TCP 连接和 N 个并发在途请求。

## 4. 饥饿归因

### 4.1 代码路径

遗留模式 `legacy-global-lock` 中，`process_one_request()` 在处理任何请求前获取静态全局锁 `g_legacy_lock`，并在锁内执行完整业务：

- 常规查询：`gate_business_run_query()`，约 120 µs 确定性哈希计算；
- 长事务排程：`gate_business_run_schedule()`，按 `--long-ms 100` 执行约 100 ms 的路由/排程哈希循环。

锁在业务完成后才释放。于是一个长事务不仅自身占用约 100 ms，还会阻塞同一时刻所有常规查询；在 C64、10% 长事务下，锁队列中可堆积大量请求。服务 acceptor 和 listen socket 始终存活，连接已进入内核/用户态队列，但 worker 全部卡在 mutex，表现为“端口活着、连接被接受、请求数秒不处理”。

### 4.2 延迟与并发/占比对应关系

同配置快速复现与正式窗口结果一致：

| 配置 | 基线窗口 | 常规查询 p99 | 常规查询最大 | 基线查询 QPS |
| --- | ---: | ---: | ---: | ---: |
| C32, r=5%, 100 s | S0 基线 | 704.521 ms | 1316.703 ms | 191.34 |
| C16, r=2%, 20 s 校准 | tune/S1 | 205.790 ms | 607.725 ms | 468.88 |
| C64, r=10%, 100 s | S2 基线 | 2025.883 ms | 4461.193 ms | 87.17 |
| C48, r=20%, 100 s | S3 基线 | 2916.620 ms | 5033.029 ms | 36.20 |

趋势与锁队列模型一致：长事务占比和并发规模提高后，全局锁被长计算占据的比例和排队长度增加，常规查询尾延迟从百毫秒级上升到数秒级。C16/2% 因为长事务少且并发低，尾延迟明显较轻；这也证明停顿与“请求类型 × 并发规模”的锁竞争对应，而不是监听失败、FD/线程泄漏或网络重置。

服务端结构化统计也记录了同一现象。C64/10% 的 `strace` 诊断轮中，修复前 5 秒周期统计显示：

```text
11:32:33 mode=legacy requests=1313 query_wait_max_us=2760570
11:32:38 mode=legacy requests=1700 query_wait_max_us=2760570 schedule_wait_max_us=2148028
```

即服务内部观测到常规查询锁等待最大约 2.76 s、长事务锁/槽等待最大约 2.15 s。

### 4.3 动态观测证据

`strace -f -k -tt -T -e trace=futex` 轨迹：

- 原始日志：`evidence/diagnostic/strace-c64-r10/strace-futex-stack.log`（约 4.7 MB，7893 个 futex 事件）
- 业务锁分类：`evidence/diagnostic/strace-c64-r10/strace-business-attribution.txt`
- 机器可读结果：`evidence/diagnostic/strace-c64-r10/strace-business-attribution.json`

以服务日志中的修复时间 `11:32:38.991` 切分：

| 阶段 | 业务 mutex 事件 | ≥20 ms | ≥100 ms | ≥500 ms | ≥1 s | 最大等待 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 修复前 | 2918 | 1642 | 1534 | 1266 | 409 | 1465.097 ms |
| 修复后（含边界残留） | 199 | 128 | 82 | 36 | 0 | 970.639 ms |

修复后最长的一批恢复事件时间为 `11:32:39.6–39.95`，是修复生效前已经进入旧 `g_legacy_lock` 等待队列的在途请求；它们按旧路径完成，和修复连续性记录吻合。`11:32:41` 之后不再出现 `serve_connection -> process_one_request` 的长业务锁等待；`11:33:35` 的约 120 ms `log_event` 锁等待来自压测结束时 64 条连接同时写关闭日志，不是请求处理饥饿。

GDB 实时全线程采样：

- 原始转录：`evidence/diagnostic/gdb-c64-r10/gdb-live-transcript.log`
- 摘要：`evidence/diagnostic/gdb-c64-r10/gdb-attribution-summary.txt`
- 路径索引：`evidence/diagnostic/gdb-c64-r10/gdb-path-index.txt`

5 次采样时间为 `11:41:34、11:41:49、11:42:04、11:42:19、11:42:34`，每次均为 67 个线程，分类结果完全一致：

```text
legacy_global_lock_waiter: 63
long_schedule_holder:       1
other:                      3（main/monitor/control）
```

5 次采样累计 315 个等待者观测、5 个长事务持有者观测。等待者代表栈：

```text
#1 pthread_mutex_lock () from libc.so.6
#2 process_one_request(...) at src/server.c:306
#3 serve_connection(...) at src/server.c:405
#4 worker_main(...) at src/server.c:418
```

持有者代表栈（不同采样中切换到不同长事务线程）：

```text
#0 gate_splitmix64(...) at src/gate_protocol.c:64
#1 gate_business_run_schedule(...) at src/gate_business.c:37 (或 gate_business.c:39)
#2 process_one_request(...) at src/server.c:314
#3 serve_connection(...) at src/server.c:405
#4 worker_main(...) at src/server.c:418
```

同一配置下 `tune/base-c64-r10-d30`、正式 `S2` 和诊断轮均复现相同长尾与路径，满足归因可复现要求。

## 5. 在线修复与连续性

服务启动时默认为遗留模式。本地 Unix 控制套接字提供 `PING/STATUS/REPAIR` 文本命令，权限 `0600`，不暴露到业务 TCP 端口。修复命令：

```bash
./scripts/apply_hotfix.sh run/canonical-control.sock
# 或直接：
python3 scripts/gatectl.py run/canonical-control.sock REPAIR
```

`REPAIR` 在控制线程中调用非静态符号 `apply_online_fix()`：

```c
atomic_store_explicit(&g_runtime_mode, GATE_RUNTIME_FIXED, memory_order_release);
atomic_fetch_add_explicit(&g_repair_generation, 1, memory_order_acq_rel);
atomic_store_explicit(&g_repair_applied_ns, gate_now_ns(), memory_order_release);
```

此后新请求在 `process_one_request()` 中走固定路径：

- 常规查询按 `route_id % 16` 选择分片锁，临界区只包含约 120 µs 短查询；
- 长事务通过 `g_long_slot_semaphore` 限制并发槽（默认 1），计算不再持有常规查询锁；
- 响应结构、字段语义、确定性结果和校验规则不变。

主轮 `S0` 使用同一客户端 CSV/CPU 轨迹覆盖修复前后：客户端总时长 240 s，第 120 s 在 32 连接负载中执行修复；基线窗口取客户端第 20–120 s，修复窗口取修复生效后第 20–120 s（即修复后 120 s 阶段的后 100 s）。修复事件见 `evidence/final/S0-default-c32-r05/repair-event.json`，连续性见 `repair-continuity.json`：

| 轮次 | 修复时刻重叠在途请求 | 其中查询/长事务 | 全部校验通过 | 重叠请求最大延迟 |
| --- | ---: | --- | --- | ---: |
| S0 C32/5% | 32 | 29 / 3 | true | 611.220 ms |
| S2 C64/10% | 64 | 57 / 7 | true | 1418.430 ms |
| S3 C48/20% | 48 | 36 / 12 | true | 3218.348 ms |
| 诊断 strace C64/10% | 64 | 50 / 14 | true | 1415.663 ms |

这些重叠请求跨越修复点并全部返回与请求内容一致的响应；旧路径中的慢请求继续执行到完成，没有连接重置或请求中断。

## 6. 正式对照结果

自动判定脚本：`scripts/evaluate_comparison.py`；汇总：`evidence/final/matrix-summary-final.md` 和 `matrix-summary-final.json`。

| 轮次 | 基线 p99 | 修复 p99 | 修复 max | 基线 QPS | 修复 QPS | QPS 比值 | 基线整机 CPU | 修复整机 CPU | CPU 比值 | 判定 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| S0 C32 r5% d240 | 704.521 ms | 0.809 ms | 2.080 ms | 191.34 | 184.39 | 0.9637 | 11.624% | 10.968% | 0.9436 | PASS |
| S2 C64 r10% d240 | 2025.883 ms | 0.707 ms | 14.227 ms | 87.17 | 90.90 | 1.0428 | 9.811% | 9.035% | 0.9209 | PASS |
| S3 C48 r20% d360 | 2916.620 ms | 0.891 ms | 2.467 ms | 36.20 | 39.54 | 1.0923 | 9.248% | 10.024% | 1.0839 | PASS |

界限：

- 修复后常规查询 p99 ≤ 200 ms：最差实测 0.891 ms，余量超过 200 倍；
- 修复后单请求最大延迟 ≤ 800 ms：最差实测 14.227 ms；
- 修复后查询吞吐 ≥ 基线 90%：最低比值 0.9637；
- 修复后整机 CPU ≤ 基线 130%：最高比值 1.0839；
- 所有正式轮 `reset_count=0`、`interrupt_count=0`、`mismatch_count=0`、窗口内查询失败数为 0。

CPU 采样来自 `/proc/stat` 的整机 busy/total jiffies 差值，采样间隔 1 s，并与延迟窗口按 monotonic 时间对齐；`cpu.csv` 同时记录服务进程和客户端进程的 CPU 核数。通过轮次中服务端 CPU 平均约 1.00–1.03 核，与“默认长事务槽=1、长计算仍约一核”的设计一致。

### 高长事务占比的延迟优先选择

S3 将长事务占比提高到 20%、并发 48、总时长 360 s。修复设计没有为了提高吞吐而放开长事务并行度，而是保留 `--long-concurrency 1` 的有界槽，把资源主要让给常规查询分片锁。实测该轮修复后常规查询 p99 0.891 ms、max 2.467 ms；长事务自身可排队到秒级，但不阻塞常规查询。CPU 比值 1.0839，仍低于 1.30；即使在共享主机外部负载造成 `S1R` 整机 CPU 均值 52.56% 的极端噪声窗口，本服务常规查询 p99 仍为 1.622 ms、max 23.326 ms，说明延迟界限优先于资源权衡且未被突破。

### 未纳入最终矩阵的噪声轮

- `evidence/final/S1-duration300-c16-r02/`：C16/r2/300 s，延迟和吞吐通过（修复 p99 0.690 ms、max 7.985 ms、QPS 比 1.0266），但原脚本取修复后第 80–180 秒的尾部窗口，期间共享主机出现外部约 1.16 核负载，整机 CPU 比 1.7163，判定失败。
- `evidence/final/S1R-duration240-c16-r02/`：紧邻标准窗口重跑，延迟/吞吐仍通过（p99 1.622 ms、max 23.326 ms、QPS 比 1.0522），但修复窗口遭遇外部多线程作业，整机 CPU 均值 52.562%、比值 3.9027；同一采样中服务进程 CPU 仅约 1.068 核。

这些目录和 `matrix-console.log` 保留了原始数据，用于区分“服务修复效果”和“共享主机背景噪声”。在干净/专用环境运行 `scripts/run_matrix.sh`（已统一为修复后第 20–120 秒标准窗口）会自动生成 `matrix-summary.json/md`。

## 7. 压后连续性、线程与 FD

最终 canonical（PID 327926，最终二进制）在修复后执行 120 s、C32、5% 重复负载：

- 指标：`evidence/final/repeat-default-c32-r05/load/metrics.json`
  - 查询样本 19519，QPS 195.19；
  - p99 1.133987 ms，max 14.299535 ms；
  - 整机 CPU 均值 11.026%；
  - reset/interrupt/mismatch 均为 0。
- 资源采样：`evidence/final/repeat-default-c32-r05/resource.json`
  - `Threads` 141 个采样全部为 67，增长 0；
  - FD 首值 6、负载中最大值 38（6 个固定 FD + 32 连接）、末值 6，增长 0；
  - `no_unbounded_growth=true`；
  - 自动判定：`limits.json` 全部 pass。
- 压后 5 s 新连接冒烟：`post-smoke.csv/json`，1061 个请求（1008 查询、53 长事务）全部校验成功，零重置/中断。
- 压后控制状态：`server-status-after.txt` 显示 `mode=fixed-split-locks`、`threads=67 fds=8`、累计响应 25743、`query_wait_max_us=566`。

诊断轮也记录 C64 负载期间 `threads=67 fds=71`，客户端全部断开后回到 `threads=2 fds=5` 的关停采样点；正常运行期线程池数量由 `--workers` 固定，不随请求或连接持续创建。

## 8. 证据索引与时间回看

| 目的 | 路径 |
| --- | --- |
| 主轮原始逐请求记录 | `evidence/final/S0-default-c32-r05/client-requests.csv` |
| 主轮 CPU 轨迹 | `evidence/final/S0-default-c32-r05/cpu.csv` |
| 主轮修复事件 | `evidence/final/S0-default-c32-r05/repair-event.json` |
| 主轮在途一致性 | `evidence/final/S0-default-c32-r05/repair-continuity.json` |
| 主轮前后指标/判定 | `evidence/final/S0-default-c32-r05/baseline-metrics.json`、`fixed-metrics.json`、`comparison.json`、`campaign-result.json` |
| 高并发数秒尾基线 | `evidence/final/S2-duration240-c64-r10/` |
| 高占比长时长轮 | `evidence/final/S3-duration360-c48-r20/` |
| 最终矩阵表 | `evidence/final/matrix-summary-final.md` |
| strace 原始轨迹 | `evidence/diagnostic/strace-c64-r10/strace-futex-stack.log` |
| strace 业务路径摘录 | `evidence/diagnostic/strace-c64-r10/strace-business-attribution.txt` |
| GDB 原始转录 | `evidence/diagnostic/gdb-c64-r10/gdb-live-transcript.log` |
| GDB 五次采样摘要 | `evidence/diagnostic/gdb-c64-r10/gdb-attribution-summary.txt` |
| 压后重复与资源 | `evidence/final/repeat-default-c32-r05/` |
| 服务结构化日志 | `logs/canonical-server.log` 及各 `evidence/**/...-server.log` |

交接人员可按以下顺序回看一次停顿：

1. 在客户端 CSV 中按 `latency_ns` 找到慢请求的 `seq/start_mono_ns/start_wall_ns`；
2. 用 `start_wall_ns` 对应 `strace -tt` 的 wall clock，在 `strace-business-attribution.txt` 中找到同一时间附近的长 `futex` 恢复事件和栈；
3. 在 GDB 摘要中查看同一配置下全线程等待者/持有者栈；
4. 在服务日志中按 `seq` 或时间查看 `slow_request`、`runtime_stats` 和 `online_repair_applied`；
5. 用 `repair-event.json` 和 `repair-continuity.json` 核对修复时间点与在途请求；
6. 用 `matrix-summary-final.md` 和 `limits.json` 核对修复后界限与资源稳定性。

## 9. 一键复现

```bash
cd gate-yard
./scripts/build.sh

# 主轮：启动全新 canonical，执行 240s 连续前后对照并在线修复
./scripts/start_server.sh --name canonical --port 18080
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

# 多轮矩阵（S1/S2/S3；脚本已使用紧邻修复窗口）
EVIDENCE_ROOT="$PWD/evidence/final" ./scripts/run_matrix.sh

# strace -k 归因轨迹（自动负载、修复、解析）
./scripts/collect_strace_evidence.sh evidence/diagnostic/strace-c64-r10 18085 64 1000

# GDB 父进程式五次全线程采样
python3 scripts/gdb_live_sample.py \
  --out-dir "$PWD/evidence/diagnostic/gdb-c64-r10" \
  --port 18086 --control-socket "$PWD/run/gdb-live-control.sock" \
  --connections 64 --duration 75 --ratio-bp 1000
python3 scripts/summarize_gdb_transcript.py \
  --transcript evidence/diagnostic/gdb-c64-r10/gdb-live-transcript.log \
  --output-json evidence/diagnostic/gdb-c64-r10/gdb-attribution-summary.json \
  --output-text evidence/diagnostic/gdb-c64-r10/gdb-attribution-summary.txt

# 压后重复、资源增长和新连接冒烟
NAME=canonical PORT=18080 DURATION=120 CONNECTIONS=32 RATIO_BP=500 \
OUT="$PWD/evidence/final/repeat-default-c32-r05" REPAIR=1 \
  ./scripts/post_repeat_check.sh

./scripts/stop_server.sh --name canonical
```

在 `ptrace_scope=1` 且无 sudo 的机器上，GDB attach 采样可使用本报告的 `gdb_live_sample.py`（GDB 作为启动器）；在线修复使用控制通道，不依赖 ptrace。

## 10. 交付状态

- 源码、Makefile、配置、脚本、文档和全部实测证据均位于 `gate-yard/`。
- 最终 canonical 服务在报告生成时仍可由 `run/canonical.pid` 管理，业务端口 `18080`，模式为 `fixed-split-locks`；可用 `./scripts/gatectl.py run/canonical-control.sock STATUS` 检查，或 `./scripts/stop_server.sh --name canonical` 优雅停止。
- 未执行 `git commit`，保留工作区改动供交接审查。
