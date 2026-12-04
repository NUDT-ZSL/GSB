# archive_index 档案开放审核内核

面向公共档案馆开放审核的离线内核：按主题词建立排序倒排列表，差值编码 +
定长块 ULEB128 变长压缩，块级跳跃表支持按档案号区间整块跳过；检索时只
解压候选块并做开放年份 / 密级过滤与多词集合运算；每次检索产出跳块路径、
解压清单、字节核算、访问账目，以及与全量顺序扫描的逐条一致性结论。

全部数据为本地文件（目录文本、压缩块 `.bin`、跳跃表 JSON、核算 CSV、
账目 JSONL、报告 JSON/MD/CSV），不依赖任何外部服务或数据库。

## 环境准备（Linux / WSL Ubuntu）

```bash
python3 --version            # 已验证 Python 3.14（要求 >= 3.10）
python3 -m pip install -r requirements.txt   # numpy>=1.24, pytest>=7
python3 -c "import numpy; print(numpy.__version__)"
```

当前工作环境已安装 NumPy 2.5.5 与 pytest 9.2。

## 一键演示与验收

```bash
python run_demo.py data/demo          # 生成 12000 条目录并跑完全流程
python scripts/acceptance_check.py data/demo   # 纯标准库独立复核（退出码 0=通过）
python -m pytest tests/ -q            # 71 个测试
```

`data/demo/` 下包含：

- `catalog/archive_catalog.txt`：固定种子目录（同种子同配置逐字节复现，sha256 记录在 `demo_result.json`）
- `catalog/term_statistics.json`：每个主题词的文档号序列、词项频次、列表长度与无效原因
- `samples/catalog_invalid_sample.txt`：含缺号 / 越界年份 / 重复冲突 / 未知密级等无效行的小样例
- `index/`：`index_manifest.json`（压缩帧目录）、`blobs/term_xxxxx.bin`（压缩块拼接）、
  `jump/term_xxxxx.json`（块级跳跃表）、`block_accounting.csv`（逐块偏移/压缩字节/原始字节/最大文档号）、
  `byte_accounting.json`（NumPy 批量核算）
- `ledger/access_ledger.jsonl`：8 条访问账目（6 条查询电池 + 2 条损坏演练）
- `reports/`：`query_report.json/.md`、`term_summary.csv/.md`
- `jump_handcheck.md`：用核算 CSV 手算的跳块范围与实际路径逐条对账
- `corrupt_jump_index/`、`corrupt_decode_index/`：损坏注入副本（不污染正式索引）
- `demo_summary.md`、`demo_result.json`：端到端结论

## 命令行用法

```bash
# 1. 生成确定性目录（也可用 --config config.json 传完整 GeneratorConfig）
python -m archive_index generate --out data/catalog.txt --seed 20261204 \
  --records 12000 --year-mode ordered --id-width 6

# 2. 解析目录，输出词项统计 / 无效原因（--out 可落盘完整 JSON）
python -m archive_index parse-catalog --catalog data/catalog.txt

# 3. 构建索引（块长默认 32，尾块单独成块）
python -m archive_index build --catalog data/catalog.txt --index data/index --block-size 32

# 4. 校验跳跃表与压缩层一致性；--deep 逐块解压核对 CRC 与边界
python -m archive_index validate-index --index data/index --deep

# 5. 检索：主题词 + 年份闭区间 + 允许密级 + 交/并；可选档案号区间直接驱动跳跃
python -m archive_index search \
  --catalog data/catalog.txt --index data/index \
  --terms "经济,合同" --year-from 2000 --year-to 2010 \
  --levels public --combine intersect \
  --ledger data/ledger.jsonl --query-id Q01

# 6. 从账目导出按查询 / 按主题词报告
python -m archive_index report --ledger data/ledger.jsonl --outdir data/reports

# 7. 端到端演示（含 E_INDEX / E_DECODE 损坏演练）
python -m archive_index demo --workdir data/demo
```

CLI 退出码：`0` 成功且一致性通过；`2` 索引/目录业务错误（输出含 `E_INDEX`/`E_DECODE`/`E_CATALOG`）；
`3` 检索与全量扫描不一致（若允许回退，交付答案已改用全量扫描结果，账目中 `fallback=true`）。

## Python API 速览

```python
from archive_index.generator import GeneratorConfig, generate_catalog
from archive_index.catalog import parse_catalog
from archive_index.index import build_index, load_index, validate_index
from archive_index.query import SearchQuery
from archive_index.ledger import AccessLedger
from archive_index.pipeline import execute_and_record
from archive_index.report import export_reports

generate_catalog("catalog.txt", GeneratorConfig(seed=42, record_count=5000))
catalog = parse_catalog("catalog.txt")
build_index(catalog, "index", block_size=32)
store = load_index("index")
validate_index(store, deep=True)

query = SearchQuery.create(
    ["经济", "合同"], year_from=2000, year_to=2010,
    levels=["public"], combine="intersect", query_id="Q1",
)
ledger = AccessLedger("ledger.jsonl")
outcome = execute_and_record(catalog, store, query, ledger, index_dir="index")
print(outcome.final_hits, outcome.report.category)
export_reports("ledger.jsonl", "reports")
```

## 关键设计

- **目录格式**：`档案号|主题词(逗号/中文逗号/分号分隔)|开放年份|密级`，`#` 为注释。
  密级支持中文标签与英文键：`公开/public < 内部/internal < 秘密/secret < 机密/confidential < 绝密/top_secret`；
  查询默认仅放行 `public`。合法年份区间默认 `[1900, 2100]`（解析器可配）。
- **无效裁决**：缺号 / 非数字号 / 年份缺失或越界 / 密级未知 / 列数错误 / 无主题词为行级无效；
  同档案号多行字段不一致时整组标记 `duplicate_conflict` 不进倒排；完全相同的重复行只保留一条。
  无效原因进入 `invalid_reason_counts` 与各词项 `invalid_refs`。
- **分块压缩**：倒排序列按档案号数值升序去重后，按固定块长切分（尾块独立）；
  每块差值序列首值为块内首档案号（绝对基值），其后为块内相邻间隙，全部正整数；
  ULEB128 变长编码为压缩帧；`raw_bytes = 4 × 差值个数`（uint32 大端定长基准），
  每块记录 `offset/comp_bytes/raw_bytes/doc_min/doc_max` 与帧/原始双 CRC32。
  `archive_index/accounting.py` 用 NumPy `cumsum` 批量重建偏移并逐块对齐。
- **跳跃窗口**：查询带显式 `doc_from/doc_to` 时直接使用；否则把开放年份窗口映射为
  目录中该年份范围内档案号的保守包络（只可能多取边界块，不会漏块）。块判定：
  `doc_max < lo => before_window` 跳过；`doc_min > hi => after_window` 跳过；
  其余为候选块，解压后再按年份/密级精确过滤。
- **双层索引与 E_INDEX**：压缩帧目录（`index_manifest.json`）与跳跃表（`jump/*.json`）
  是两份独立落盘视图；`validate_structure` 交叉核对块序号连续性、偏移前缀和、
  偏移/长度/最小最大文档号与 blob 边界，不符即抛 `IndexCorruptionError(code="E_INDEX")`。
  压缩字节损坏由帧 CRC / 回归 CRC 捕获为 `E_DECODE`。
- **一致性与定位**：`reference.full_scan` 不接触索引代码，直接顺序扫描全部合法记录；
  `consistency` 逐查询比对集合与条数，不一致时逐层诊断：全块解码比对权威倒排序列
  （`decode_error`，定位主题词/块/首差文档）→ 权威块边界重算候选集合比对实际跳块路径
  （`jump_range_error` / `E_INDEX`）→ 过滤集合仍不符（`catalog_sample_error`）。
  账目持久化完整块清单、字节、跳过范围、回退标志与诊断；报告按查询与按主题词汇总，
  并对差异文档按密级与年份边界（下边界/上边界/窗内/窗外）分桶。

## 需求追溯

| 要求 | 实现 | 测试 / 证据 |
|---|---|---|
| 1 解析校验归集 | `archive_index/catalog.py`、`model.py` | `tests/test_catalog.py`；`catalog/term_statistics.json`；demo 无效小样例 |
| 2 差值分块压缩与字节对齐 | `archive_index/codec.py`、`accounting.py`、`index.py` | `tests/test_codec_accounting.py`、`tests/test_index.py`；`block_accounting.csv`、`byte_accounting.json` |
| 3 跳跃表与 E_INDEX | `archive_index/index.py`（双层交叉校验）、`errors.py` | `tests/test_index.py::test_tampered_*_raises_e_index`；CLI `validate-index` |
| 4 跳跃检索/过滤/集合运算 | `archive_index/query.py`、`search.py` | `tests/test_search_jump.py`（手算块范围、边界、混密级、交并） |
| 5 全量对照与错误定位 | `archive_index/reference.py`、`consistency.py`、`pipeline.py` | `tests/test_consistency.py`（8 查询参数化 + 两类损坏定位 + 回退账目） |
| 6 确定性生成器 | `archive_index/generator.py` | `tests/test_generator.py`；CLI 复现 sha256 一致 |
| 7 访问账目持久化 | `archive_index/ledger.py`、`pipeline.py` | `tests/test_ledger_report.py`；`data/demo/ledger/access_ledger.jsonl` |
| 8 统计报告导出 | `archive_index/report.py` | `tests/test_ledger_report.py`、`tests/test_cli_demo.py`；`reports/` |
| 验收：全量核对/手算跳块/混块不串密级 | 全部上述模块 | `python scripts/acceptance_check.py data/demo` 退出码 0；`pytest` 71 passed |
