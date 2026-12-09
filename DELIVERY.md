# 海洋滑翔机流式归属内核 · 交付说明

本工作区交付一个仅依赖 C++17 标准库的流式多文档归属内核、可运行示例、固定种子混流生成器、
独立整段真值解析器、四类切分核对器、挂起边界预言、异常套件和本地基准/验收编排。

一键复跑：

```bash
./run_all.sh
```

该脚本会选择可用的 `/usr/bin/g++`（当前 PATH 中 `~/.local/bin/g++` 是指向已失效旧工具链的包装器），
使用 CMake 构建 Release 版本、运行单元测试，然后执行 `scripts/run_acceptance.py`。
最终产物：

- `reports/acceptance_summary.json`：四类切分 × 两档文档数的机器可读摘要与闸门结果；
- `reports/VERIFICATION_REPORT.md`：人读验收报告；
- `build/acceptance/accounts/`：真值、四类实际账目、对照报告和每进程统计；
- `build/acceptance/pending/`：每个分块边界的挂起对象核对报告；
- `build/acceptance/edge/`：四类异常输入；
- `build/acceptance/bench/`：C++ 原始基准 JSON。

## 目录结构

- `include/ocean/types.hpp`：账目记录、挂起视图、Sink、JSON/RSS 工具声明；
- `include/ocean/attribution.hpp`：`StreamingAttributor` 增量状态机与 `ChunkScheduler`；
- `src/attribution.cpp`：跨块字节状态机、UTF-8/转义保持、文档标记匹配、文件流水线；
- `include/ocean/reference.hpp` / `src/reference.cpp`：独立整段递归参考解析器与真值；
- `src/dataset_gen.cpp`：固定种子生成基线 6 文档（约 4.71 MiB）和三倍 18 文档（约 14.14 MiB）；
- `src/checks.cpp`：逐边界挂起核对与 15 个异常场景；
- `src/benchmark.cpp`：整段参考、四类切分吞吐和逐块 p99 测量；
- `src/cli.cpp`：`generate` / `truth` / `process` / `pending-check` / `edge-check` / `bench` 命令；
- `examples/stream_example.cpp`：库 API 可运行示例；
- `tests/test_kernel.cpp`：二分全切分、逐字节、零块、截断挂起、标记归属和多字节键测试；
- `scripts/compare_accounts.py`：独立 JSONL 账目对照器；
- `scripts/query_account.py`：按文档序号/层深/键文本回溯账目；
- `scripts/run_acceptance.py`：端到端验收与摘要生成。

## 混流格式与位置口径

任务自建格式为 `ocean-glider-campaign/v1`：

- 每份文档是一个 UTF-8 JSON 对象，包含嵌套对象、数组、转义字符串、原始多字节键值和
  `namespace:field` 形式的命名空间前缀；
- 文档之间允许空格、制表符、CR/LF 与可选空行；
- 文档结束标记固定为 `@@OCEAN_DOC_END@@`，可跨块到达；
- 所有偏移均为相对整条混流起点的零基字节偏移；
- `key_start/key_end` 是包含两侧引号的半开 token 区间，`key_content_start/key_content_end`
  是引号之间的原始内容区间；
- `depth` 是容器栈层深：根对象为 1，对象和数组每进入一层加 1；
- 直接对象成员使用该成员键区间，`key_role="member"`；
- 数组元素对象没有独立成员键时，继承所属数组字段的键区间，`key_role="array_element"`，
  并在 `key_path` 中给出如 `$/观测样本/0` 的元素路径；
- 根对象的键区间为空 `[open_offset, open_offset)`，`key_role="document_root"`；
- 正常闭合对象 `end_type="brace"`；EOF 时仍未收束的对象由 `finish()` 输出为
  `end_type="eof"`，`close_offset=null`。

这些口径同时写入 `build/acceptance/campaign/data/manifest.json` 和验收摘要。

## 四类切分

内核不依赖特定切块长度，任意边界都保持绝对偏移和词法状态。验收使用的确定性计划为：

| 模式 | 计划 |
|---|---|
| `byte` | 每块 1 字节，覆盖最坏跨块状态；挂起核对检查全部 4,713,789 / 14,139,504 个字节边界 |
| `half_label` | 固定种子 LCG 生成长度 1–32 字节的标签级碎片，高频切断引号键、命名空间和转义序列 |
| `utf8_break` | 块首位于多字节引导字节时在字符内部下刀；其余使用 32–159 字节确定性块 |
| `burst_large` | 每 11 块出现一个 1–16 字节突发小块，其余为 128 KiB–640 KiB 大块 |

此外，单元测试对富样本的每一个二分切点（含切点为 0 和总长）都比较内核与整段参考；
ASan/UBSan 构建下单元测试和异常套件均通过。

## 常用命令

```bash
# 构建与测试
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=/usr/bin/g++
cmake --build build -j"$(nproc)"
ctest --test-dir build --output-on-failure

# 生成数据
./build/ocean_cli generate --root build/demo --seed 20261209 \
  --baseline-docs 6 --target-kib 768

# 整段真值
./build/ocean_cli truth \
  --input build/demo/data/baseline.stream \
  --records build/demo/truth.jsonl --pending build/demo/truth-pending.jsonl

# 四类真实切分处理
for mode in byte half_label utf8_break burst_large; do
  ./build/ocean_cli process \
    --input build/demo/data/baseline.stream --mode "$mode" \
    --records "build/demo/actual-$mode.jsonl" \
    --pending "build/demo/pending-$mode.jsonl" \
    --stats "build/demo/stats-$mode.json"
done

# 外部逐条对照
python3 scripts/compare_accounts.py \
  --actual build/demo/actual-byte.jsonl \
  --truth build/demo/truth.jsonl \
  --actual-pending build/demo/pending-byte.jsonl \
  --truth-pending build/demo/truth-pending.jsonl

# 按文档和层深回溯
python3 scripts/query_account.py \
  --accounts build/acceptance/accounts/baseline/actual-burst_large.jsonl \
  --doc 0 --depth 4 --key-contains 姿态

# 可运行库示例（内嵌两文档、2 字节切分和零长度块）
./build/ocean_example
```

库调用方式见 `examples/stream_example.cpp`：构造 `AccountSink`，创建
`StreamingAttributor`，任意次数调用 `feed(ptr,len)`，最后调用 `finish()`；
`collectPendingIdentities()` / `collectPending()` 可在任意块边界取得挂起对象。

## 验收结果口径

最近一次 `./run_all.sh` 的机器可读结果以 `reports/acceptance_summary.json` 为准；
人读表格见 `reports/VERIFICATION_REPORT.md`。该次固定种子运行中：

- 两档输入分别为 4,713,789 和 14,139,504 字节，均不少于 4 MiB；
- 四类切分的逐对象完整账目与整段真值差异为 0；基线 18,240 条、三倍档 54,681 条；
- 逐边界挂起核对合计检查超过 2,022 万个边界，漏报/误报为 0；
- 15 个异常场景（中途 EOF、末文档缺标记、连续零块、单块整文档、标记前缀截断等）全部零差异，
  已收束记录构成真值前缀，偏移均在输入范围内；
- 所有模式 p99 单块耗时均不超过整段参考单文档平均耗时的 1.3 倍；
- 稳态 `burst_large` 加速比在两档均高于 1.5 倍；
- 独立 `ocean_cli process` 的 `VmHWM` 峰值 RSS 约 4–5 MiB，远低于
  `6 × 最大单文档 + 48 MiB`（本批上限约 53,758 KiB）；
- 基线到三倍档的各模式 RSS 增幅不超过约 2%，远低于 15%。

性能计时随共享机器负载变化；流字节、生成清单和账目在固定种子下确定性可复算。
验收脚本保留每次基准的原始运行值、中位数、p99 多次运行值和 RSS，不使用内核自证摘要。
