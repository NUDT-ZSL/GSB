# 指标对齐与归因组件使用说明

本地、可重复运行的多实验训练指标流对齐与归因组件。仅依赖 Python 3 标准库与
NumPy；SQLite 使用标准库 `sqlite3`，无需任何外部服务或容器。

## 目录结构

- `metricalign/`：组件包
  - `ingest.py`：清单解析与归一化（重复 ID、空序列、非法时间戳、乱序/重复步号、缺失通道）
  - `alignment.py`：统一步号轴/逻辑时间轴映射、公共逻辑时间刻度、评估事件分段、插值
  - `downsample.py`：保序降采样（峰值/拐点/评估窗口强制保留 + 预算内贪心补点）与账目
  - `anomalies.py`：滑窗识别指标回退、训练不稳定、评估缺失三类异常
  - `compare.py`：按数据版本分组的逐段面积差/均值差、bootstrap 置信区间与归因
  - `ranking.py`：推荐运行排序与不可比实验排除
  - `storage.py`：SQLite 持久化、按实验/按版本回读、逐字节校验、增量原语
  - `pipeline.py`：全量与增量编排
  - `cli.py` / `__main__.py`：命令行入口
- `samples/generate_samples.py`：固定种子（`SEED=20261201`）合成数据生成器
- `tests/test_pipeline.py`：`unittest` 验收测试
- `run_metricalign.py`：根目录便捷入口

## 1. 环境确认

```bash
python3 -c "import sys, numpy, sqlite3; print(sys.version.split()[0], numpy.__version__, sqlite3.sqlite_version)"
```

## 2. 生成固定种子样例

```bash
python3 samples/generate_samples.py
```

产物：

- `samples/metric_manifest.sample.json`：5 个电子合同印章识别实验，覆盖 10 步频与分钟
  采样、两个数据版本、超参数复用、注入的回退/不稳定/评估缺失、重复步号、乱序与缺失通道。
- `samples/invalid_manifest.sample.json`：含重复 ID、非法时间戳、空序列的错误清单。

## 3. 运行命令行

```bash
python3 -m metricalign \
  --manifest samples/metric_manifest.sample.json \
  --budget 24 \
  --db artifacts/metrics.sqlite \
  --report artifacts/report.json
```

参数：

- `--manifest`：指标清单 JSON 路径
- `--budget`：每条曲线采样预算（保留点数上限，需 >= 2）
- `--db`：输出 SQLite 数据库路径
- `--report`：报告输出路径（规范 JSON；同目录额外生成 `.txt` 人类可读摘要）
- `--eval-window`：评估事件前后强制保留窗口（逻辑时间单位，默认 1.0）
- `--full-rebuild`：忽略库内已有内容，从零全量重建
- `--no-verify`：关闭 SQLite 回读逐字节校验（默认开启）

## 4. 退出码（稳定业务错误码）

| 退出码 | code | 触发情形 |
| --- | --- | --- |
| 0 | `OK` | 成功 |
| 2 | `ERR_DUPLICATE_EXPERIMENT_ID` | 清单出现重复实验标识 |
| 3 | `ERR_BAD_TIMESTAMP` | 非法时间戳（非数值/非有限/随步号倒退） |
| 4 | `ERR_EMPTY_METRICS` | 实验指标序列为空 |
| 5 | `ERR_MANIFEST` | 清单结构非法、步号非整数、通道值非法等 |

错误以单行 JSON 写到 stderr，进程以对应整数退出码结束。

## 5. 归一化规则（显式）

- 乱序步号：按步号升序重排，并在 `reordered_steps` 记录重排数量。
- 重复步号：last-write-wins 合并，缺失通道在合并时补齐，步号记入 `duplicate_steps`。
- 缺失通道：以 `null` 占位，通道名记入 `missing_channels`，插值锚点跳过该点。
- 时间倒退：采用累计最大值纠正并在 `time_corrections` 留痕；非法时间戳直接报错。

## 6. 降采样账目与异常

每个实验每个通道输出 `original_count`、`kept_count`、强制点/补点下标、
`budget_overflow`（强制点超预算时全部保留并显式标记）以及 `dropped_intervals`
（丢弃区间的步号、时间与点数，点数之和恒等于原始减保留）。

异常区间带 `type`（`regression` / `instability` / `eval_missing`）、所在 `segment`、
`channel`、起止步号/时间与 `evidence` 触发依据。

## 7. 增量更新语义

以归一化实验内容的 sha256 为指纹：

- 未变化实验的产物直接从 SQLite 回读复用；
- 新增/变更/删除实验只令其所属数据版本进入 `dirty_data_versions`；
- 差异表按脏版本替换，未涉及版本的 `canonical_json` 行保持不变；
- 推荐排序随受影响实验重算，算法与全量一致，相同输入下与从零重跑逐项相等。

逐字节一致性依赖 `canonical`（`sort_keys` + 紧凑分隔符的 UTF-8 JSON），回读校验在
每次运行默认执行。

## 8. 运行测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖统一轴映射、保序峰值/拐点/评估窗口保留、三类异常、分组差异与归因、
不可比排除、SQLite 回读逐字节一致，以及增量与全量逐项相等。

