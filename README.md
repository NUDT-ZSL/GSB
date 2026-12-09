# 庭审速记交换消息跨块采信内核

零第三方依赖的 C++17 流式处理程序。它把连续排列的多个 JSON 顶层对象按任意字节切分送入同一个增量状态机，输出每个字段的还原值、类型、最终采信结论、绝对字节区间、拒绝依据，以及需重发清单和有界审计记录。

题面原文归档在 [`docs/TASK_PROMPT.md`](docs/TASK_PROMPT.md)。一键验收会生成固定种子语料、独立 Python 整块参考、四类切分比对、双块大小重复一致性、50 MiB 性能矩阵和 50→150 MiB 内存复测；完整结果见 [`reports/acceptance.md`](reports/acceptance.md) 与 [`reports/acceptance.json`](reports/acceptance.json)。

## 快速开始

```bash
# 构建并运行完整验收（生成约 200 MiB 语料和若干中间产物，约数分钟）
./run_all.sh

# 只跑构建、边缘样本、截断、配额与审计；跳过 50/150 MiB 规模门槛
./run_all.sh --quick

# 或仅构建
make build
./build/court-stream selftest
```

环境要求为 Linux/WSL Ubuntu、C++17 编译器和 Python 3（验收脚本与独立参考器使用 Python 标准库）。主程序 `court-stream` 和性能驱动 `court-bench` 只依赖 C++ 标准库。

## 处理使用方样本

```bash
./build/court-stream process \
  --input /path/to/court-stream.json \
  --mode fixed \
  --block-size 65536 \
  --fields out/fields.jsonl \
  --audit out/audit.jsonl \
  --resend out/resend.jsonl \
  --rejections out/rejections.jsonl \
  --metrics out/metrics.json
```

切分模式：

- `fixed`：按 `--block-size` 连续读取，适用于两种块大小重复运行。
- `byte`：每次向状态机送入 1 字节，覆盖逐字节切分。
- `escape_mid`：内容感知切分，在 JSON 字符串反斜杠/转义序列中部落块。
- `utf8_mid`：在多字节 UTF-8 首字节后落块，使续字节跨块。
- `burst`：确定性交替 1–256 字节短块与 256 KiB–1 MiB 长块。

所有位置均为相对原始输入流的零基半开区间 `[start_byte, end_byte)`，与块大小和切分位置无关。

## 独立整块参考与比对

```bash
python3 tools/court_reference.py \
  --input /path/to/court-stream.json \
  --output out/reference.jsonl \
  --resend-output out/reference-resend.jsonl

python3 tools/compare_records.py \
  --actual out/fields.jsonl \
  --reference out/reference.jsonl \
  --report out/compare.json

# 两种块配置的重复运行互比
python3 tools/compare_records.py \
  --actual out/config-a.fields.jsonl \
  --other out/config-b.fields.jsonl \
  --report out/repeat-compare.json
```

`tools/court_reference.py` 一次性读取完整流，使用独立扫描器和 Python JSON 字符串解码产生参考；`tools/compare_records.py` 流式逐行比较对象序号、字段序号、路径、值、类型、键区间、值区间、证据区间、结论和原因码，并在报告中给出首个可定位差异。

## 输出契约

`fields.jsonl` 每行一个 `court-field-record/v1`：

| 字段 | 含义 |
| --- | --- |
| `object_index` | 顶层对象序号，从 1 开始 |
| `field_index` | 该顶层对象内字段序号，从 1 开始 |
| `path` | 点路径与数组下标，如 `speaker.name`、`tags[2]` |
| `value_type` / `lexical_type` | JSON 类型及数字词法类别 |
| `value` | 还原后的 JSON 值；合法数字保留原始词法作为 JSON 数字 |
| `raw_lexeme` | 字段值的原始词法/字符串 token |
| `key_start_byte` / `key_end_byte` | 对象键 token 区间；数组元素为 `null` |
| `start_byte` / `end_byte` | 字段值完整区间 |
| `evidence_start_byte` / `evidence_end_byte` | 拒绝依据或完整词法依据区间 |
| `verdict` | `accepted`、`rejected`、`resend_required` |
| `reason_code` / `reason` | 机器可读原因与说明 |

结论规则：

- 字符串只有在闭合引号且转义/Unicode 代理对完整后才采信；跨块保存转义状态、`\uXXXX` 计数和 UTF-8 续字节。
- 数字只有在遇到真实词法终止符或流末尾并完成严格文法检查后才产生结论；扫描到 `1e`、`1E+`、`012`、`-007`、`123abc`、`1e3x`、`1.` 等完整候选时分别给出 `exponent_missing_digits`、`leading_zero`、`trailing_non_separator`、`invalid_fraction` 等拒绝码和证据区间。
- 流末尾仍未完成的转义/指数给出 `resend_required`，重发区间只覆盖该未完成字段，不扩大到相邻已完整字段。
- 空对象输出 `empty_object` 重发项；空数组按完整 JSON 值采信。
- `resend.jsonl` 默认按每千条消息 20 条封顶；超出时保留最早出现的候选。
- `audit.jsonl` 是每千条消息 50 条的最新结论环，超出后丢弃最旧条目；可用 `./build/court-stream audit-read --audit audit.jsonl --object 1000 --path empty` 回读。

## 性能与内存测量

```bash
./build/court-bench \
  --input build/corpus/court-50mb.stream \
  --mode all --repeat 3 \
  --output build/acceptance/bench-50.json
```

`court-bench` 使用与主程序相同的解析器和四类切分器，计时每次 `feed` 调用并维护 1 µs 分箱直方图与精确最大值；它使用计数 Sink，不把大型 JSONL 序列化计入内核吞吐。`court-stream --metrics` 则记录包含完整 JSONL 输出和逐块采样的进程墙钟、`VmHWM` 和时延直方图。

最近一次完整验收在本机（Ubuntu 26.04、24 核、`/usr/bin/g++` 15.2、`-O3`）的实测结果：

| 切分 | 内核吞吐 | p95 块时延上界 | 最大块时延 |
| --- | ---: | ---: | ---: |
| `byte`（52,429,208 个 1 字节块） | 98.02 MiB/s | ≤ 0.001 ms | 0.330 ms |
| `escape_mid` | 119.42 MiB/s | ≤ 0.021 ms | 0.326 ms |
| `utf8_mid`（11,273,049 个跨字符块） | 121.84 MiB/s | ≤ 0.001 ms | 0.312 ms |
| `burst`（164 个长短交替块） | 149.36 MiB/s | ≤ 5.976 ms | 6.589 ms |

资源与一致性：

- 50 MiB 语料含 76,157 个顶层对象、1,218,829 个字段；四类切分各与整块参考比较，差异数均为 0。
- 两种块大小（4096 与 131072）重复运行的 `fields.jsonl` SHA-256 完全相同，审计与重发文件也相同。
- 50 MiB 进程峰值 RSS 为 7,260 KiB（7.09 MiB）；150 MiB 为 8,732 KiB（8.53 MiB），增幅 1.203x，低于 1.4x 且远低于 256 MiB。
- 1000 条消息的配额样本产生 3000 个字段且全量一致；重发清单恰好保留最早 20 项（对象 1–20），审计环保留最新 50 条（全局序号 2951–3000）。
- `tests/test_fuzz_cuts.cpp` 对包含多层转义、Unicode、代理对、多字节字符和非法数字的样本运行 500 组随机切分，逐字段和重发项与整块解析完全一致。

这些数字是当前容器内的可复现实测；`reports/acceptance.json` 保存机器可读完整检查项和环境信息。最终重跑会以最新源码刷新该报告。

## 目录结构

- `src/court_parser.h`：任意切分增量 JSON 状态机、数字文法、转义/UTF-8 状态、记录与时延直方图。
- `src/court_processor.cpp`：`process`、`selftest`、`audit-read` CLI、JSONL 输出、有界审计/重发和 metrics。
- `src/court_bench.cpp`：四类切分性能与块时延驱动。
- `tools/generate_corpus.py`：固定种子边缘、截断、配额、50/150 MiB 语料生成器。
- `tools/court_reference.py`：独立整块参考扫描器。
- `tools/compare_records.py`：流式逐字段/重复运行比较器。
- `tools/run_acceptance.py`：端到端验收编排和报告生成。
- `scripts/build.sh`、`Makefile`、`run_all.sh`：构建与一键入口。
- `tests/test_fuzz_cuts.cpp`：随机边界模糊等价测试；`court-stream selftest` 提供内置关键断言。

## 实现边界

程序面向题面定义的连续 JSON 对象字节流，支持嵌套对象/数组、重复路径按出现顺序记录、标准 JSON 字符串转义、代理对、裸 UTF-8、超长字段和刻意构造的非法数字词法。它不依赖网络、第三方库或外部服务；所有输出位置都是绝对流偏移。
