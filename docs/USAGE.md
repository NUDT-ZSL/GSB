# GSB 地震波形归档与区间回取内核 — 使用说明

面向震相复核前的台站/通道/秒级时间窗连续波形回取。全部数据与运行产物固定在
仓库内 `samples/demo/` 与 `run/demo/`，无需外部台网服务或网络。

## 1. 环境准备

```bash
python3 --version            # 建议 3.10+（开发验证使用 3.14）
python3 -c "import numpy"    # 需要 NumPy
python3 -c "import sqlite3" # 标准库，无需安装
```

如需要独立虚拟环境：

```bash
bash scripts/bootstrap.sh    # 创建 .venv 并安装 requirements.txt（numpy、pytest）
```

## 2. 一键运行

```bash
bash scripts/run_demo.sh
# 等价于：
python3 -m seis_archive.cli run-all
```

`run-all` 依次执行：固定种子生成样本 → 装载校验 + 分块归档 + 故障注入 →
全量顺序解码基准 → 11 条区间回取并写 SQLite → 真值/基准验收 → Markdown 报告。
成功时最后打印 `[run-all] 全部验收通过 ✅`，退出码 0。

## 3. 分步命令

```bash
python -m seis_archive.cli gen-sample            # 重新生成固定样本（默认种子 20261207）
python -m seis_archive.cli load                  # 只做装载校验，写 reports/load_report.json
python -m seis_archive.cli archive               # 归档 + 应用 injections.json（--no-injections 可关闭）
python -m seis_archive.cli benchmark             # 全量顺序解码基准 -> baseline/baseline_account.json
python -m seis_archive.cli query --all          # 回取全部查询（默认就是全部）
python -m seis_archive.cli query --query-id q05_sta02_overlap
python -m seis_archive.cli verify                # 独立验收，失败退出码 1
python -m seis_archive.cli report                # 重新生成 run/demo/REPORT.md
python -m seis_archive.cli ledger list           # 回看全部查询账目
python -m seis_archive.cli ledger show q08_sta04_repair
```

所有命令支持 `--sample-dir` / `--run-dir` 覆盖默认固定目录。

## 4. 产物清单

```
samples/demo/input/
  waveforms.npz            # 内嵌原始波形真值（5 通道 int32）
  waveform_records.json   # 记录 + 6 条装载错误样本
  block_config.json        # 台站/通道/采样率/分块帧数/重叠帧数
  queries.json             # 11 条起止时刻查询（含网格序号自检值）
  injections.json          # 块损坏 / 删块注入清单
  sample_manifest.json
run/demo/
  archive_manifest.json    # 27 个块的清单：起止序号、编码、双摘要、相对路径
  block_index.json         # 紧凑块起止序号索引
  injection_log.json       # 注入执行记录（偏移/长度/前后摘要）
  ledger.sqlite3           # SQLite 账目（见下）
  REPORT.md                # 分析师可读汇总
  blocks/<STATION>__<CH>/b<idx>.blk   # 自描述块容器（GSB1 + JSON 头 + 载荷）
  reports/
    load_report.json       # 装载错误清单（field_path + record_id）+ 索引预览
    compression_report.json# 逐块/逐通道/整体压缩比与候选编码体积
    verify_report.json     # 验收报告（all_passed + 全部检查明细）
  baseline/
    baseline_account.json  # 全量顺序解码字节/块数/压缩比账目
    decoded_blocks.npz     # 每块基准解码数组
  outputs/
    query_results.json     # 全部查询头条账目
    retrieval_<qid>.json   # 单次回取完整账目（偏移表/裁决/来源区间/可信度）
    fragments/<qid>.npz    # indices/values/valid/repaired（缺口 valid=0，value 占位 0）
```

## 5. 核心语义

- **序号换算**：时刻（带时区 ISO8601）与记录起始时刻之差按微秒精确有理换算
  （`Fraction`），再乘采样率得到半开序号 `[i0, i1)`；样本查询均落在采样网格上。
- **二分命中**：块索引按 `seq_start` 排序，利用单调 `seq_end` 用 `bisect`
  定位首末块并做严格相交过滤；重叠布局下所有共享序号的块都命中，窗口外块不解码。
- **块内偏移**：`offset_start = max(i0, b.seq_start) - b.seq_start`，
  `decode_count = min(i1, b.seq_end) - max(i0, b.seq_start)`。
- **编码择优**：每块分别编码 `delta`（首样 + 差分 + 偏移位宽打包）与
  `bitpack`（原始采样偏移后最小位宽打包），选载荷更小者；清单记录两种候选字节数、
  所选编码、原始字节数与 `content_sha256`（原始采样）/`payload_sha256`（载荷）。
- **拼接与裁决**：可信块按归档写入顺序（block_index）先写优先；重叠区间生成
  `overlap` 裁决，写明胜者与每个败者的丢弃序号区间及块内偏移。
- **缺口**：无任何可信覆盖的序号位置 `valid=0`、`values=0` 仅为占位，
  输出 `gap` 记录与不可信区间，绝不用零值冒充采样。
- **损坏与补齐**：先校验载荷摘要再解码并重算内容摘要；失败块隔离不采用；
  若其他可信块（含重叠邻块）覆盖同一序号，则用其值补齐并生成 `repair` 裁决与
  来源块/偏移；否则列入 `credibility.untrusted_intervals`。
- **账目**：`decode_account` 区分命中块字节、修复辅助块（复用命中块）与
  `repair_extra`（计划外额外解码块）；与 `baseline_account.json` 对照给出
  相对全量解码的节省字节与百分比。

## 6. SQLite 账目表

- `query_runs`：每查询一行当前账目（主键 `query_id`，重复执行 upsert，
  `execution_count` 递增，业务内容确定性替换）；
- `block_hits`：每查询每命中块的顺序、序号范围、偏移/条数、编码、双摘要核验状态、
  是否用于修复；
- `provenance_intervals`：片段每个来源区间（`value`/`repaired`/`gap`）的
  全局序号、来源块与块内偏移，可逐区间回溯；
- `adjudications`：`overlap` / `gap` / `repair` / `corruption` 四类裁决；
- `decode_account`：解码字节、块数、压缩比与全量基准节省；
- `execution_log`：每次写入的执行审计。

`python -m seis_archive.cli ledger show <query_id>` 可直接回看某片段的来源链。

## 7. 验收与测试

```bash
python -m pytest tests/            # 单元 + 临时目录端到端验收（含三类场景）
python -m unittest discover -s tests -v
```

`verify` 对 11 条查询执行 118 项细项核对，包括：

- 装载错误的 `record_id` 与 `field_path`；
- 27 个块基准解码与内嵌真值切片逐点一致（3 个故障块除外且必须被检出）；
- 每条查询的序号换算、命中块集合、偏移表独立重算一致；
- 片段有效值与 `waveforms.npz` 真值逐点相等，缺口位置必须为空标记；
- 来源区间连续覆盖且可回溯到 `baseline/decoded_blocks.npz`；
- 账目恒等式、SQLite 快照与临时副本重放的签名一致性；
- 三类必查场景的硬编码分支断言（见 `samples/README.md` 表格）。

## 8. 代码结构

```
seis_archive/
  model.py       # 数据模型、ISO 时刻 <-> 采样序号精确换算、JSON 工具
  paths.py       # 仓库内固定目录与文件名
  codec.py       # delta / bitpack 无损编解码、摘要、.blk 容器
  sample_gen.py  # 固定种子样本与三类场景/注入生成
  loader.py      # 记录+配置装载与引用一致性校验
  index.py       # 分块规划、BlockIndex 二分与偏移计划
  archive.py     # 归档、清单/压缩账目、注入应用、块解码核验
  retrieve.py    # 回取主流程、合并/裁决/修复/账目、产物持久化
  ledger.py      # SQLite schema 与确定性 upsert/签名
  benchmark.py   # 全量顺序解码基准
  verify.py      # 验收器与场景专项断言
  report.py      # Markdown 报告
  cli.py         # argparse 命令行
tests/test_kernel.py
```
