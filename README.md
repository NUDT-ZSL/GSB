# Bird Ringing Stream XML Merger

面向野外鸟类环志台账的 C++20 流式 XML 合并内核。它把任意网络切块下到达的
UTF-8 XML 字节流增量解析为逐条环志记录，合并同一 `<description>` 中的普通文本、
CDATA 与内联元素文本，保留注释、处理指令、来源类型、绝对字节区间和挂起片段，
并对截断、CDATA 未闭合、结束标签不匹配、非法字符、非法实体和未定稿标记给出
只作用于当前记录的结论。

工作区初始只包含题面，没有随班 XML 与参照文件；因此本工程同时提供固定种子
语料生成器、独立 Python 整段 Oracle、逐条对账器、GoogleTest 用例和一键验收。
同一个 `brm parse` 也可以直接处理业务方后续下发的真实 XML。原题面归档在
[`docs/task-statement.md`](docs/task-statement.md)。

## 一键验收

```bash
./scripts/run_acceptance.sh
```

脚本会使用 `/usr/bin/g++-15`（可用 `CXX=...` 覆盖）和 CMake 构建，运行 CTest/
GoogleTest，生成基准、三倍、边界和故障语料，执行独立 Oracle 对账、四类切分、
挂起片段对应、故障隔离、差异定位探针以及性能/内存门限。完整结果写入：

- `artifacts/acceptance/acceptance_report.json`：87 项检查的机器可读总报告
- `artifacts/acceptance/summary.txt`：人读摘要
- `artifacts/acceptance/comparison-*.json` 与 `mismatches-*.jsonl`：逐模式对账
- `artifacts/acceptance/pending-correspondence.json`：挂起片段一一对应结果
- `artifacts/acceptance/bench-base.json`、`bench-triple.json`：性能与 `VmHWM`
- `artifacts/acceptance/logs/`：各命令日志

最近一次本机完整运行结果为 `ACCEPTANCE PASS`。基准语料约 10.0 MiB、2200 条记录、
7600+ 个 CDATA 段；三倍档约 30.0 MiB、6600 条。实测 burst 合并吞吐约
90–105 MiB/s（门限 6 MiB/s），描述闭合到结论的 p99 约 0.05–0.07 ms（门限 8 ms），
业务进程峰值 RSS 约 4.6 MiB，三倍/基准 RSS 比约 1.00（门限 192 MiB、1.5 倍）。

## 构建与测试

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER=/usr/bin/g++-15 \
  -DCMAKE_PREFIX_PATH=/tmp/gtest-local/usr
cmake --build build --parallel "$(nproc)"
ctest --test-dir build --output-on-failure
./build/brm_tests
```

当前环境的 PATH 中 `g++` shim 指向已不存在的中继工具链，因此脚本默认直接使用
`/usr/bin/g++-15`。若系统已安装 GoogleTest，不需要 `/tmp/gtest-local` 前缀；
CMake 会使用标准 `find_package(GTest)`。

## CLI

### 生成确定性语料

```bash
./build/brm generate --profile base \
  --out artifacts/corpus/bird-ringing-base.xml \
  --manifest artifacts/corpus/bird-ringing-base.manifest.json
./build/brm generate --profile triple \
  --out artifacts/corpus/bird-ringing-triple.xml
./build/brm generate --profile edge --out artifacts/corpus/edge-valid.xml
./build/brm generate --profile faults --out artifacts/corpus/faults.xml
```

`base` 覆盖纯文本、单 CDATA、CDATA 位于首尾、多次切换、空描述、密集交替、
注释/PI/内联元素、CRLF、行首缩进、实体、中文鸟种和 `🐦🪶♂♀℃±×→` 等符号。
`faults` 在合法记录之间插入七类确定性故障，最后一条为真实尾部截断。

### 流式解析与四类切分

```bash
./build/brm parse \
  --input artifacts/corpus/bird-ringing-base.xml \
  --mode byte \
  --out work/base-byte.jsonl \
  --summary work/base-byte.summary.json

# mode: whole | byte | tag-mid | utf8 | burst | fixed | probe
./build/brm parse --input file.xml --mode tag-mid --out result.jsonl
./build/brm parse --input file.xml --mode utf8    --out result.jsonl
./build/brm parse --input file.xml --mode burst   --out result.jsonl
```

- `byte`：逐字节送入。
- `tag-mid`：在标签/CDATA/注释等词法单元中点切分。
- `utf8`：在多字节 UTF-8 首字节后切分。
- `burst`：`1/3/7/.../64KiB` 与大块交替的到达节奏。
- `probe`：在 CDATA 标记、注释边界、`?>` 和 UTF-8 字符内设置确定性切点，
  并通过 `--pending-trace` 输出每个到达边界的挂起清单。

故障恢复模式显式开启：

```bash
./build/brm parse --input artifacts/corpus/faults.xml \
  --mode byte --recover-malformed --out faults-byte.jsonl
```

默认解析器严格遵循 XML 词法；`--recover-malformed` 启用面向接入台账的
断链重同步，用于缺少 `]]>`、描述/记录未闭合等业务故障隔离。该选项不会改变
合法 XML 的合并口径。

### 性能基准

```bash
./build/brm bench --input artifacts/corpus/bird-ringing-base.xml \
  --mode burst --repeat 5 --out artifacts/acceptance/bench-base.json
```

吞吐分母为送入合并器的输入字节；`p99_finalize_ms` 只统计从 `</description>`
闭合后构建该记录结论的耗时。RSS 优先读取 `/proc/self/status` 的 `VmHWM`，
避免重型验收父进程 fork 后 `getrusage` 高水位的计量干扰。

### 独立 Oracle 与对账

```bash
python3 tools/reference_oracle.py \
  --input artifacts/corpus/bird-ringing-base.xml \
  --out work/reference-base.jsonl
python3 tools/compare_records.py \
  --reference work/reference-base.jsonl \
  --actual work/base-burst.jsonl \
  --mismatches artifacts/acceptance/mismatches-base-burst.jsonl \
  --report artifacts/acceptance/comparison-base-burst.json
```

对账器按 `record_id` 对齐，比较路径、文本、来源序列、字节区间和来源明细；
文本不一致时输出零基 UTF-8 字节偏移 `first_diff_byte`。

## 输出契约

每条记录输出一行 JSONL，主要字段：

- `record_id`、`observation_point`、`ordinal`：业务标识、观测点和流内序号。
- `path`：业务 XPath，例如 `/bird-ringing-batch/record[12]/description`。
- `xpath`：始终带同名字段位置，例如
  `/bird-ringing-batch[1]/record[12]/description[1]`。
- `record_range`、`description_range`、`content_range`、各来源 `range`/
  `token_range`：全部为流内绝对左闭右开字节区间。
- `merged_text`：同一描述的一条定稿逻辑文本。当前口径按文档顺序合并直接
  普通文本、CDATA 内容和内联子元素自身文本；注释与处理指令只作为来源/中断
  事件，不贡献文本。
- `source_sequence`：全部词法来源序列，可取
  `plain_text`、`cdata`、`comment`、`processing_instruction`、`inline_element`。
- `merge_source_sequence` 与 `merge_source_ranges`：实际拼入 `merged_text`
  的来源及其内容区间。
- `sources`：逐段文本、解码后内容、区间、路径、属性和稳定挂起 ID。
- `resolved_pending_ids`：该记录已收敛的挂起片段 ID。
- `status/verdict/reason_code/reason_category/diagnostics/tail_truncated`：
  入账结论与原因类别。
- `finalize_ns`：闭合到结论的计时；跨运行对账时忽略该字段。

文本语义：

- CDATA 起止标记不计入内容；CDATA 内的 `<`、`>`、`&amp;`、`&#x...;`
  等字样按原字符保留，不展开实体、不解析标记。
- 普通文本按 XML 语义解码五个预定义实体和十进制/十六进制字符引用。
- 普通文本与 CDATA 均按 XML 行尾规则把 `CRLF`/独立 `CR` 归一为 `LF`；
  空格、制表符和行首缩进逐字符保留，不做 trim 或空白折叠。
- UTF-8 多字节字符可以跨任意块边界；解析器保存原始字节段，在记录定稿时
  整体解码，不会在字符中间截断或产生替换字符。

结论类别：

| 状态 | 原因码 | 含义 |
|---|---|---|
| `READY/FINALIZABLE` | 空 | 可写入当日观测台账 |
| `RESEND/NEED_RESEND` | `E_DESCRIPTION_PENDING_MARKER` | 含 `【待补】`、`TODO`、`{{PENDING}}` 等未定稿标记 |
| `RESEND/NEED_RESEND` | `E_DESCRIPTION_UNCLOSED` | 描述在记录结束前未闭合 |
| `RESEND/NEED_RESEND` | `E_CDATA_UNCLOSED` | CDATA 缺少 `]]>`，恢复模式下重同步 |
| `INCOMPLETE/UNCONVERGED` | `E_DESCRIPTION_UNCLOSED` | 流尾最后一条记录截断 |
| `REJECT/REJECTED` | `E_END_TAG_MISMATCH` | 结束标记与当前元素不匹配 |
| `REJECT/REJECTED` | `E_ILLEGAL_XML_CHARACTER` | 含 XML 非法控制字符或非法 UTF-8 |
| `REJECT/REJECTED` | `E_XML_ENTITY_INVALID` | 实体引用未知或格式错误 |
| `REJECT/REJECTED` | `E_RECORD_ID_MISSING` | 无法定位记录编号 |

错误结论只附着在对应 `record_id`；状态机在标签栈和记录边界上恢复，前后合法
记录仍按同一 Oracle 逐字符一致。尾部截断记录输出 `INCOMPLETE`，不会把部分
文本冒充完整描述。

## 需求对应

- 四类切分与零差异：`tools/verify_acceptance.py` 对 base/edge 运行
  `whole/byte/tag-mid/utf8/burst/probe`，并用独立 Python Oracle 全字段对账。
- CDATA/实体/换行/缩进：GoogleTest 精确断言和 edge 语料逐记录比对覆盖。
- 注释、PI、内联元素与挂起清单：`source_sequence`、`pending-correspondence.json`
  和 `brm_tests` 的跨标记/多字节/注释切点测试覆盖。
- 吞吐与 p99：`brm bench` 与报告中的 5 次/3 次重复分布；门限在验收器中强制断言。
- 内存与三倍扩展：独立流式 bench、`VmHWM` 和三倍 RSS 比例断言。
- 故障隔离与尾部未收束：`faults.xml` 七类故障在四种切分下检查状态码，
  七个相邻合法记录与独立合法子集 Oracle 比对。
- 可复算性：固定种子生成器、确定性 JSONL、重复 burst 运行对账。
- 差异定位：`compare_records.py` 输出记录 ID、观测点、字段、来源下标和首个
  UTF-8 差异字节；验收器含故意变异探针。

## 目录

```text
CMakeLists.txt
scripts/run_acceptance.sh
include/brm/          公共模型、XML 文本工具、JSON、流式合并器、生成器接口
src/                  状态机、实体/UTF-8、JSONL、确定性语料生成器
tools/brm_main.cpp    generate/parse/bench CLI
tools/reference_oracle.py   独立整段 Python 参照
tools/compare_records.py    逐记录对账与首差异字节定位
tools/verify_acceptance.py  87 项端到端验收
tests/test_merger.cpp       GoogleTest 用例
docs/task-statement.md      原题面归档
artifacts/acceptance/       报告、对账、性能和挂起证据
```
