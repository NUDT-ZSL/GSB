# 织物组织档案分块流式解析平台

仅使用 Python 3 标准库，在任意切分方式下重建多文档织物 XML 流的逐文档事件归属、稳定字节到字符映射和带原始字节锚点的语法错误账目。

## 快速运行

```bash
python3 -m unittest discover -s tests
python3 -m fabric_stream.cli acceptance
python3 -m fabric_stream.cli benchmark
./scripts/run_acceptance.sh
```

`scripts/run_acceptance.sh` 依次运行单元测试、500 文档五方案正确性、四类边界和 100 MB 性能矩阵，最后执行 `scripts/verify_delivery.py`。

## 主要模块

- `fabric_stream/generator.py`：固定种子 `20261209` 生成器，包含 XML 声明、命名空间、CDATA、多字节名称/属性/文本、自闭合元素和空白间隔。
- `fabric_stream/schemes.py`：`byte`、`half_tag`、`multibyte`、`doc_boundary`、`bursty` 五类切分。
- `fabric_stream/parser.py`：增量分帧、Expat 事件归一化、全局坐标、错误锚点、EOF 裁决和字节聚合。
- `fabric_stream/reference.py`：按已知文档跨度生成整块参考并逐项比较。
- `fabric_stream/verify.py`：独立 UTF-8 坐标复核、无锚点错误比例和方案稳定性检查。
- `fabric_stream/ledger.py`：JSONL、CSV、锚点和跨方案对照导出。
- `fabric_stream/boundary.py`：四类边界输入与重复运行对照。
- `fabric_stream/benchmark.py`：隔离子进程吞吐和峰值 RSS 观测。
- `fabric_stream/cli.py`：`correctness`、`boundary`、`generate-bench`、`benchmark`、`acceptance` 命令。
- `tests/test_fabric_stream.py`：10 个回归测试。
- `docs/ARCHITECTURE.md`：设计和坐标/裁决语义。

## 交付证据

- 正确性账目：`artifacts/ledger/acceptance/correctness_report.json`
- 逐文档账户：`artifacts/ledger/acceptance/DOCUMENT_ACCOUNT.md`
- 设计师参数索引：`artifacts/ledger/acceptance/parameter_index.csv`
- 联合验收：`artifacts/reports/acceptance.json`
- 边界记录：`artifacts/reports/boundary_report.json` 和 `.md`
- 性能记录：`artifacts/bench/performance_report.json` 和 `.md`
- 生成器自产 100 MiB 批次检查：`artifacts/bench/generated/performance_report.md`
- 交付校验：`python3 scripts/verify_delivery.py`

每个验收目录保存原始字节流 `fabric_corpus.bin`、生成清单、逐文档元数据、各方案事件/文档/锚点 JSONL、事件 CSV 和 `cross_scheme_compare.csv`。设计师可按 `doc_index`、`path`、`byte_start`、`byte_end` 回查原始字节段落。
