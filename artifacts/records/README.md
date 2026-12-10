# 验收记录目录

最新完整判定以 `acceptance_summary.json` 和 `acceptance_report.md` 为准。

- `verification_*.json`：四份批次与独立参考的逐格比对报告；`ok=true` 且 `mismatch_cells=0` 表示距离、归属、最大值和不足计数一致。
- `order_invariance.json`：8 种提交顺序/分批边界下的跨运行字段对账、等距格统计和 JSON 清单校验。
- `order-runs/`：每个提交变体的逐掩膜 JSON 结果、`.dfk` 全字段输出和 `batch_index.json`。
- `repeat_batch_check.json` 与 `repeat-run-1/`、`repeat-run-2/`：同一固定批次两次提交的逐文件 SHA-256 对账。
- `performance_table.json`：所有 `dfkctl bench` 同轮指标汇总；原始报告为 `performance_<key>.json`，控制台日志在 `logs/bench_<key>.log`。
- `memory_scaling.json`：256→2048 流式探针峰值 RSS 与倍率；原始报告为 `performance_memory_stream_256.json`、`performance_memory_stream_2048.json`。
- `stream_crosscheck_correctness.json`：低内存流式路径与全量内核在全部形态上的汇总交叉核对。
- `build.log`、`cpp_unit_test.log`、`generate.log`、`logs/`：构建、暴力单元测试、夹具生成和各命令日志。
- `retry_attempt_*.log`、`acceptance_summary.attempt_*.json`：共享主机噪声下的完整重跑痕迹；`acceptance_summary.final.json` 为全项通过的最终副本。

所有性能与内存数值均来自本机 `/proc/self/status`、`getrusage` 和 `steady_clock`；没有使用网络服务或外部指标。
