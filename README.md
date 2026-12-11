# 术语候选窄微批次内核（termbatch）

面向协作翻译平台提交页的本地批处理内核：把并行术语查询按片段长度重排、
切成窄微批次送入固定权重匹配器，再严格回写到译者原始提交位置；同时给出
逐片段贡献、重复标识/空术语处置和可按请求回查的审计账目。

题面原文保存在 `docs/task-statement.md`，字段与输出契约见
`docs/contract.md`。

## 快速运行

```bash
# 1. 生成确定性基准、三倍、边界批次、匹配器参数、词表与独立单条参照
bash scripts/generate_data.sh

# 2. 单元测试
python3 -m unittest discover -s tests -v

# 3. 完整验收矩阵（3 档宽度 × 4 种重排 × 基准/三倍）
bash scripts/run_acceptance.sh

# 4. 单批运行并直接对齐参照
python3 -m termbatch run \
  --root data/base \
  --out artifacts/run-base \
  --microbatch-size 8 \
  --order ascending \
  --reference data/base/reference/reference_outputs.npz

# 5. 回查某条请求的候选、片段贡献与原始位置
python3 -m termbatch audit \
  --root data/base \
  --out artifacts/run-base \
  --request-seq 37
```

验收报告写入 `artifacts/acceptance_report.json`，摘要写入
`artifacts/result.json`。

## 内置数据

初始工作区只有题面 `README.md`，没有挂载随附批次/参数/参照文件。因此本工程
同时交付确定性生成器，按题面规格生成可复现资料：

| 档位 | 请求数 | 总片段 | 空术语 | 有效占比<30% | 重复标识出现数 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 基准 | 1600 | 121066 | 32 | 219 | 22 |
| 三倍 | 4800 | 365200 | 96 | 663 | 68 |
| 边界 | 48 | 2470 | 1 | 7 | 6 |

基准档包含单片段、全有效、低有效占比、空术语、重复标识和到达顺序完全
乱序的请求；三倍档保留同一生成规则并约扩至三倍。补齐位置使用随机“毒化”
片段 id 写入文件，但掩码为 0，用于证明补齐内容不参与打分。

若后续注入外部同名规格数据，`run` / `compare` / `audit` 的
`--requests`、`--params`、`--labels`、`--reference` 参数可直接指向外部文件；
TSV、JSONL、JSON 与 NPZ 适配器均支持常见字段别名。

## 验收结果

本机 WSL Ubuntu、Python 3.14、NumPy 2.5.5，24 个档位组合全部通过：

- 排名差异请求数：`0`
- 候选概率最大绝对偏差：`6.94e-17`（限 `2e-5`）
- 逐片段贡献合计相对偏差：`0.0`（限 `1e-6`）
- 错位/重复归属/空请求候选差错：均为 `0`
- 跨 `1/8/32` 三档宽度与 `source/ascending/descending/shards` 四种重排：
  排名差异 `0`、概率最大绝对偏差 `0.0`

资源（从读入到写完全部输出，`VmHWM` 峰值）：

| 档位 | 最大耗时 | 中位耗时 | 峰值 RSS |
| --- | ---: | ---: | ---: |
| 基准 | 0.299 s | 0.261 s | 60.65 MiB |
| 三倍 | 0.985 s | 0.810 s | 99.20 MiB |

三倍中位耗时约为基准的 `3.10×`，最坏档位比为 `3.30×`，均低于
`4.5×` 限制；两种基准组合（256 MiB/9 s 与 512 MiB/5.5 s）同时成立。

## 关键保证

- 输出按 `request_seq` 排序，每条请求恰好一次；到达顺序与提交序号错乱不影响
  回写位置。
- 空术语 `valid_len=0` 不产生候选、不进入排名统计，但仍保留唯一输出行和可追溯
  的 `empty` 处置。
- 重复 `request_id` 不合并、不覆盖；每个提交位置独立打分，审计列出同标识全部
  位置。
- 微批次固定补齐到全批最大有效长度，补齐权重为 0；宽度与重排只改变分组。
- 逐片段贡献写入 `contributions.npz`，且 `sum_i contribution(i,l)` 与全量单条
  参照的片段贡献总量一致。
- 每个请求的审计索引只有一行；逐片段明细由 `audit` 按需重算，不为全批无限
  留存。
- 结构错误（字段数、掩码、长度、越界 id、重复序号）带行号/请求序号报错，
  不静默丢弃。

## 目录

- `termbatch/schema.py`：TSV/JSON/NPZ 请求、参数、词表、参照适配与校验。
- `termbatch/matcher.py`：固定权重加性匹配器与 softmax。
- `termbatch/kernel.py`：重排、窄微批次、固定形状求和、贡献账目与输出。
- `termbatch/reference.py`：独立的逐请求单条、无补齐参照器。
- `termbatch/compare.py`：排名/概率/贡献比较与首个越界片段定位。
- `termbatch/audit.py`：按请求回查原始位置、排名与片段贡献。
- `termbatch/generate.py`：确定性数据、参数、词表与参照生成。
- `termbatch/acceptance.py`：宽度 × 重排 × 基准/三倍矩阵与资源判定。
- `tests/test_kernel.py`：解析错误、空术语、重复标识、补齐零贡献、乱序回写、
  分片不变性、审计一致性测试。

运行环境只需要 Linux、Python 3.9+ 与 NumPy；无网络、无 GPU、无其他第三方依赖。
