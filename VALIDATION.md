# 验证记录

工作区初始只包含题面 `README.md` 与平台 `artifacts/workspace.json`，没有挂载实际 CSV/标签数据。因此交付包含两部分：

1. 可直接读取符合题面语义的本地岸段文件的通用管线，自动识别中英文文件名、列名、多表连接、训练/留出划分和成因真值。
2. 固定种子的确定性数据生成器与自检命令，用于在离线环境复现成片缺测、湿沙带跳变、潮波扰动、稀有人工改造和多模型分歧。

## 已执行验证

| 检查 | 命令 | 结果 |
| --- | --- | --- |
| 语法与静态检查 | `python3 -m compileall -q coastal_review main.py tests`；`python3 -m pyflakes coastal_review main.py tests` | 通过，无未定义名/未使用导入 |
| 单元与回归测试 | `python3 -m unittest discover -s tests -v` | 6 个测试全部通过 |
| 600 段/8 季次端到端自检 | `./scripts/verify.sh` | `VERIFY_OK` |
| 2500 段/12 季次资源基准 | `python3 main.py generate ...` + `python3 main.py run ...` | 单次管线约 132.95 秒，进程峰值 RSS 约 243.18 MiB；`/usr/bin/time` 实测 RSS 249016 KB、墙钟 135.24 秒 |
| 乱序/切块一致性 | 列序置换、全表季次行乱序、2/3/7 块输入 | 融合概率与模型概率最大绝对差为 0，类别变化 0，分歧集合与排序完全一致，最大名次移动 0 |
| 复核回写 | `review writeback/show/summary` 与同库重跑 | 当前结论更新为回写值；`review_note` 追加保留；`disagreement_history` 在两次运行中保留两个 run 快照 |

## 内置基准指标（种子 20261212）

2500 段、12 季次生成集的固定划分包含 625 个留出岸段。当前生成器信号较强，融合判别在该自构造集上达到：

- 宏平均 F1：1.0000
- 侵蚀类召回：1.0000
- 稳定类召回：1.0000
- 多模型分歧：20 段，占留出集 3.20%，漏列 0
- 清单前半错误覆盖：1.0；前半占留出总数 1.60%
- 20 个分歧的归因码与生成器成因码逐条一致（含 19 条湿沙跳变、1 条缺测主导）

600 段、8 季次自检集上，`scripts/verify.sh` 记录的基线资源为 52.849 秒、199.06 MiB；五个一致性变体分别耗时约 35–48 秒且全部逐位一致。

上述数字来自仓库自带的确定性合成基准，不替代外部真实数据验收；在实际挂载的岸段文件上，`python3 main.py check --input <数据目录> --output <运行目录>` 会按题面阈值重新计算 `metrics.json`/`acceptance.json`。

## 推荐验收命令

```bash
./scripts/verify.sh

# 若平台已提供真实数据：
python3 main.py run --input /path/to/coastal-data --output artifacts/real-run
python3 main.py check --input /path/to/coastal-data --output artifacts/real-run
python3 main.py invariance \
  --input /path/to/coastal-data \
  --workdir artifacts/real-invariance \
  --baseline-output artifacts/real-run
```
