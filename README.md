# GSB 织物组织图样片复核内核

本仓库交付一个仅依赖 C++17 标准库的位级归档解码内核、固定种子语料生成器、命令行工具和可运行示例。它面向织物设计工作室的多帧 `GSB/1` 归档：逐帧输出经纬组织字段、非字节对齐调色板索引、标志位、位级错误偏移、重同步边界、索引上下文来源和是否需要织机重新导出，并写出可回看、可重复哈希的逐帧账目。

## 快速运行

```bash
# 自动选择 /usr/bin/g++，CMake Release 构建
./scripts/build.sh

# 生成固定种子演示批次，解码并输出逐帧对照表
./scripts/run_example.sh
# 结果在 work/example/comparison.txt

# 生成全部专项与大规模档位，执行全部比对和资源门槛
./scripts/validate.sh
```

也可以直接使用 CMake：

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=/usr/bin/g++
cmake --build build -j"$(nproc)"
ctest --test-dir build --output-on-failure
```

本容器的默认 PATH 中 `/home/liang/.local/bin/g++` 是指向缺失 relay 工具链的包装脚本；`scripts/build.sh` 和顶层 `Makefile` 会优先使用可用的 `/usr/bin/g++`（Ubuntu GCC 15，支持 C++17）。

## 命令行

```bash
# 生成单个档案或 validation suite
./build/gsb_tool generate --profile bitfault --out work/corpus/bitfault --seed 20261209
./build/gsb_tool generate --profile suite --out work/corpus --seed 20261209

# 流式解码，输出 JSONL 账目和摘要
./build/gsb_tool decode \
  --archive work/corpus/perf-malformed/archive.gsb \
  --account work/corpus/perf-malformed/account.jsonl \
  --summary work/corpus/perf-malformed/summary.json

# 与逐帧真值比对，生成报告和人工对照表
./build/gsb_tool compare \
  --truth work/corpus/perf-malformed/truth.json \
  --account work/corpus/perf-malformed/account.jsonl \
  --summary work/corpus/perf-malformed/summary.json \
  --report work/corpus/perf-malformed/report.json \
  --text work/corpus/perf-malformed/comparison.txt

# 200 MiB / 25% 与 50% / 8 段加压资源门槛
./build/gsb_tool perf-check \
  --clean-summary work/corpus/perf-clean/summary.json \
  --malformed-summary work/corpus/perf-malformed/summary.json \
  --pressure-summary work/corpus/pressure50/summary.json \
  --malformed-truth work/corpus/perf-malformed/truth.json \
  --pressure-truth work/corpus/pressure50/truth.json

./build/gsb_tool selftest
```

可用 profile：`demo`、`empty-frame`、`single-frame`、`baseline`、`alignment`、`bitfault`、`index-context`、`resync`、`perf-clean`、`perf-malformed`、`pressure50`、`suite`。

## 仓库结构

- `include/gsb/Model.h`：帧、标志、扩展、位错误、账目、真值和重同步事件模型。
- `include/gsb/BitStream.h`：MSB-first 位写入/读取、LE 整数、CRC32、SplitMix RNG。
- `include/gsb/EccBlock.h`：64 数据位 + 7 Hamming 校验位 + 1 整体奇偶位的 72 位 SEC-DED 块。
- `include/gsb/FrameCodec.h` 与 `src/gsb/FrameCodec.cpp`：`GSB/1` 帧编码、ECC、CRC、位级段映射和解析。
- `include/gsb/Batch.h`：批次头、256 色全局调色板和帧目录读取。
- `include/gsb/Decoder.h` 与 `src/gsb/Decoder.cpp`：KMP 同步字扫描、候选校验、目录兜底、流式逐帧回调和重同步事件。
- `include/gsb/AccountJson.h`、`TruthJson.h`、`SummaryJson.h`：确定性 JSON/JSONL 序列化与回读。
- `src/gsb/Generator.cpp`：固定种子语料、真值、异常注入、连续损坏段和边界真值生成。
- `src/gsb/Compare.cpp`：逐帧一致性、位偏移、上下文、重导出集合、边界和恢复率验收。
- `src/app/main.cpp`：`gsb_tool` 命令行。
- `examples/example.cpp`：可集成 API 示例，生成 `work/example/comparison.txt`。
- `scripts/validate.sh`：一键构建、自测、示例、全档生成/比对、重复解码和性能检查。

## `GSB/1` 格式要点

任务只规定业务现象，没有给出可直接实现的位布局；本交付定义并同时实现生成器与解码器共用的 `GSB/1`。所有多字节位字段按 MSB-first 跨字节打包。

批次文件：

1. 48 字节固定批次头：魔数 `GSBATCH1`、版本、头块长度、固定种子、帧数、全局调色板数量、目录项大小、目录偏移/长度、标志。
2. 256 个 `0xRRGGBBAA` 全局调色板颜色，按小端 `u32` 存储。
3. 每帧 32 字节目录项：`frame_id`、`sequence`、`start_offset`、`wire_length`、异常标志、保留字。
4. 批次 CRC32。
5. 帧数据从 `header_block_length` 开始，帧与帧紧凑连续。

帧物理布局：

- 8 字节原始同步字 `GSF1FRM1`，供独立重同步扫描。
- 后续为若干 9 字节 ECC 块；每个块保护 8 字节规范帧。数据位保持原字节顺序，第 9 字节存放 7 个 Hamming 伴随校验位和 1 个整体奇偶位。
- 单比特翻转可在 72 位块内精确定位并纠正；双比特及以上不可纠正错误由 SEC-DED 失败和规范帧 CRC32 双重拦截。

规范帧：

- 32 字节前缀：`GSFC` 魔数、规范长度、`frame_id`、`sequence`、逻辑位长度、对齐后主体字节数、整帧 CRC32、版本。
- 位打包组织字段：经面/纬数 5/7 位、综框数 6 位、组织图宽/高 9/11 位、组织类型 3 位、索引位宽 4 位、上下文模式 2 位。
- 8 位标志组：6 个布尔标志依次位于高 6 位，低 2 位为固定填充模式 `10`；标志组本身跨相邻字节读取。
- 单元数 20 位、组织矩阵宽/高 12/13 位、扩展块数量 4 位。
- 调色板索引位宽循环覆盖 `3、5、6、7、9`，均不是 8 的整数倍；索引按 `index_width_bits` 连续打包并跨字节。
- 索引前可写入本帧局部调色板；索引后先按字节对齐，再写入字节对齐的经纬组织位图和扩展块。
- 帧尾补零到 8 字节倍数，以匹配 ECC 块。

索引上下文：

- `global`：使用批次全局 256 色调色板，上下文标识为 `global-palette:<palette-sha256前16位>`。
- `local`：帧内携带局部调色板，仅用于本帧索引，标识为 `local-palette:frame-<frame_id>`。
- `global_restored`：显式恢复全局上下文，标识为 `global-restored-palette:<palette-sha256前16位>`。

扩展块：

- 扩展头包含 `EX` 标签、类型、声明负载长度；扩展是帧内最后一个元素。
- 解码器用主体剩余字节得到实际负载长度；当声明长度不一致时记录 `extension_declared_length_mismatch`，跳过该扩展并依靠帧长度/同步字进入下一帧。
- 扩展不破坏前面已解出的组织字段和配色索引，因此该帧仍可直接用于样片复算，不进入重新导出集合。

损坏模型：

- `bitfault` 档对选定规范段注入单个翻转位，覆盖 `header_field`、`flag_group`、`palette_index`、`organization_matrix`，并记录段 ID、段内偏移、规范位偏移、ECC 块和块内线偏移。
- `resync`、`perf-malformed`、`pressure50` 档在帧区间上写入连续随机损坏段；真值记录每段起止字节、受影响帧和段后第一个可信帧边界。

## 逐帧账目

`account.jsonl` 每行一个 JSON 对象，键序固定，至少包含：

- `sequence`、`frame_id`、`start_offset`、`end_offset_exclusive`、`byte_length`。
- `organization`：全部组织字段、矩阵尺寸与矩阵 SHA-256。
- `flags`：6 个布尔标志和 `padding_bits`。
- `context_source`、`context_id`、`palette_sha256`、局部调色板。
- `index_count`、完整 `indices`、`indices_sha256`、解析后的 `resolved_colors` 与 `resolved_sha256`。
- `extension`：标签、类型、声明/实际长度、不匹配标志和负载哈希。
- `bit_errors`：错误类别、段 ID、段内位偏移、规范位偏移、ECC 块/线偏移、伴随式和纠正状态。
- `resync_start_byte`、`recoverable`、`needs_reexport`、`status`、`anomalies`。
- `content_hash`：对不含 `content_hash` 的固定顺序紧凑 JSON 计算 SHA-256。

同一归档重复解码两次会生成逐字节相同的 JSONL；`scripts/validate.sh` 对 `resync` 档执行 `cmp`，示例也会比较两次解码文件。

## 本次容器验收结果

运行 `./scripts/validate.sh` 的代表性结果为退出码 0，总耗时约 20 秒（含生成、全部比对、CTest 和性能检查）：

| 档位 | 帧数 | 归档字节 | 关键覆盖 | 比对结果 |
| --- | ---: | ---: | --- | --- |
| `demo` | 16 | 10,410 | 空帧、局部/恢复上下文、扩展不符、3 个单 bit、1 损坏段 | 全部 0 差异 |
| `empty-frame` | 1 | 1,170 | 空负载帧 | pass |
| `single-frame` | 1 | 1,323 | 单完好帧批次 | pass |
| `baseline` | 32 | 19,816 | 无扩展不符/无损坏、非对齐宽度、填充、三类上下文 | 差异帧 0 |
| `alignment` | 48 | 122,111 | 全部非 8 位索引宽度与帧填充 | 差异帧 0 |
| `bitfault` | 256 | 89,526 | 256 个单 bit；系统覆盖标志组 8/8 偏移和全部头部字段位 | 位偏移错标/漏标/多标均 0 |
| `index-context` | 36 | 29,804 | global 27、local 5、restored 4；6 个扩展不符 | 上下文/索引差异 0 |
| `resync` | 180 | 137,624 | 6 个连续损坏段、15 个不可恢复帧 | 6/6 边界一致，重导出 FP/FN=0 |
| `perf-clean` | 320 | 236,042,692 | ≥200 MiB 同规模无畸形基线 | 320/320 一致 |
| `perf-malformed` | 320 | 236,042,998 | 畸形率 29.375%；40 扩展不符、40 bit、14 损坏；7 段 | 全部指标 0 违例 |
| `pressure50` | 480 | 159,399,773 | 畸形率 50%；8 个连续段；80 个损坏帧 | 8/8 边界一致，完好误判 0 |

最新性能检查中的进程内解码数据：

- `perf-clean`：约 2915.0 ms，峰值 RSS 约 11,632 KB。
- `perf-malformed`：约 2751.3 ms，峰值 RSS 约 11,824 KB；耗时比约 0.944，远低于 3 倍上限。
- `pressure50`：约 1850.7 ms，峰值 RSS 约 9,496 KB；相对 25% 档 RSS 增幅约 -19.7%，满足不超过 30%。
- 内存上限为 512 MiB（524,288 KB），实际峰值不足 12 MB；因此未触发耗时/内存互换放宽条款。

所有 `report.json` 中以下计数均为 0：字段差异帧、偏移差异帧、标志错误、头部字段错误、索引差异、上下文差异、扩展账目差异、内容哈希差异、位偏移错误、位故障漏标/多标、重导出误判/漏判、重同步边界错标/漏标/多标。损坏档的真值可恢复帧与解码器恢复帧数量相同，恢复率为 100%，高于 95% 下限；完好帧误判数为 0，低于 2% 上限。

## 集成 API 示例

```cpp
#include "gsb/Decoder.h"

int main() {
    gsb::DecodeOptions options;
    gsb::DecodeSummary summary = gsb::decodeArchive(
        "work/corpus/perf-malformed/archive.gsb", options,
        [](const gsb::FrameAccount& frame) {
            // frame.organization.warp_count / weft_count / ...
            // frame.indices：按 frame.organization.index_width_bits 解出
            // frame.context_source：global / local / global_restored
            // frame.bit_errors[].bit_offset：段内位偏移
            // frame.resync_start_byte：本次连续可信运行的同步边界
            // frame.needs_reexport：是否必须由织机侧重新导出
        });
}
```

生成器也可直接嵌入其他工具：

```cpp
gsb::ProfileSpec spec = gsb::profileByName("bitfault");
gsb::generateProfile(spec, "work/my-corpus", 20261209);
```

## 可回看产物位置

- 示例对照：`work/example/comparison.txt`
- 示例账目：`work/example/account.jsonl`、`work/example/account.json`
- 每档真值：`work/corpus/<profile>/truth.json`
- 每档账目：`work/corpus/<profile>/account.jsonl`
- 每档摘要：`work/corpus/<profile>/summary.json`
- 机器可读验收报告：`work/corpus/<profile>/report.json`
- 人工逐帧对照：`work/corpus/<profile>/comparison.txt`
- 性能门槛输出：`work/corpus/perf-check.txt`

`work/` 和 `build/` 已在 `.gitignore` 中，避免把约 623 MB 语料和构建产物加入 Git；这些文件仍保存在仓库工作目录中，且可由上述脚本从固定种子完整重复生成。
