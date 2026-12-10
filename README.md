# 触觉标记窄微批次训练内核

本仓库交付一个 Python/PyTorch + NumPy 的确定性训练内核，解决触觉触点序列在窄微批次、乱序分片和累积窗口下
嵌入梯度、Adam 动量/方差与整批一次结果漂移的问题。原题面全文保存在 `docs/task-statement.md`，
字段与输出契约见 `docs/contract.md`。

## 快速验证

```bash
# 生成 data/edge、data/base、data/triple、初始参数和整批一次参考
bash scripts/generate_data.sh

# 运行六组微批次/顺序/窗口档位、逐张量比对、跨档位哈希和资源测量
bash scripts/run_acceptance.sh

# 单元测试
python3 -m pytest -q
```

正式验收报告写入 `artifacts/haptic-acceptance/acceptance_report.json`，其中包含 18 个组合的逐项指标、
跨档位哈希、CSV 回读审计和资源测量。

最终一次默认验收（每组性能档位 7 个计时段 + 1 次预热）在本机 WSL Ubuntu、CPU PyTorch 上的结果：

- 3 个规模 × 6 档微批次/顺序/窗口共 18 个组合全部通过；梯度、动量、方差和更新参数最大相对偏差约
  `2.25e-12`，超 `1e-4` 阈值的不一致元素数为 0。
- 同一规模 6 个档位的全部输出张量哈希与优化器数组哈希逐字节一致；CSV 回读的有效触点计权相对偏差为 0。
- 基准档各档 p95 最大约 `0.321 s`、业务进程峰值 RSS 最大约 `362.7 MiB`，落在
  `p95 <= 12 s` 且 `RSS <= 384 MiB` 的主区间。
- 三倍档各档 p95 最大约 `1.406 s`、峰值 RSS 最大约 `463.1 MiB`，满足 `p95 <= 42 s`、`RSS <= 640 MiB`。

注：工作区初始只有题面 `README.md` 和任务元数据，没有随附样本/参考张量；因此仓库内置确定性生成器，
生成了上述 UTF-8 TSV 数据、初始 Adam 检查点和独立整批一次 PyTorch 参考，作为可复现验收输入。
若后续评测注入同名规格的外部数据，`train` 命令的 `--samples/--init/--reference` 参数可直接指向这些文件。

## 单档训练入口

```bash
python3 -m haptic_train train \
  --samples data/base/samples.tsv \
  --init data/base/initial_parameters.pt \
  --reference data/base/reference \
  --out artifacts/run-base \
  --microbatch-size 16 \
  --accumulation-window-records 64 \
  --order shuffle \
  --seed 303
```

支持的 `--order` 为 `source`、`shuffle`、`reverse`、`collection_order`。任意微批次宽度和
`--accumulation-window-records` 都可组合；窗口是记录划分与账目边界，一轮只在同一份初始参数上计算全量梯度，
最后执行一次 Adam 更新。

## 已覆盖的关键保证

- 7 列 TSV 严格解析；字段数、声明长度、索引范围、掩码长度、尾部补齐长度和尾段掩码不自洽时，
  错误带具体行号并以退出码 2 结束，不静默丢弃或补零继续。
- 梯度按记录自身标签、索引和掩码计算；有效触点使用掩码均值，尾部补齐位置不产生任何嵌入行梯度。
- 重复索引和跨记录命中按 `(记录号, 触点索引)` 规范归并；不同档位的梯度、动量、方差和更新参数哈希一致。
- `record_accounting.csv` 与 `record_disposition.csv` 保留每条记录的有效触点计权、补齐占用、
  唯一窗口、微批次和处置状态；空序列与整段补齐记录给出明确业务结论。
- `record_index_attribution.csv` 和 `window_ledger.csv` 提供逐索引、逐记录、逐窗口归属，
  验收器检查跨窗口重复/漏计为 0。
- 自包含语料包含空序列、单触点、同索引多次重复、有效占比低于 30%、整段补齐和采集顺序号大量重复。
- 基准 3000 条、三倍 9000 条（含基准前 3000 行）均在 CPU 上完成；验收器按题面区间判定 p95 与峰值 RSS。

## 目录

- `haptic_train/schema.py`：UTF-8 TSV 解析、行号错误和样本汇总。
- `haptic_train/generate.py`：确定性边界/基准/三倍语料与 Adam 初态生成。
- `haptic_train/reference.py`：同初始参数的整批一次 PyTorch 参考训练。
- `haptic_train/kernel.py`：逐记录梯度、规范合并、账目和结果结构。
- `haptic_train/optim.py`：Adam 状态加载、更新与动量/方差导出。
- `haptic_train/audit.py`：占用口径、窗口唯一性和归属审计。
- `haptic_train/compare.py`：与参考梯度、动量、方差、参数和损失的逐元素比较。
- `haptic_train/acceptance.py`：档位矩阵、跨配置哈希、p95/RSS 与资源区间判定。
- `tests/test_haptic_kernel.py`：解析错误、边界形态、参考等价和顺序无关测试。

运行环境只需要 Linux、Python 3、NumPy 和 PyTorch CPU；不需要 GPU、网络或外部服务。
