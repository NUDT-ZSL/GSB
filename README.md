# 火山观测站遥测归档汇总器

这是一个 C++17 单进程命令行工具，用于把定宽二进制遥测归档汇总为逐站点、逐通道的观测简报。程序采用流式读取、固定大小工作缓冲和按合法序列分配的重复时刻位图，内存不随归档记录条数增长。

## 快速开始

```bash
make
./volcano-report --archive telemetry.bin --config config/sample.conf --output report.json
```

也可以使用位置参数：

```bash
./volcano-report telemetry.bin config/sample.conf report.json
```

`--output -` 或省略 `--output` 时输出到标准输出。当前输出格式为稳定的 JSON。

编译和测试：

```bash
make test
make bench
```

应用本身只依赖 C++ 编译器、标准库和 Linux/POSIX 文件接口。Python 仅用于仓库内测试和基准数据生成。

## 归档格式

归档是无文件头的定宽二进制记录流，每条记录 16 字节，全部使用小端序：

| 偏移 | 宽度 | 类型 | 字段 |
| ---: | ---: | --- | --- |
| 0 | 2 | `uint16_t` | 站点号 `station_id` |
| 2 | 2 | `uint16_t` | 通道号 `channel_id` |
| 4 | 4 | `uint32_t` | 观测时刻 `timestamp_s`，归档当日内秒数 |
| 8 | 8 | IEEE 754 `binary64` | 观测值 `value` |

记录之间无填充、无分隔符。文件长度不是 16 的整数倍时，最后不足 16 字节的部分视为截断尾部，不解析、不计入记录条数。完整记录条数为 `file_size_bytes / 16`，拒绝位置为 `complete_records * 16`。

## 配置文件

配置是逐行 `key=value` 文本。空行和 `#` 之后的内容会被忽略。

```ini
format.version=1
format.record_size=16
format.endian=little
format.layout=station_id:u16le@0,channel_id:u16le@2,timestamp_s:u32le@4,value:f64le@8
timestamp.min=0
timestamp.max=86399

stations=1001,1002,1003
channels=1,2

threshold.default=gt 10.0
threshold.channel.2=ge 25.0
threshold.series.1001.2=gt 30.0
```

### 格式声明

以下四项必须提供，并与上表一致：

- `format.version=1`
- `format.record_size=16`
- `format.endian=little`
- `format.layout=station_id:u16le@0,channel_id:u16le@2,timestamp_s:u32le@4,value:f64le@8`

`timestamp.min` 和 `timestamp.max` 是合法观测时刻的闭区间，省略时分别为 `0` 和 `86399`。

### 合法编号

- `stations`（或 `station_ids`）和 `channels`（或 `channel_ids`）可使用逗号分隔，也可分多行追加。
- 编号范围由归档字段宽度决定，均为 `0..65535`。
- 每个合法站点号会与每个合法通道号组成一个输出序列，即使用 `站点集合 × 通道集合` 的全部笛卡尔组合。
- 重复编号和阈值引用非法编号都会使配置被拒绝。

### 预警阈值

阈值语法为 `gt 数值` 或 `ge 数值`，也接受 `>`、`gte`、`>=`。`gt` 表示 `value > threshold`，`ge` 表示 `value >= threshold`。

配置优先级从高到低：

1. `threshold.series.<站点号>.<通道号>`
2. `threshold.channel.<通道号>`
3. `threshold.default`，也接受 `threshold.global`

每个合法站点/通道序列都必须最终解析到一个阈值；否则配置被拒绝。这避免不同序列使用含糊的默认口径。

## 校验与汇总口径

每条完整记录按以下顺序分类：

1. 站点号不在合法站点清单：`invalid_station_records`
2. 站点合法但通道号不在合法通道清单：`invalid_channel_records`
3. 站点、通道合法但时刻超出 `[timestamp.min, timestamp.max]`：`invalid_timestamp_records`
4. 时刻合法但值为 `NaN` 或正负无穷：`invalid_value_records`
5. 前四项均合法，但同站同通道的该时刻已被更早的合法记录占用：`duplicate_timestamp_records`
6. 其余记录：`accepted_records`

合计关系为：

```text
complete_records =
    accepted_records
  + invalid_station_records
  + invalid_channel_records
  + invalid_timestamp_records
  + invalid_value_records
  + duplicate_timestamp_records
```

重复时刻按归档中的字节顺序处理。同站同通道同一秒的第一条通过时刻和数值合法性检查的记录被接纳，后续记录计为重复拒绝。重复只比较“站点号 + 通道号 + 时刻”，不比较数值。

合法汇总只使用 `accepted_records`：

- `record_count`：该序列被接纳的记录数。
- `first_timestamp_s`、`last_timestamp_s`：被接纳记录时刻的最小值和最大值，不是文件首末记录。
- `max_value`：被接纳有限值的最大值；无接纳记录时为 `null`。
- `threshold_crossings`：被接纳值中满足阈值条件的条数。

非法站点和非法通道记录无法归属到任何合法序列，只进入全局分类计数。站点/通道合法但时刻非法、值非法或时刻重复的记录不进入任何合法汇总，并会同时记录在对应序列的拒绝明细中，便于定位数据缺口。

有限极值（包括 `DBL_MAX`、负零和极大负值）正常参与最大值、阈值和首末时刻计算。`NaN`、`+Inf`、`-Inf` 属于非法值。

## 输出

JSON 顶层字段：

- `archive`：文件字节数、完整记录数、是否截断、拒绝尾部偏移和尾部字节数。
- `validation`：本次使用的合法时刻闭区间。
- `counts`：接纳数、拒绝数及上述五类非法/重复记录数。
- `legal_series_count`：合法站点号与通道号的笛卡尔组合数。
- `series`：按站点号和通道号升序排列的全部序列汇总与拒绝明细。
- `checksum`：对除 `checksum` 对象以外的规范化 JSON 字节计算 FNV-1a 64 位摘要。

`series` 中的拒绝明细包括：

- `rejected_duplicate_timestamp_records`
- `rejected_invalid_timestamp_records`
- `rejected_invalid_value_records`
- `rejected_records`，以上三项之和

相同归档、配置和程序版本重复运行时，汇总字段、非法计数、截断位置和校验摘要完全一致；工作线程调度和分块顺序不改变输出。

退出码：

- `0`：成功，包括存在截断尾部的成功汇总
- `2`：命令行或配置错误
- `3`：输入/输出文件错误

## 性能与内存设计

实现保持单进程，但使用最多 24 个工作线程进行同一批次内的解析和序列分片汇总。批次按 32 MiB 分块、按文件顺序推进；一个合法序列始终由同一个工作线程按文件顺序处理，因此重复时刻的“首现”语义不受线程调度影响。

主要状态规模：

- 记录扫描：流式读取，工作缓冲固定为 32 MiB。
- 重复时刻：每个合法序列使用 `ceil((timestamp.max - timestamp.min + 1) / 64) * 8` 字节的位图，与记录条数无关。
- 单序列统计：固定大小计数器、最大值和首末时刻。
- 输出：与合法序列数相关，与记录条数无关。

重复时刻位图总量上限为 128 MiB。超过上限的站点/通道笛卡尔组合会在分配前拒绝，以避免突破 256 MiB 内存约束。默认 `0..86399` 时刻范围下，最多可容纳约 12,000 个合法序列的重复检测位图；实际输出序列数还可更高，只要配置在内存预算内。

## 本机验证结果

测试环境：WSL2 Ubuntu，x86-64，24 个逻辑 CPU，`g++ 15.2.0`，`-O3`。峰值 RSS 使用 `/usr/bin/time -f "%e %M"` 统计，数据位于本机文件系统。

| 1x 记录 | 3x 记录 | 1x 耗时 | 3x 耗时 | 耗时比 | 1x RSS | 3x RSS | 内存比 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2,000,000 | 6,000,000 | 0.030 s | 0.060 s | 2.00x | 79.2 MiB | 84.9 MiB | 1.07x |
| 5,000,000 | 15,000,000 | 0.070 s | 0.120 s | 1.71x | 80.9 MiB | 83.9 MiB | 1.04x |
| 10,000,000 | 30,000,000 | 0.260 s | 0.360 s | 1.38x | 84.5 MiB | 84.6 MiB | 1.00x |

另一组 4,096 个合法序列的扩展配置在 200 万/600 万条下耗时为 0.08 s/0.09 s，峰值 RSS 为 115.6 MiB/121.0 MiB。

复现命令：

```bash
make CXX=g++
make test CXX=g++
make bench CXX=g++
python3 tests/benchmark.py --binary ./volcano-report --records 5000000 --factor 3
```

`tests/test_report.py` 使用独立的 Python 逐条模型核对每站每通道汇总、五类非法/重复计数、阈值边界、有限极值、空序列、0–15 字节全部尾部截断位置、跨分块重复时刻以及重复运行逐字节输出一致性。`tests/benchmark.py` 生成确定性随机归档并检查 20 秒、256 MiB、2.2x 耗时比和 1.3x 内存比。
