# 验收自检结果

运行命令（本机 Python 3.14.4 + NumPy 2.5.5 + SciPy 1.18.1 + sqlite3 3.46.1）：

```bash
python3 run.py verify          # 或 PYTHONPATH=src python3 -m dairy_lab.cli verify
```

最近一次完整运行：**34/34 项检查全部通过，退出码 0**。`verify` 会在 `verify_work/`
中从零生成样本、运行流水线并做以下核对（每次运行结果由固定种子与确定性算法复现）：

## 真值核对（合成样本）

| 样本 | 真值 | 实测 | 结论 |
| --- | --- | --- | --- |
| `SINGLE-PEAK-01` | 单峰 t=8.000 s, A=1.000, σ=0.90 | 检出 1 峰 t=7.895 s（Δt=0.105 s ≤ 0.25），峰幅 1.025（Δh=2.5% ≤ 12%） | 通过，不判重测；SNR 30.7→36.5 dB（+5.8） |
| `CLOSE-DOUBLE-01` | 双峰 9.000/10.600 s，A=1.00/0.92，σ=0.55；解析 Rs=0.727 | 检出 2 峰 t=9.021/10.539（Δt=0.021/0.061 s），Δh=2.5%/0.8%；Rs=0.713 vs 理想几何真值 0.732（偏差 2.6% ≤ 25%） | 通过，不判重测 |
| `NOISE-ONLY-01` | 无峰、纯本底噪声（curve σ=0.08） | 分离后 0 个可信峰 | 正确标记需重测，理由 `NO_READABLE_PEAK;SNR_POST_LOW` |
| `DEMO-BATCH-01` | 3 通道 10 峰 + 3 气泡事件 + 周期泵脉冲 | 3 个气泡区间覆盖率均 100%，起点偏差 0.02–0.26 s；CH1/CH2 通过，CH3 因 BUB-3 与 TRUE-32 重叠、峰高漂移 26.9%>20% 判 `PEAK_HEIGHT_DISTORTION` 重测 | 符合预期 |

## 工程与复现核对

- **固定种子字节一致**：4 个配置各生成两次，目录内全部文件 SHA256 逐项相同
  （单通道批次 8 个文件、三通道综合批次 12 个文件）。
- **分析可复现**：同一输入重跑流水线，`features.csv`、`separation_mask.csv`、
  `peaks.csv`、`peaks_pre.csv`、`events.csv`、`interference_ratio.csv`、
  `retest_suggestions.csv` 字节一致。
- **可区分输入错误**：构造采样率声明不符 → `SAMPLE_RATE_MISMATCH`；
  跨通道录音截短 120 样本 → `FRAME_LENGTH_MISMATCH`；目录缺失 → `MISSING_INPUT`；
  CLI 对输入错误返回退出码 2。
- **SQLite 留痕**：按批次号可回看最近运行的掩码摘要、pre/post 逐峰、事件与重测理由，
  记录 `config_version=DL-CFG-1.0.0`、流水线/批次配置 SHA256 与 UTC 时间戳；
  `list` 可列出全部批次。
- **诊断视图**：`output/batches/<批次>/diagnostic.html` 为自包含单文件（无外部 URL），
  内联 JS 通过 `node --check`，并在 Node DOM/Canvas 桩下以真实 DEMO 数据执行
  `init()` 全部渲染路径无运行时错误。

## 复现实验命令

```bash
bash scripts/run_demo.sh        # 生成样本 → run-all → verify（34 项）→ SQLite list
# 或仅重跑验收：
python3 run.py verify --workdir verify_work
```
