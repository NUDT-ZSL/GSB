# 林区巡护通信基站页诊断工作台

离线、确定性的巡护日志页诊断工具。只使用 Python 3 标准库和 `sqlite3`，不连接任何外部服务，也不安装第三方包。

## 快速开始

```bash
# 一条命令生成样本并诊断（默认输出到 sample_output）
python3 main.py

# 等价的分步命令
python3 main.py generate --out sample_output
python3 main.py diagnose --input sample_output

# 重复生成两套样本，核对确定性、三类损坏与增量修复
python3 main.py verify
```

默认种子为 `20261129`。`sample_output` 不提交到 Git；每次生成都会重建样本拥有的目录和文件。

## 输出目录

`sample_output/` 包含：

- `page_defs/v1.json`、`v2.json`、`v3.json`、`index.json`：三个 schema 版本的页定义。
- `data_pages/page_0001.bin` 至 `page_0015.bin`：含正确页、校验和不符页、页头损坏页和记录截断页。
- `forest_state.sqlite3`：配置快照、日志段、巡护日志、通信日志和页目录。
- `config_snapshot.jsonl`、`log_segments.jsonl`、`patrol_log.jsonl`、`comm_log.jsonl`：同一 SQLite 状态的可审阅 JSONL 导出。
- `truth.json`：每一页的解析真值、期望状态、键、记录、页间指针和重放来源。
- `corruption_manifest.json`：固定种子损坏注入清单。
- `sample_manifest.json`：样本文件 SHA-256，可用于确定性核对。
- `diagnosis/diagnosis.json`：完整诊断报告。
- `diagnosis/summary.txt`：面向运维/调度值班员的业务摘要。
- `diagnosis/repair_full/`：全量修复输出。
- `diagnosis/repair_incremental/`：增量修复输出。

## 页结构

三个版本使用不同的页头排列、页容量、校验和算法和存储位置：

| schema | 页容量 | 默认页头 | 页校验和 |
| --- | ---: | ---: | --- |
| v1 | 512 | 32 | CRC32，偏移 16，大端 |
| v2 | 1024 | 40 | Adler-32，偏移 16，大端 |
| v3 | 768 | 36 | FNV-1a 32，偏移 22，小端 |

统一记录布局为 44 字节：`key(8) + logical_time(4) + ranger(8) + route(8) + event(8) + comm_seq(4) + record_crc(4)`。槽位目录每项 4 字节，保存记录偏移和长度。页校验和覆盖整页并将校验和字段清零；记录校验和覆盖整条记录并将 `record_crc` 字段清零。

页间导航字段包括 `parent_page`、`first_child`、`next_sibling`、`left_leaf` 和 `right_leaf`。增量修复会沿这些显式指针以及叶子双向链表求连通受影响页。

页定义中的每个归一字段都带有 `source_version`。字段重叠、超出页容量、页头/槽位/记录容量冲突或未知校验和算法会产生 `E_PAGEDEF`，并在错误对象中带 `page_no`、`field`、`offset`；此时不会进入逐页校验。

## 诊断语义

- 页状态：`完好`、`校验和不符`、`页头损坏`、`记录截断`。
- 页头长度字段异常时按该 schema 版本的默认页头长度回退，报告中写入 `fallback_used` 和 `fallback_basis`。
- 受影响记录按槽位定位。校验和不符优先用记录级 CRC 缩小范围；记录截断按槽位边界和尾部截断判断。键不可识别时输出 `SLOT:<page>:<slot>` 占位标识。
- 恢复程度：`可完整恢复`、`部分字段恢复`、`不可恢复`。重放来源为 `snapshot:<id>` 或 `log_segment:<seq>`。
- 重建页写入独立目录，重新排布槽位、记录和空闲空间，并重算页校验和。原始数据页不会被覆盖。
- 增量修复从损坏页沿父页/子页指针和叶子页双向链表求连通受影响页集合；集合外的页直接复用原校验结论和内容哈希。全量与增量的所有页字节和逐页记录都会被比对。

## 退出码

| 退出码 | 含义 |
| ---: | --- |
| 0 | 诊断完成，无不可恢复键，全量与增量逐页逐记录一致 |
| 2 | 输入/命令执行错误 |
| 3 | `E_PAGEDEF` 页定义错误，未进入逐页校验 |
| 4 | 存在不可恢复页/键（`E_UNRECOVERABLE`） |
| 5 | 全量与增量修复不一致（`E_INCREMENTAL_MISMATCH`） |
| 6 | 重建后与期望巡护/通信日志不一致（`E_CONSISTENCY`） |
| 7 | 配置快照/日志段重放数据库错误（`E_REPLAY`） |

业务错误码统一以 `E_` 前缀写入 `diagnosis.json` 的 `business_errors` 和 `summary.business_codes`，并出现在 `summary.txt`。

## 其他命令

```bash
# 注入新增损坏后重新诊断
python3 main.py inject --input sample_output --page 4 \
  --type checksum_mismatch --field event --slot 0
python3 main.py diagnose --input sample_output

# 指定替代页定义或 SQLite 文件
python3 main.py diagnose --input sample_output \
  --defs sample_output/page_defs/index.json \
  --pages sample_output/data_pages \
  --db sample_output/forest_state.sqlite3
```

测试：

```bash
python3 -m unittest discover -s tests -v
```
