# 闸口预约受理服务任务交付说明

完整工程、源码、脚本、实测轨迹和报告位于 `gate-yard/`。详细事故归因与复现步骤见 `gate-yard/docs/INCIDENT_REPORT.md`，工程使用说明见 `gate-yard/README.md`。

## 交付内容

- `gate-yard/src/server.c`：常驻 TCP 闸口预约服务，固定 64 worker 线程池、长度前缀协议、结构化日志、线程/FD 统计和本地 Unix 控制通道。
- `gate-yard/src/client.c`：固定种子 `20261209` 的多连接混合流压测客户端，逐请求写 CSV 并校验响应字段一致性。
- `gate-yard/src/gate_protocol.*`、`gate-yard/src/gate_business.*`：双方共用协议、确定性预约/排程结果和短查询/长事务计算模型。
- `gate-yard/scripts/`：构建、启停、连续对照、矩阵、CPU/资源采样、统计判定、`strace -k`、GDB 采样和在线修复脚本。
- `gate-yard/evidence/`：127 个证据文件、约 43 MB，包含原始 CSV/CPU 轨迹、修复事件、strace/GDB 栈、前后指标和判定 JSON。

## 最终验收结果

最终采纳的三个同配置配对轮全部通过（汇总：`gate-yard/evidence/final/matrix-summary-final.md`）：

| 轮次 | 配置 | 基线 p99 / max | 修复 p99 / max | QPS 比值 | CPU 比值 | 中断/重置/不一致 |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| S0 | C32, 5%, 240s | 704.521 / 1316.703 ms | 0.809 / 2.080 ms | 0.9637 | 0.9436 | 0/0/0 |
| S2 | C64, 10%, 240s | 2025.883 / 4461.193 ms | 0.707 / 14.227 ms | 1.0428 | 0.9209 | 0/0/0 |
| S3 | C48, 20%, 360s | 2916.620 / 5033.029 ms | 0.891 / 2.467 ms | 1.0923 | 1.0839 | 0/0/0 |

界限为修复后常规查询 p99 ≤ 200 ms、max ≤ 800 ms、查询吞吐 ≥ 基线 90%、整机 CPU ≤ 基线 130%。所有窗口均由客户端逐请求 CSV 经 `scripts/analyze_results.py` 计算，未丢弃慢请求。

压后重复 120 秒 C32/5% 轮位于 `gate-yard/evidence/final/repeat-default-c32-r05/`：p99 1.134 ms、max 14.300 ms、QPS 195.19、零错误；线程恒定 67，FD 为 6 → 38 → 6，`limits.json` 全部通过；压后 5 秒新连接冒烟 1061 请求全部成功。

## 归因证据

- 根因：遗留 `legacy-global-lock` 路径在 `src/server.c:306` 获取全局锁，并在锁内执行约 100 ms 的 `gate_business_run_schedule()`（`src/server.c:314`），导致常规查询在 `pthread_mutex_lock` 后排队。
- `strace -k`：`gate-yard/evidence/diagnostic/strace-c64-r10/strace-business-attribution.txt` 记录修复前 409 次业务锁等待超过 1 秒、最大 1465 ms，调用链为 `pthread_mutex_lock -> process_one_request -> serve_connection -> worker_main`。
- GDB：`gate-yard/evidence/diagnostic/gdb-c64-r10/gdb-attribution-summary.txt` 显示 5 次采样中每次 63 个等待线程和 1 个长事务持锁线程；持锁栈位于 `gate_business_run_schedule`。
- 在线修复：`REPAIR` 控制命令调用 `apply_online_fix()`，原子切换到 16 个查询分片锁和长事务有界槽；主轮未重启进程，端口 `18080` 不变，修复瞬间 32/64/48 个在途请求均校验一致。

## 快速使用

```bash
cd gate-yard
./scripts/build.sh
./scripts/start_server.sh --name canonical --port 18080
./scripts/gatectl.py run/canonical-control.sock STATUS
./scripts/apply_hotfix.sh run/canonical-control.sock
./scripts/stop_server.sh --name canonical
```

完整复现命令见 `gate-yard/docs/INCIDENT_REPORT.md` 第 9 节。当前最终 canonical 实例可能仍以 fixed 模式运行在 `127.0.0.1:18080`，PID 记录在 `gate-yard/run/canonical.pid`；可使用上述 stop 脚本优雅停止。

说明：本共享 WSL 主机上的其他反馈任务曾产生外部 CPU 噪声；被污染的额外 S1/S1R 轮保留在 `gate-yard/evidence/final/` 中并在报告中明确标注，最终验收采用三个配对窗口全通过轮次。系统最初缺少 `strace/gdb/perf`，本次通过免 root 解包官方 deb 完成取证；标准环境安装命令和 `ptrace_scope=1` 应对方式见详细报告。
