# VIB-AUDIT 核验内核使用说明

本项目是仅依赖 C++17 标准库的工业振动周期序列固定容量归档与独立核验内核。它会生成确定性的本地 VIBTEXT 输入，完成逐测点归档、守恒核验、时间份额剖面、分位偏差、边界裁定、性能/内存测量、多档矩阵和独立复算。

## 一键验收

```bash
./build.sh
./build/vib_audit selftest
./run_all.sh
```

`run_all.sh` 会重新执行完整工作流，并把最终裁定写入：

```text
build/run/FINAL_VERDICT.txt
```

最后一行必须是 `OVERALL: PASS`。脚本还会在控制台输出全部 `PASS/FAIL` 检查。

当前环境的 PATH 中 `/home/liang/.local/bin/g++` 是指向缺失工具链的包装脚本；`build.sh` 会优先使用可用的 `/usr/bin/g++`。也可以显式指定：

```bash
CXX=/usr/bin/g++ ./build.sh
```

## VIBTEXT 输入格式

输入为 UTF-8 文本，每行一个周期，便于本地检查和复算：

```text
# 注释行
@dataset id=main-alternating points=3 seed=20261209
@point id=P001 n=180000 time_unit=ns time_start=1765000000000000000 time_step_ns=1000000
@segment id=S001 begin=0 end=15000 kind=stable
@segment id=S002 begin=15000 end=30000 kind=missing
@segment id=S003 begin=30000 end=45000 kind=spike
@rows
0 1765000000000000000 0.0123456789012345 0
1 1765000000000001000 0.0124012345678901 0
...
@endpoint
@point id=P002 ...
...
@enddataset
```

字段约定：

- `source_index`：测点内从 0 开始的连续周期序号，也是样本标识的一部分。
- `timestamp_ns`：采样时刻，单位纳秒，单调按行组织。
- `value`：振动周期值，必须是有限数值。
- `missing_flag`：`1` 表示缺测掩码命中；`0` 表示有效观测。
- `kind`：`stable`、`missing`、`spike`、`zero` 或 `unknown`。段边界必须恰好覆盖 `[0,n)`。
- 若省略 `@segment`，内核按序列长度自动建立最多 12 个等长时间段。

生成器固定使用 `mt19937_64` 和种子；同一输入、同一二进制会得到相同账目与哈希。

## 常用命令

生成主基线（3 测点、每点 180000 周期、28% 缺测、1% 尖峰）：

```bash
./build/vib_audit gen-dataset \
  --out build/run/data/main.vib.txt \
  --points 3 --length 180000 \
  --missing 0.28 --spike 0.01 \
  --segments 12 --seed 20261209
```

生成四类边界夹具：

```bash
./build/vib_audit gen-boundaries --dir build/boundary-data
```

执行单轮归档与全部核验：

```bash
./build/vib_audit audit \
  --input build/run/data/main.vib.txt \
  --out build/run/reports/main \
  --capacity 2048 --strict
```

`--strict` 会在任一测点未被采信时返回非零；不带 `--strict` 时，命令成功完成裁定，`summary.json` 中仍给出 `PASS/REJECTED`。

测量归档轮相对纯时间全量遍历参考的耗时和峰值内存：

```bash
./build/vib_audit perf \
  --input build/run/data/main.vib.txt \
  --out build/run/reports/main \
  --capacity 2048
```

独立复算指定测点：

```bash
./build/vib_audit recompute \
  --input build/run/data/main.vib.txt \
  --run-dir build/run/reports/main \
  --point P001 \
  --out build/run/reports/main/recompute/P001.json
```

复算会重新读取全量输入和已落盘样本/账目，重算 p50/p90/p99、份额、身份哈希与内容指纹，并与首轮 `run_metrics.csv` 比较。一致且首轮采信时输出 `RECONCILED_TRUSTED`；不一致时输出 `MISMATCH_ARCHIVE_UNTRUSTWORTHY` 并以退出码 3 结束。

运行多档矩阵：

```bash
./build/vib_audit matrix --work-dir build/matrix
# 快速三档：
./build/vib_audit matrix --work-dir build/quick-matrix --quick
```

## 输出账目

每个审计目录包含：

- `summary.json`：整轮逐测点结论和关键指标。
- `run_metrics.csv`：逐测点宽表，适合分析师或外部脚本回读。
- `samples/point_000.samples.csv`：归档样本明细，含全局唯一 `sample_id`、源序号、时刻、值、时段。
- `accounts/point_000.account.csv`：逐时段账目，含输入周期数、缺测数、有效数、声明容量、配额、归档数、归档时间份额、全量时间份额、绝对偏差、抽样率、标识范围与 FNV 标识集合摘要。
- `results/point_000.json`：分位真值/样本值、相对偏差、份额剖面、行为裁定和各项检查。
- `conservation/point_000.conservation.json`：容量区间、唯一标识、账目守恒、输入/有效/归档哈希。
- `performance.json`：参考扫描耗时、审计总耗时、时间倍率、`getrusage` 峰值 RSS 与输入文件体积倍率。
- `recompute/<point>.json`：独立复算结论和不一致项。

矩阵目录额外包含 `matrix-metrics.csv` 与 `matrix-summary.json`，逐档记录配置、状态、最差指标和复算结果；单档异常会被记录为 `KERNEL_ERROR`，不会中断后续档位。

## 裁定阈值

内核使用题面声明的固定界限，不在不同配置间放宽：

- 正常大容量测点：归档数必须等于声明容量，并满足 `[0.999C, 1.001C]`；样本 ID/源序号唯一且均为有效周期。
- 时段份额：`MAE <= 0.05`，单时段最大偏差 `<= 0.12`。
- 分位相对偏差：`p50 <= 2%`、`p90 <= 5%`、`p99 <= 10%`；10% 到 50% 缺测覆盖率使用同一界限。
- 性能：审计总耗时 `<= 3 ×` 同输入纯时间全量遍历参考耗时。
- 内存：进程峰值 RSS `<= 2 ×` 输入文件字节数。
- 整段缺测：输出空分位和 `REJECTED_ALL_MISSING`，守恒结论为失败/不可采信，不产生 NaN 或静默通过。
- 少于容量的单点/极小序列：保留全部有效周期，裁定为 `BOUNDARY_ALL_VALID_RETAINED`，不套用大容量容量带。

## 归档方法

1. 流式解析 VIBTEXT，只保留当前测点的有效列和紧凑数组；多测点文件逐点处理并即时落盘。
2. 按声明时间段统计有效周期，使用最大余数法把 `C` 精确分配为各段配额，使归档时间份额与全量有效周期比例只差取整误差。
3. 先在全局有效值排序序列上取 `C` 个等距量化网格锚点，保证样本分位覆盖全量分布。
4. 用确定性的最近值替换在时间段之间重平衡，直到每段归档数严格等于配额；替换始终保持样本数为 `C`、ID 唯一，并保护全局最小值/最大值。
5. 对全量有效值和归档样本分别使用相同的线性插值分位算法计算 p50/p90/p99。
6. 用稳健中位数/MAD 阈值和尖峰段账目检查极端值是否仍在归档中；算法不按尖峰标签删除记录，也不允许先丢尖峰再补容量。

该方法是确定性的分层量化归档，不依赖随机种子的运行时采样结果；同一输入和同一二进制可复算相同哈希与偏差。
