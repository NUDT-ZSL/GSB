# 交付说明：陶瓷釉色批次前缀分组比对内核

完整工程、格式契约、算法说明和实测结果位于 [`glaze_kernel/README.md`](glaze_kernel/README.md)。

一键复跑：

```bash
make acceptance
```

机器验收报告：

- `glaze_kernel/artifacts/acceptance/acceptance-report.json`
- `glaze_kernel/artifacts/acceptance/ACCEPTANCE_REPORT.md`
- 可复核样例语料与独立参考：`glaze_kernel/corpus/representative/`

最终完整验收结论为 `PASS`：五个功能语料、两档大规模参考（最大 4,000 批/33,237,053 编码）及五种乱序/分片变体的字段差异均为 0；重复运行结果哈希一致；性能语料 1,305,125 编码的基准 p95 为 20.7 ms（多次复跑约 20.7–32.1 ms，界限 40 ms），同轮吞吐约 7,276 万编码/秒；四倍批次内存档峰值约 30.1 MiB，RSS 增幅比值 1.105。
