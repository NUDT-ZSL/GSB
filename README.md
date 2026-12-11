# INKernel — 印张通知分块接入与两档裁决内核

`INKernel` 把上游印张控制台送来的拼接通知流按任意字节块安全接入，产出逐通知
展开账目、预算截断位点、引用环路径、可直接入库/退回重发两档裁决，以及可查询的
退回依据。工程仅依赖 C++20 标准库、CMake 与 Linux/POSIX 常规设施。

协议、字段和位点定义见 [`docs/protocol.md`](docs/protocol.md)。

## 一键验收

```bash
./scripts/run_acceptance.sh
```

脚本会：

- 构建、运行 C++ 单元测试；
- 生成 2 万条/约 12.3 MiB 基准流与 6 万条/约 36.8 MiB 扩展流；
- 对逐字节、magic 中部、UTF-8/转义内部、长短块突发四种到达方式逐字段对账；
- 用独立 Python 参照复核全部账目、预算位点与环路径；
- 用生成语料真值复核预算命中、环路径、截断隔离与入库率；
- 运行 16 KiB 与 64 KiB 分块基准，校验吞吐、p99、最长块与峰值 RSS 的组合界限。

成功时最后输出 `ACCEPTANCE_OK`。

## 本机验收结果

当前环境的 Release 构建结果：

| 指标 | 基准 2 万条 | 扩展 6 万条 |
|---|---:|---:|
| 原始字节 | 12,284,759 | 36,845,758 |
| 16 KiB 分块吞吐 | 103.7 MiB/s | 109.9 MiB/s |
| 64 KiB 分块吞吐 | 111.5 MiB/s | 107.1 MiB/s |
| 峰值 RSS | 48,004 KiB | 65,136 KiB |
| 16 KiB 单块 p99 / 最长 | 0.209 / 0.84 ms | 0.225 / 6.17 ms |
| 64 KiB 单块 p99 / 最长 | 0.876 / 1.09 ms | 0.940 / 6.62 ms |
| 预算命中正确率 | 60/60 | 177/177 |
| 环路径一致率 | 116/116 | 344/344 |
| 误标环 | 0 | 0 |
| 良构直接入库率 | 19720/19720 | 59180/59180 |
| 连带退回 | 0 | 0 |
| 总体直接入库率 | 98.60% | 98.63% |

扩展流相对基准流 RSS 为 `1.36x`，吞吐比值为 `1.06x`。四种分块方式在两档规模上均与
整段读取账目逐字段一致。

## 构建与命令

```bash
cmake -S . -B build \
  -DCMAKE_CXX_COMPILER=/usr/bin/g++-15 \
  -DCMAKE_BUILD_TYPE=Release
cmake --build build -j

# 整段一次读入：作为逐字段参照（不作为生产分块时延口径）
./build/inkernel analyze data/generated/baseline.ink --whole \
  --ledger out/whole.json

# 16 KiB 小块接入并输出退回/入库清单
./build/inkernel analyze data/generated/baseline.ink --chunk-size 16384 \
  --ledger out/ledger.json \
  --returns out/returns.jsonl \
  --ingest out/ingest.jsonl

# 基准测试
./build/inkernel bench data/generated/triple.ink --chunk-size 16384
```

`--chunk-plan <file>` 接受每行一个十进制块长；`--bytewise` 表示 1 字节一块。
`--max-depth`、`--max-members`、`--max-expanded-bytes`、`--max-frame-bytes` 可覆盖
默认预算。

## 账目与裁决

每条通知输出：

- 通知序号、`message_id`、印张/订单归属与源字节区间；
- 声明层深、实际层深、成员总数、单对象最大成员数；
- 规范展开值及其 UTF-8 字节数；
- `budget_hits`：深度、成员、体积三类预算各自的类别、层级和绝对字节位点；
- `cycle.on_cycle`、`cycle.reaches_cycle`、完整 `cycle.path`；
- 显式 `shape`：`normal`、`empty_params`、`single_member`；
- `duplicate_id`、`truncated`、`malformed`；
- `verdict`：`direct_ingest` 或 `return_for_resend`；
- 退回原因及可定位的层级/字节区间。

坏帧只终止自身。截断帧后的下一份可验证帧会在其 magic 处重新同步；空对象、
单成员对象和重复标识都有显式记录，不静默跳过。

## 设计要点

- 帧长 + CRC + payload 结构三重检查，使切块方式不影响语义。
- 参数展开使用有界递归扫描；超预算仍完成结构诊断并可回溯截断位点。
- 引用图为单出边函数图，增量链解析只标记真实环与明确环依赖。
- 分块时延使用 1 微秒直方图，逐字节分块不保存逐块记录。
- 逐通知文本使用 32 MiB 首块 + 4 MiB 后续块文本池，降低分配抖动与容量碎片。

## 代码布局

```text
include/ink/        公共类型、解析、会话与报告接口
src/json.cpp        JSON 展开、预算位点与 CRC
src/kernel.cpp      流式重组、重同步、引用环与裁决
src/report.cpp      JSON/JSONL 账目
src/main.cpp        CLI 与分块投递
tests/test_core.cpp 单元测试
tools/              语料生成、分块计划、独立 oracle 与校验器
scripts/            一键验收
```
