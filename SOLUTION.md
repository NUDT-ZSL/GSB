# 山区步道巡检终端 × 边缘站：匹配、就地转码排程与诊断系统

纯 Python 标准库实现（`json` / `argparse` / `sqlite3` / `hashlib` / `unittest` 等），
Python 3.10+ 可直接运行，无需安装第三方依赖。输入输出均为 UTF-8 JSON，时间戳为整数逻辑时刻 `tick`。

## 快速开始

```bash
# 1) 生成固定种子的确定性雨季巡检输入（默认 7 终端 / 7 边缘站 / 26 包 / 14 事件）
python3 cli.py gen --seed 20261202

# 2) 建统一目录 + 匹配 + 排程 + 回退 + 写 JSON/SQLite + 回放验证
python3 cli.py run

# 3) 逐窗口回放验证（11 项不变量 + SQLite 交叉核对）
python3 cli.py verify

# 4) 逐站占用诊断视图（可筛选）
python3 cli.py diagnose                         # 全部站点
python3 cli.py diagnose --station EDGE-06       # 只看西沟小站
python3 cli.py diagnose --window EV-T07-1       # 只看某链路窗口
python3 cli.py diagnose --package PKG-0016      # 定位某个包被挤出的原因
python3 cli.py diagnose --station EDGE-01 --format json

# 5) 人工边界样本 + 跨目录逐字节复现核对
python3 cli.py boundary

# 6) 一键全流程
python3 cli.py demo

# 测试
python3 -m unittest discover -s tests -v

# 或使用脚本
bash scripts/demo.sh
```

默认路径：输入 `input/rainy_season/`（`gen` 默认产物），输出 `output/rainy_season/`
（`catalog.json`、`plan.json`、`verify_report.json`、`ledger.sqlite3`）。
边界样本在 `samples/boundary/`，每个样本含四份输入 + `expected.json`（手工推导结论），
推导过程见 `samples/boundary/HAND_DERIVATION.md`。

## 目录结构

```
cli.py                     # 根入口：python3 cli.py <command>
edgeops/
  model.py                 # 格式/采样精度归一化注册表、区间/时间数学、确定性 RNG、原因分类
  store.py                 # JSON 读写（UTF-8/LF/键序固定）、输入发现与装载
  generate.py              # 固定种子确定性生成器（脚本化雨季场景 + 种子填充实体）
  catalog.py               # 解析、去重合并、统一目录 catalog.json
  engine.py                # 候选匹配、EDF 排程、资源状态、回退、账目、缺失原因归集
  ledger.py                # sqlite3 台账写入与 diagnose 文本/JSON 视图
  verify.py                # 独立回放验证、边界样本核对、跨目录复现检查
  cli.py                   # argparse 子命令
samples/boundary/b01..b05/ # 人工边界样本 + expected.json
tests/test_edgeops.py      # unittest（边界样本、复现性、雨季场景不变量）
input/rainy_season/        # 确定性生成的旗舰输入（可随时用 gen 重建）
output/rainy_season/       # 旗舰运行产物
```

## 输入文件约定

目录下四个 JSON（文件名也支持 `*package*.json` 等关键词发现，或用
`run --packages-path ...` 显式指定）。顶层可以是数组，或含
`packages / terminals / stations / events` 键的对象（生成器使用后者并带 `seed` 元数据）。

- `packages.json` 作业包：`package_id, terminal_id, size, staging_need, priority(1最高),
  deadline, transcode_ticks, source_format, target_format, source_sample_bits,
  target_sample_bits, source_sample_rate, target_sample_rate, declared_at, revision`。
  同一 `package_id` 可出现多条声明（去重演练）。
- `terminals.json` 终端能力：`terminal_id, battery, battery_drain_per_tick, storage_free,
  codecs[], base_stations[]`。
- `stations.json` 边缘站台账：`station_id, storage_capacity, storage_used, transcode_units,
  service_windows[[s,e]], ingest_codecs[], transcode_rules[{from_format,to_format,
  from_sample_bits,to_sample_bits,from_sample_rate,to_sample_rate}],
  sample_precisions[], sample_rates[], serves_base_stations[{base_station_id,route_rank}]`。
  同一 `station_id` 可重复登记。
- `events.json` 上线事件序列：`event_id, terminal_id, base_station_id, online_at, window_end,
  link_rate`；窗口为半开区间 `[online_at, window_end)`。

格式别名（`jpg/jpeg/image/jpeg`、`heic/heif`、`h265/hevc`、`pcm_s16le/s16le` 等）
在 `model.canon_format` 中归一到 `JPEG/PNG/HEIC/RAW/H264/H265/GPX/CSV/PCM_S16/PCM_S24`；
采样精度（bits）与采样率（Hz）归一为整数，转换需求与台账规则统一成六元组
`(源格式,源bits,源rate,目标格式,目标bits,目标rate)` 做精确可比。

## 去重与合并规则（catalog.dedup_rules 明文输出）

- 作业包/终端：按 ID 分组，规范条目取 `revision` 最大；并列取 `declared_at`/`registered_at`
  最大；再并列取输入顺序最前者；重复条数计入 `declaration_count`。
  旗舰样本中 `PKG-0003` 有 revision 1/2 两条声明，合并后采用 revision 2（截止 620）。
- 边缘站：标量台账字段（容量、已用空间、单元数、服务时段等）取最新快照
  （旗舰样本 `EDGE-01` 第二次登记把 `storage_used` 更新为 320）；
  能力集合（可收格式、转码规则、基站路由、精度/率表）跨重复登记规范化去重取并集，
  `registration_count` 记录登记次数。
- 事件：按 `event_id` 去重保留首次，再按 `(online_at, event_id)` 排序。

## 匹配与排程语义

1. **候选宇宙**：包所属终端的每个上线事件（链路窗口）× 该事件基站有台账路由的边缘站。
2. **静态匹配**（`evaluate_candidate`）逐候选输出 7 个布尔子检查与阻断码：
   `codec_ingest / codec_conversion / sample_precision / storage_static / battery_static /
   window_fit / deadline_theory`。`viable` 为全部通过。
   - 传输 tick `ceil(size/link_rate)`；单包独立窗口判定 `recv_ticks <= window_len`。
   - 理论最早转码完成 = 最早接收完成后，在站点服务时段内取连续槽位 + `transcode_ticks`，
     且 `<= deadline`。
3. **排序**：`(deadline 升序, priority 升序, size 升序, package_id 升序)`——
   截止早的包（EDF）优先，同截止时小包先占位以提升窗口吞吐；每个决策都带
   `order_explanation`，取舍可解释。
4. **资源放置**（按候选偏好 `(route_rank, station_id, online_at, event_id)` 逐个尝试）：
   - 链路：同一事件的接收区间串行游标，`recv_start=link_cursor[event]`，
     `recv_end=recv_start+recv_ticks`，必须 `<= window_end`；
   - 电量：终端累计耗电 + 本包能耗 `<= battery`；
   - 存储：站点 `storage_used(基线)+Σ staging_need` 含本包 `<= storage_capacity`；
   - 转码：为每个单元计算 `max(释放时刻, 单元空闲时刻)` 后在服务时段内最早槽位，
     选最早完成的单元；单元内区间严格不重叠，跨单元并行不超过 `transcode_units`；
     `tc_end <= deadline`。
5. **回退**：首选候选放置失败即按偏好尝试次优 `(站点,窗口)`；若最终选中的不是第一个可行候选，
   写一条 `fallbacks` 记录，含 `trigger_code`、首选阻断证据、全部尝试链与最终选择理由
   （`plan.fallbacks` 与 SQLite `fallbacks` 表）。存储突破的典型链路见旗舰样本
   `FB-0001 PKG-0018：EDGE-06(storage_overflow, 300+30>300) → EDGE-07`，
   边界样本 `b01` 手工复现同一情形。
6. **原因归集**：包级漏斗判定（不把某个次选站的阻断当成整包结论）：
   - `CAPABILITY_MISSING` 能力缺失：可达候选中无一通过编解码/采样能力；
   - `CAPACITY_INSUFFICIENT` 容量不足：具备能力的候选在暂存空间/电量门（静态或动态累计）被阻断；
   - `WINDOW_EXPIRED` 窗口过期：链路窗口放不下传输、串行队列溢出，或转码无法在截止/服务时段内完成。
   输出 `primary_reason`（优先级 能力 > 容量 > 窗口，确定性）+ `all_reasons`（全部命中类）
   + `reason_details`（带数值证据）+ 面向班组的中文 `ops_note`。

## 产物

- `output/rainy_season/catalog.json`：归一化目录（含注册表、去重规则、条目、告警）。
- `output/rainy_season/plan.json`：`summary`、`package_decisions`（含每包全部候选评估、
  排序说明、选中区间/理由或未匹配原因）、`schedule_by_station_window`、
  `station_accounts`（逐站逐窗口包数/存储/工时/链路占用）、`terminal_accounts`、
  `fallbacks`、`unmatched`。
- `output/rainy_season/ledger.sqlite3`：`assignments / station_window_accounts /
  station_totals / terminal_accounts / fallbacks / unmatched / candidate_checks` 表，
  `diagnose` 命令用 SQL 按站点/窗口/包筛选。
- `output/rainy_season/verify_report.json`：11 项回放检查明细。
- `output/boundary_report.json`：边界样本与复现核对结果。

## 确定性与可复现

生成器使用自带的 mulberry32 确定性 RNG（不使用全局随机状态、不读取时钟/路径），
JSON 以 `sort_keys=True, ensure_ascii=False, indent=2` + LF 写出，清单含四个文件的
SHA-256。已验证：同种子同参数在重复运行与不同工作目录下 `diff -r` 逐字节一致
（`cli.py boundary` 内置子进程跨目录核对；`tests` 中亦有覆盖）。

## 验收对照

- 逐包匹配站点满足声明需求：`verify` 的 `match_satisfies_requirements` 对每个已排包
  重算 `evaluate_candidate` 必须全部可行；边界 `b03` 断言部分能力站被阻断、全包到完整站。
- 逐站占用与已排包累加一致且不超上限：`storage_accounts` 重算窗口/站点账目并比对
  `plan` 字段，`verify_database` 再交叉核对 SQLite，且 SQL 直查单元重叠与超限。
- 不可匹配原因与手工推导一致：`samples/boundary/b01..b05/expected.json` 给出逐包状态、
  站点/窗口/区间、回退链、站点账目与首要原因，`boundary`/`unittest` 逐项断言。
- 旗舰种子场景（`input/rainy_season`）稳定呈现：1 个能力缺失（`PKG-0010` 96kHz 转换无人支持）、
  4 个窗口过期（如 `PKG-0008` RAW 大包在 8 rate 短窗需 25 tick）、4 个容量不足
  （T-05/EDGE-05 小站与低电量）、4 条回退（含 `PKG-0018` 存储回退），
  全部 26 包中 17 包合法排程且 11 项回放检查全过。
