# ttsub — 庭审双语字幕稳定分组归属内核

`ttsub` 是一个仅依赖 C11 标准库的原生分组归属内核，面向庭审速记交换端的高频批处理调用。它把双通道字幕事件按“说话轮次 + 语言 lane”归组，在组内使用不可变源序号做全序稳定排序，合并修订与取消条目，输出逐片段归属、裁决和审计依据，并提供 append-only JSONL 账本跨会话回读。

题面原始说明归档在 `docs/TASK_PROMPT.md`；字段与裁决口径见 `docs/SPEC.md`；本机实测结果见 `reports/acceptance.json` 与 `reports/acceptance.md`。

## 快速构建

```bash
./build.sh
# 或在工具链 PATH 被旧包装脚本干扰时显式指定系统编译器：
make CC=/usr/bin/gcc clean all
python3 tests/test_contract.py
```

构建产物：

- `build/libttsubtitle.a`：可链接的 C 内核静态库，公共 ABI 见 `include/tt_subtitle.h`。
- `build/ttsubtitle`：单批处理、清单批处理和账本回读 CLI。
- `build/tt_bench`：3000 批以上的快速/朴素基准与固定批次重复探针。

环境只需 `gcc`/`clang`、`make` 和 Python 3 标准库；没有第三方 C/Python 依赖。

## 一次性功能验证

```bash
python3 tools/generate_corpus.py \
  --root /tmp/tt-quick \
  --bench-batches 32 \
  --bench-segments 128 \
  --extreme-batches 4

python3 tools/validate.py \
  --manifest /tmp/tt-quick/correctness-manifest.txt \
  --binary build/ttsubtitle \
  --workdir /tmp/tt-validate
```

完整验收会生成 3000 个正式基准批、300 个 40% 取消/修订极端批、300 个每 lane 64 个同码片段的 `maxrun64` 批、跨切分方案和 4 倍规模内存探针：

```bash
./tools/run_acceptance.sh
```

## CLI 用法

```bash
# 处理一个 JSONL 批次并写出结果
./build/ttsubtitle process \
  --input corpus/edge/same-time-tie.jsonl \
  --result /tmp/same-time-result.json \
  --ledger reports/acceptance/ledger.jsonl

# 跨会话按片段回读持久化依据
./build/ttsubtitle ledger-read \
  --ledger reports/acceptance/ledger.jsonl \
  --type fragment \
  --fragment-id fr-tie-00

# 按清单连续处理
./build/ttsubtitle process-manifest \
  --manifest corpus/bench/manifest.txt \
  --out-dir reports/batch-results \
  --ledger reports/acceptance/ledger.jsonl

# 3000 批内核与题面朴素基准对照
./build/tt_bench run \
  --manifest corpus/bench/manifest.txt \
  --timings reports/bench/timings-fast.jsonl \
  --mode fast --warmup 32 --count 3000

./build/tt_bench run \
  --manifest corpus/bench/manifest.txt \
  --timings reports/bench/timings-naive.jsonl \
  --mode naive --warmup 32 --count 3000

# 同一固定批次连续 3000 次，逐字节比较结果
./build/tt_bench repeat \
  --input corpus/edge/same-time-tie.jsonl \
  --count 3000
```

## 核心语义

- 输入为 UTF-8 JSONL，每行一个事件；完整字段定义见 `docs/SPEC.md`。
- 一级归属键是归一化后的 `turn_id`，输出 `group_id`；语言归一为 `zh`/`en` 等主标签并形成 `lane_id=<turn_id>|<language>`。
- 轮次内严格排序键为 `(合并后 start_ms, 合并后 end_ms, stream_seq, pos, event_id)`。`pos` 是批次内行位置，`stream_seq` 是跨批切分仍不变的源序号，因此同时码片段不会依赖非稳定排序、哈希遍历或指针地址。
- 修订按 `(revision_seq, pos, revision_id)` 确定性应用；取消条目不删除片段，只设置 `canceled`、取消 ID 和裁决。所有片段都进入结果与审计，禁止跳过取消/修订。
- 裁决分为 `accept`、`review`、`cancel`；修订合并、跨批边界、同 lane 完全相同时码都会给出 `review_reasons`。
- 账本是 append-only JSONL，包含 `fragment` 与 `event` 两类记录；`tools/validate.py` 会在新进程中回读并与当轮结果逐片段比较。

## 代码结构

- `include/tt_subtitle.h`：稳定 C ABI、结果生命周期和账本回读接口。
- `src/json.c`：最小 JSON 字符串/数字/布尔解析与标准转义写出。
- `src/parse.c`：流式按行读取、事件字段复制、开放寻址字符串地图和语言归一。
- `src/kernel.c`：目标解析、修订/取消合并、确定性分组排序、JSON 结果、账本追加和朴素基线。
- `src/ledger.c`：账本流式过滤回读。
- `src/cli.c`：`process`、`process-manifest`、`ledger-read`。
- `src/bench.c`：逐批耗时、百分位分析输入、循环清单和重复一致性探针。
- `tools/generate_corpus.py`：固定种子语料、边界样本和极端分布生成器。
- `tools/reference.py`：不依赖 C 内核的独立整批参考。
- `tools/validate.py`：逐批次深度比对、特殊样本错误统计、账本回读和重复校验。
- `tools/analyze.py`：汇总全部业务门槛并生成 `reports/acceptance.json` / `reports/acceptance.md`。
- `tests/test_contract.py`：排序、lane、修订取消和 C 内核一致性单元测试。

## 本次同机实测摘要

以下数字来自 `reports/acceptance.json`，测量机器为 Intel Core i7-14650HX、24 逻辑 CPU、Ubuntu 26.04、系统 GCC 15.2，输入顺序由固定种子语料清单固定：

- 正确性：3615 个批次、1,824,245 个片段；逐字段差异片段数 `0`；同码/跨批特殊样本 308,530 个，次序错误 `0`、归属错误 `0`。
- 吞吐：连续 3000 批、2,106,123 个事件；快速内核中位吞吐 `171,050.1 events/s`，朴素逐事件重分组基准 `59,515.2 events/s`，比值 `2.874x`，高于 `2.0x`。
- 尾延迟：快速路径单批中位 `4.106 ms`，P95/中位 `1.224`，最大/中位 `4.251`，满足 `≤2.0` 与 `≤5.0`。
- 一致性：同一固定批次连续提交 3000 次，输出不一致数 `0`；两次独立 CLI 结果字节相同；账本新进程回读不一致数 `0`。
- 极端分布：40% 取消/修订批 300 个，吞吐下降 `21.9%`；`maxrun64` 批 300 个，吞吐变化 `-5.1%`（略快），两类正确性均为零差异。
- 内存：3000 次连续调用峰值 RSS `5,816 KiB`；循环到 12,000 次（总规模 4 倍）峰值 RSS `5,764 KiB`，增幅 `0.991x`。单个 9,470 事件的 4 倍大批次峰值 RSS `50,836 KiB`（约 `49.6 MiB`），低于 `192 MiB`。
- Sanitizer：AddressSanitizer + UndefinedBehaviorSanitizer 构建下运行边界批次、16 批全量参考校验和 100 次同批调用，未报告内存错误、泄漏或 UB；`python3 tests/test_contract.py` 4 项测试全部通过。

若交换端已有不同 JSON 字段名，只需在 `src/parse.c` 的字段映射层或外部适配层转换为 `docs/SPEC.md` 的 v1 事件结构；内核排序、合并和持久化语义不需要改变。
