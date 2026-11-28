# 支付清算备份集完整性巡检与修复内核

面向银行支付清算中心磁带库 / 近线磁盘备份恢复场景的本地巡检内核：读入备份集与
备份时登记的块级 CRC32C 清单，逐块重算比对定位静默损坏块，再用同文件内按条带
组织的 Reed-Solomon 纠删码校验分片（或镜像副本）重建受损数据块，重建后重算
块级校验与文件级 SHA-256 摘要，最后输出可交审计的巡检、修复记录与统计报告。

全部样本由固定种子的确定性生成器构造，**仅使用 Python 3 标准库**
（`hashlib`、`json`、`struct`/`os` 等，CRC32C 与纠删码均为库内自实现），
不访问任何真实清算系统或外部服务。

## 目录结构

```text
.
├── payclear_inspect/          # 巡检修复内核
│   ├── crc32c.py              # 块级 CRC32C（Castagnoli，反射多项式查表实现）
│   ├── rng.py                 # SplitMix64 确定性伪随机源
│   ├── galois.py              # GF(2^8) 有限域运算与矩阵求逆
│   ├── reedsolomon.py         # Reed-Solomon 条带纠删编/解码（Cauchy 矩阵）
│   ├── manifest.py            # 批次目录布局、清单结构、原子 JSON 读写
│   ├── generator.py           # 确定性备份集生成与损坏注入
│   ├── inspector.py           # 逐块 CRC32C 巡检（三种状态）
│   ├── repair.py              # 条带纠删重建 / 镜像副本回退
│   ├── store.py               # 记录持久化与断点续跑
│   ├── report.py              # 审计报告（JSON + 中文文本，块级复算校验）
│   └── cli.py                 # 命令行主入口
├── tests/                     # unittest 单元与端到端测试（26 个）
├── docs/任务需求.md            # 原始业务需求存档
├── run_demo.sh                # 一键示例（含中断续跑演示）
└── localdata/                 # 运行期产出（已 gitignore，不入库）
```

## 环境要求

- Linux / WSL Ubuntu，Python 3.8+（开发验证于 Python 3.14）
- 无第三方依赖，不需要 `pip install`

## 快速开始

```bash
# 一键：生成 -> 巡检修复 -> 审计报告 -> 中断续跑演示 -> 测试
bash run_demo.sh

# 或分步骤执行
python3 -m payclear_inspect generate --root localdata --seed 20261129
python3 -m payclear_inspect run      --root localdata --batch-id batch_seed20261129
python3 -m payclear_inspect report   --root localdata --batch-id batch_seed20261129

# 运行测试
python3 -m unittest discover -s tests -v
```

## 产出布局

```text
localdata/<batch_id>/
├── backup/
│   ├── manifest.json            # 备份清单：块级 CRC32C、文件 SHA-256、条带参数
│   ├── corruption_plan.json     # 损坏注入描述（翻转块、偏移、原值/注入值）
│   ├── pay00x.*.dat             # 备份数据文件（部分已注入损坏/截断）
│   └── _redundancy/
│       ├── *.parity             # RS 校验分片打包（按条带顺序，每分片一块大小）
│       └── *.mirror             # 镜像副本打包（replicated 文件）
├── records/
│   └── <file>.json              # 每个文件一份“巡检+修复”原子记录
└── reports/
    ├── audit_report.json        # 机器可读审计报告
    └── audit_report.txt         # 中文文本审计报告
```

## 业务要求对应实现

1. **确定性生成器**：SplitMix64 固定种子派生逐文件随机流，生成数据块、RS 校验
   分片与镜像副本，登记块级 CRC32C 与文件级 SHA-256，并写出损坏注入描述；
   JSON 以排序键、固定缩进原子写入，同种子重复运行所有产物逐字节一致
   （`tests/test_end_to_end.py::test_generator_is_deterministic`）。
2. **三种巡检状态**：`ok`（完好）、`corrupted`（损坏）、`length_mismatch`
   （长度不符）。长度不符时直接判定并记录期望/实际长度，**不进入逐块比对**。
3. **损坏块定位**：记录块编号、字节偏移（`块编号 × 块大小`，口径取自清单声明的
   `block_size`）、期望/实际 CRC32C，并标注所属文件、批次与条带
   （`条带 = 块编号 // k`）。
4. **两种重建方式**：`stripe_erasure`（条带纠删，GF(2^8) 上 Cauchy 矩阵
   Reed-Solomon，任取 k 个健康分片重建，支持同条带多块同损）与
   `mirror_fallback`（镜像副本回退，副本块 CRC 先校验再使用）。
5. **超上限保护**：条带内健康分片少于 k 时抛出 `UnrecoverableError`，条带标记
   不可恢复并输出失败原因与所需健康块数量；**绝不写入猜测数据**，受损字节原样
   保留，且仅影响该条带，其他条带照常重建。
6. **修复后复检**：逐文件重算全部块 CRC32C 与 SHA-256 并与备份清单比对，结论
   区分完全恢复、部分恢复（有块恢复但仍有失败块）、修复失败（含长度不符）。
7. **断点续跑**：每个文件处理完成后以“临时文件 + `os.replace`”原子落盘一份
   完整记录；重跑时跳过已完成文件、从下一个未完成文件继续，不会重复报告或遗漏
   中断前未写结论的文件，续跑统计与一次性运行逐字段一致（测试含模拟进程中断）。
8. **审计报告**：按文件与批次汇总总块数、损坏块数、修复成功/失败数及失败原因，
   并附 `recompute_check`：由块级记录逐条复算汇总并与文件级统计核对，保证报告
   数字可独立复算。

## 内置样本覆盖的场景

| 文件 | 保护方式 | 注入情形 | 预期结果 |
| --- | --- | --- | --- |
| `pay001.ec.dual.dat` | RS(k=4,m=2) | 条带0坏1块、条带1坏3块超限 | 部分恢复 |
| `pay002.ec.multi.dat` | RS(k=4,m=2) | 同条带同时坏2块（达到上限） | 完全恢复 |
| `pay003.ec.overlimit.dat` | RS(k=4,m=2) | 同条带坏3块，超过 m=2 | 修复失败 |
| `pay004.ec.partial.dat` | RS(k=4,m=2) | 非整块末块损坏（零填充+截断） | 完全恢复 |
| `pay005.mirror.ok.dat` | 镜像 | 单块损坏 | 完全恢复（镜像回退） |
| `pay006.mirror.multi.dat` | 镜像 | 3 个不同镜像对各坏1块 | 完全恢复（镜像回退） |
| `pay007.ec.truncated.dat` | RS(k=4,m=2) | 截断一块长度 | 长度不符，修复失败 |
| `pay008.ec.clean.dat` | RS(k=4,m=2) | 无损坏 | 完好 |

## 验收口径

- 以确定性原始备份与块级清单为独立依据：测试中用生成器随机流**独立重建**原始
  字节，与恢复后文件逐字节比对，并核对 SHA-256。
- 损坏状态、损坏块编号/偏移、期望/实际 CRC 与 `corruption_plan.json` 逐条核对。
- 审计统计由块级记录复算，`recompute_check.all_consistent = true`。
