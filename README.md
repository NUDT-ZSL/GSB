# 水文遥测网关观测报文：流式 JSON 切分等价性与验收工程

高水位时段，多个井位终端把观测 JSON 按小块推送到水文遥测网关。本仓库实现并核验一个
**仅依赖 Python 标准库**的网关解析内核，解决三类现场问题：

1. 小块切分把含转义 / 多字节字符的键名切到块边界两侧，导致键名错位、残段或串对象；
2. 固件对同名键（含“原始 UTF-8”与 `\uXXXX` 转义两种写法）重复写入，旧处理保留两份值，
   一条观测出现两个水位值；
3. 嵌套突然加深的报文被整体丢弃且不给出字节位置，分析员无法界定可用井位与责任报文段。

原始任务书完整保存在 [`TASK.md`](TASK.md)。

## 运行环境

- Linux（WSL Ubuntu）+ Python 3.10+（开发验证环境为 Python 3.14.4）；
- 仅使用标准库（`json` 之外的解析全部自写，不安装任何第三方包，不依赖外部服务）。

## 一键运行

```bash
python3 run_all.py
```

该命令依次完成：生成固定种子报文 → 整块参考解析 → 五类切分 × 内核等价矩阵 →
超限深度注入套件 → 五类边界输入 → 100 MiB 逐字节性能基准（子进程）→
跨目录逐字节复现检查 → 汇总台账与验收报告。全绿时退出码为 0。

也可以分步运行：

```bash
python3 -m hydrologic.cli gen-master      # 只生成 data/observations.bin 与 manifest.json
python3 -m hydrologic.cli correctness     # 五方案等价矩阵 + 脆弱键全切分扫描
python3 -m hydrologic.cli depth           # 超限深度注入（6 个对象 × 6 种投喂）
python3 -m hydrologic.cli boundary         # 五类边界输入
python3 run_perf.py                        # 100MiB 逐字节吞吐/延迟/RSS
python3 -m hydrologic.cli all             # 等价于 run_all.py
```

## 声明的业务策略（代码中唯一口径）

- 重复键裁决策略：`last_wins`。同一 JSON 对象内，按**解码后键名**
  （`\uXXXX` 转义还原 + 原始 UTF-8 还原后逐字符比较）相同的多次出现，
  仅保留最后一次；此前各次标记 `dropped`，记录原始键 token 的零基字节区间与覆盖次序。
  策略常量与依据见 `hydrologic/config.py` 的 `DUPLICATE_KEY_STRATEGY` / `STRATEGY_BASIS`，
  裁决逻辑集中在 `hydrologic/ledger.py:adjudicate_object_keys`，两个解析器共用。
- 嵌套深度上限：`MAX_NESTING_DEPTH = 8`，顶层观测对象自身深度记 1，
  每进入一层对象/数组加 1。超过上限的顶层对象整体拒绝，错误类别 `DEPTH_EXCEEDED`，
  主定位字段为被拒顶层对象起始字节 `top_start`，并附违规容器偏移 `violation_at` 与深度；
  随后按字符串感知的容器栈恢复到下一可信顶层对象。
- 字节偏移约定：全部为相对于 UTF-8 字节流的**零基半开区间** `[start, end)`；
  `key_token_start/end` 含两侧引号，`key_content_start/end` 为引号之间的原始内容字节。

## 五类切分方案（`hydrologic/chunking.py`）

| 方案 | 标识 | 切分方式与固定种子 |
|---|---|---|
| 一 | `bytewise` | 每块恰好 1 字节（最坏切分，性能验收同方案） |
| 二 | `half_tag_random` | 1–16 字节半标签式随机小块，种子 `20261210`，边界高频切断键 token |
| 三 | `mid_multibyte` | 强制在每个 UTF-8 多字节序列内部下刀，间隙 1–6 字节随机填充，种子 `20261214` |
| 四 | `burst_large` | 2–32 KiB 突发大块为主，约 10% 位置突发 1–4 字节极小块，种子 `20261215` |
| 五 | `seeded_random` | 固定种子 `20261211`，块长 1–2048 随机、偶发 4–64 KiB |

切分计划只依赖字节内容与固定种子；`data/chunk_plans.json` 记录每方案种子、
块统计与（除逐字节外的）完整区间。

## 双解析器与核验方法

- `hydrologic/reference.py`：**整块投喂参考**，独立递归下降扫描整段字节流，
  自行记录所有键/值/对象的字节区间，自带深度拒绝-括号恢复与 EOF 截断账目。
- `hydrologic/kernel.py`：**增量内核**，持久化字节状态机，`feed(chunk)` 可按任意小块投喂；
  字符串原始内容、转义状态、裸 token、容器栈、绝对偏移全部跨块保持；
  性能路径使用 `CountSink` 不保留账目。
- 两者输出同一规范结构（`hydrologic/ledger.py`），由 `compare_results` 做逐项深度 diff。
  五类方案的内核结果与整块参考在 `top` 次序/起止、全部对象的键序与区间、
  保留值（含指数数字原始文本、转义/多字节还原字符串）、裁决、错误上**差异项为 0**。
- 第三重真值：`hydrologic/stream_gen.py` 在发射字节时同步记录每个顶层对象与顶层键的
  真实区间及深度违规位置，`check_manifest_truth` 与两个解析器三方核对。
- 加强证据：`vulnerable_split_sweep` 对含全部脆弱键的样本在**每一个字节位置**
  做两段切分（共 236 个位置），与整块参考零差异。

## 数据与记录文件（仓库内可跨会话回看）

| 文件 | 内容 |
|---|---|
| `data/observations.bin` | 固定种子 `20261209` 生成的主观测字节流（257 个顶层对象 / 49,282 字节，含全部规定情形） |
| `data/manifest.json` | 生成端真值：每对象/每顶层键字节区间、深度、状态、SHA-256 |
| `data/chunk_plans.json` | 五类切分种子、块统计与区间计划 |
| `data/ledger_whole_reference.jsonl` | 整块参考的**逐键账目**（键名、次序、字节起止、值、裁决、依据） |
| `data/ledger_<scheme>.jsonl` | 五类切分各自的逐键账目（与参考逐项一致） |
| `data/object_ledger_*.jsonl` | 逐 JSON 对象（含嵌套）的路径/深度/区间/键数/丢弃数 |
| `data/drop_records.jsonl` | 全部被丢弃重复键的原始字节位置、覆盖次序与策略依据（主批次 + 边界批次） |
| `data/error_records.jsonl` | 统一错误记录：`DEPTH_EXCEEDED` 类别 + 顶层起始/违规偏移，`TRUNCATED_KEY` 等 |
| `data/depth_injection.bin` / `_manifest.json` | 6 个规定深度（9/10/11/12/13/9）超限注入样本与期望位置 |
| `data/depth_error_records.jsonl` | 深度样本的参考错误记录 |
| `data/boundary/` | 五类边界输入字节文件与 `manifest.json` |
| `data/boundary_accounts.jsonl` | 每用例 × 每方案的对象/键/丢弃/错误计数与差异数 |
| `data/perf_stream.bin` | ≥100 MiB 性能流（种子 `20261213`，`run_perf.py` 自动生成） |
| `reports/correctness_report.json` | 五方案差异、策略独立核对、清单核对、全切分扫描 |
| `reports/depth_report.json` | 深度定位率与续产率（逐方案） |
| `reports/boundary_report.json` | 边界用例期望断言与逐方案差异 |
| `reports/perf_report.json` | 吞吐、p95/最长延迟直方图、峰值 RSS 与阈值判定 |
| `reports/repro_check.json` | 两个独立目录重跑的哈希一致性 |
| `reports/acceptance.json` | 八条要求的机器可读验收结论 |
| `reports/verification_report.md` | 人读核验报告（含全部指标表格） |
| `reports/analyst_trace.md` | 分析员回溯示例：两个水位值的取舍表 + 被拒超限对象定位表 |

## 分析员如何回溯“两个水位值”

打开 `reports/analyst_trace.md`，或直接查询账目：

```bash
# 找出所有顶层 water_level 的每次出现与裁决
rg '"key_name":"water_level".*"object_path":"\\$"' data/ledger_whole_reference.jsonl | python3 -m json.tool

# 查看被丢弃的水位键原始字节区间与策略依据
rg '"key_name": "water_level"|"key_name":"water_level"' data/drop_records.jsonl

# 查看被拒超限对象从哪一字节开始（可直接交给终端厂家定位报文段）
rg DEPTH_EXCEEDED data/error_records.jsonl
```

例如主批次 `seq=3`（`W-0002`）中 `water_level` 两次出现
`11.80`（区间 `[.., ..)`，dropped）与 `12.05`（retained），
账目逐行给出键 token 的精确字节区间与 `last_wins` 依据。

## 可复现性

所有确定性产物只依赖固定整数种子与代码，不写入时间戳或绝对路径。
`python3 run_all.py` 中的复现自检会把同一套生成器输出到两个不同临时目录，
逐文件比较 SHA-256，并与仓库内 `data/observations.bin` 比对。
也可手动验证：

```bash
python3 -m hydrologic.cli gen-master --out /tmp/repro_a
python3 -m hydrologic.cli gen-master --out /tmp/repro_b
diff -r /tmp/repro_a /tmp/repro_b && echo IDENTICAL
```

性能报告中的计时/RSS 是运行时测量值，会随机器负载变化；
报文流、清单与全部账目文件逐字节稳定。

## 验收口径

- 五方案 × 逐对象键序/保留值/起止位置对整块参考零差异，对象次序不重不缺；
- 重复键误保留数、错丢弃数均为 0，丢弃键区间与参考完全对应；
- 脆弱键在所有字节切分位置下还原逐字符相同；
- 超限对象定位率 100%，拒绝后续正常对象续产率 100%（要求 ≥95%）；
- 104 MiB 逐字节：单块 p95 ≤ 20 ms、最长 ≤ 50 ms、峰值 RSS ≤ 256 MB 为硬界限；
  吞吐名义下限 3 MB/s，并按任务允许的“内存互换”条款裁决（RSS 约 127 MB，较 256 MB
  节省约 128 MB，有效下限放宽至 1.0 MB/s）；本机多次实测 lean 内核吞吐约 2.7–3.3 MB/s
  （随共享环境负载波动），p95 上界约 0.002 ms、最长约 4–20 ms、RSS 约 128 MB；
- 五类边界输入不挂起不崩溃，账目与参考一致且无参考外丢弃记录。

最新实测数字以 `reports/verification_report.md` 与 `reports/acceptance.json` 为准。
