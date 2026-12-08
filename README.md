# Puppet Archive C++ 解码内核与固定种子验收工程

本项目交付一套可集成的 C++17 归档解码内核、`puppet_cli` 命令行示例、最小 API
示例、C++ 单元测试，以及无外部依赖的固定种子语料生成器和端到端验收脚本。

题目原始说明保存在 `docs/TASK_PROMPT.md`；自定义二进制格式、坐标语义、错误码
和预算规则见 `docs/FORMAT.md`。

## 交付内容

- `include/puppet_archive/puppet_archive.hpp`：稳定的 C++ API、结果模型和选项。
- `src/puppet_archive.cpp`：流式容器解析、块帧校验、LEB128/zigzag、字典引用、
  增量更新依赖图循环定位、重叠表项识别、嵌套递归和展开预算。
- `src/cli.cpp`：`decode`、`split`、`index` 命令和 JSONL 裁决输出。
- `examples/api_example.cpp`：外部程序集成回调式 API 的最小示例。
- `tools/generate_corpus.py`：固定种子生成器，同时输出逐成员字段真值、循环链、
  重叠清单和变异错误位置。
- `scripts/acceptance.py`：字段一致性、循环漏判/误判、变异分类、切分一致性、
  成员隔离、预算、内存、时间比和报告生成。
- `tests/test_kernel.cpp`：25 项 C++ 检查，覆盖字段、循环链、预算和归档隔离。

## 快速开始

环境要求：支持 C++17 的 GCC/Clang、CMake 3.16+、Python 3.10+（仅标准库）。
当前环境中 `PATH` 里的 `g++` wrapper 指向已不存在的工具链路径，脚本会自动
回退到 `/usr/bin/g++`；也可以显式指定：

```bash
CXX=/usr/bin/g++ ./scripts/build.sh
# 或手动：
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=/usr/bin/g++
cmake --build build -j"$(nproc)"
ctest --test-dir build --output-on-failure
```

生成小型全类别语料和变异夹具：

```bash
python3 tools/generate_corpus.py cases --out-dir corpus
python3 tools/generate_corpus.py mutations --out-dir corpus
```

解码并查看逐成员 JSONL：

```bash
./build/puppet_cli decode corpus/cases.paf \
  --output reports/cases.jsonl \
  --summary reports/cases-summary.json \
  --rejections reports/cases-rejections.jsonl \
  --field-mode full

./build/puppet_api_example corpus/cases.paf
```

按成员数物理切分后分别解码：

```bash
./build/puppet_cli split corpus/cases.paf reports/batches --batch-size 3
for f in reports/batches/batch_*.paf; do
  ./build/puppet_cli decode "$f" --output "${f%.paf}.jsonl" --field-mode full
done
```

生成不少于 200 MB 的混合归档和同规模全正常对照：

```bash
python3 tools/generate_corpus.py large --out-dir corpus
```

运行完整验收（会执行 C++ 之外的 Python 比对、三次计时、RSS 测量和切分检查）：

```bash
python3 scripts/acceptance.py --report reports/acceptance_report.json
# 只检查小型全类别语料，不运行 200MB 档位：
python3 scripts/acceptance.py --skip-large --report reports/acceptance_small.json
```

一条命令完成构建、必要时生成语料和完整验收：

```bash
chmod +x scripts/run_verification.sh
./scripts/run_verification.sh
# 强制重新生成全部固定种子语料：
REGENERATE_CORPUS=1 ./scripts/run_verification.sh
```

验收报告输出到：

- `reports/acceptance_report.json`：机器可读完整结果；
- `reports/acceptance_report.md`：人类可读摘要。

八项业务要求与代码/证据的逐项映射见 `docs/ACCEPTANCE_MATRIX.md`。

## 实测验收结果

以下结果由本环境（Ubuntu 26.04、GCC 15.2、CMake 3.30、24 核）实际运行
`scripts/acceptance.py` 得到，种子为 `20261209`：

```text
curated cases: 14 members, field mismatches=0
cycle misses=0; overlap-safe false cycle judgments=0
mutation classes: 7/7 distinguished, all location/code checks passed
whole vs batch-size 1/3/7 canonical records: PASS
mixed archive: 239,481,106 bytes (228.4 MiB), 1000 members
normal control: 253,911,019 bytes (242.2 MiB), 1000 members
malformed/blocking members: 150/1000 = 15.0%
full mixed field-truth comparison: 1000/1000 members, mismatches=0
full block/reference comparison: block lengths and 4,411 dictionary reference traces match truth
median decode time: final run mixed 2.087s / normal 2.751s; ratio=0.759 (observed rerun range 0.71-0.81; limit 1.8)
peak RSS across large/deep runs: 13.0 MiB (<=256 MiB)
cycle members: 30; max per-member cycle decode stays below 1 ms (<=2000 ms)
overlap-safe members: 20, all decoded with matching fields
budget violations: 0 for accepted members
deep batch: 24 members x depth 32, 25,211,520 bytes, RSS 13.0 MiB, PASS
C++ unit tests: 25 checks, 0 failures; ctest PASS
```

完整 JSON 中还包含每个变异用例的期望/实际错误码、切分批次成员数、三次计时和
逐项比对问题列表。

## 裁决语义

- `ok`：字段、块长度、CRC、字典引用和预算全部通过。
- `ok_overlap`：检测到字典表项区间重叠，但依赖链收敛；给出重叠坐标并输出一致字段。
- `rejected_cycle`：字典更新依赖图存在环；输出块偏移、更新序位和完整引用链，
  并立即终止该成员。
- `rejected_budget`：嵌套/展开输出超过 `declared_uncompressed_size * 1.05`
  （同时受每成员硬上限保护），给出预算上限和实际请求字节。
- `rejected`：CRC、截断、长度不符、坏魔数、未知操作等；错误码相互区分，
  记录成员内位置和最小复现 hex 片段。

归档按成员帧长度顺序隔离解析。某个成员被拒绝后，读取器仍按帧边界继续处理后续
成员；批次切分保留成员头中的全局序号，因此整批与分批汇总不会出现顺序漂移或
裁决变化。

## 集成方式

CMake 安装后可链接 `puppet_archive`：

```cmake
find_package(puppet_archive REQUIRED)
target_link_libraries(your_target PRIVATE puppet_archive::puppet_archive)
```

当前仓库内也可直接使用：

```cpp
#include "puppet_archive/puppet_archive.hpp"
puppet_archive::PuppetDecoder decoder;
auto summary = decoder.decode_file("archive.paf",
    [](const puppet_archive::MemberResult& member) {
        // member.fields / member.cycles / member.overlaps / member.error
    });
```

`decode_file` 使用回调逐成员交付结果，避免把整批归档和全部字段长期驻留内存；
需要一次性内存模型时可调用 `decode_member` 处理单个成员帧。

## 复现实验产物

大型语料和 JSONL 输出体积较大，已由 `.gitignore` 忽略 `build/` 与 `corpus/`，
但生成命令会在工作区本地保留它们。`reports/acceptance_report.json` 与
`reports/acceptance_report.md` 是最近一次完整验收证据；重新运行验收会覆盖更新。
