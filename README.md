机械加工车间的计量统计工程师每季要对新一批量具重复性试验做复核，读数台账按操作者、工件编号与重复测量值组织，并记录量具编号、测量时刻与异常读数标记。工程师据此判定量具能否继续承担工序检验，并向工艺部门交代哪些操作者或工件组合需要复测。近期复核发现：同一批读数换用不同的评估配置与分组顺序后，量具能力指标的区间上下限跳变明显，个别批次的放行结论在不同轮次之间来回翻转；某一操作者出现系统性偏移读段后，区间被拉宽到无法判定；少量极端离群读数出现时指标整体被抬高；连续复核大批批次时单批耗时与常驻内存随批次累积上升，难以在同一工作时段内完成全部批次的复核。

运行条件：
运行环境为 Linux（WSL Ubuntu），C++ 编译器与构建工具可用，无第三方统计包，读数台账与独立参照结论由本地文件提供。

业务要求：
1. 对每个含至少两名操作者与至少两个工件的批次，输出重复性、再现性方差分量与合成量具能力指标，并与独立取得的量具能力参照结论逐批次比较，可放行或需复测的判定错配批次数须为零；允许指标数值与参照存在小量差异，但判定档位不得与参照相反。
2. 同一批次读数在评估配置改变（区间评估配置与分组处理次序均变动）时，区间实际覆盖的实测比例不低于名义覆盖水平减 0.03，且配置之间区间上下限的相对差异不超过 2%；允许区间宽度在覆盖达标前提下变化，不得以张开区间换取覆盖。
3. 对含系统性偏移操作者的批次，指标区间可被拉宽，但仍须给出可定位到该操作者与受影响工件组合的诊断结论，此类批次被判为可放行的条数为零；允许区间放宽，不得以整批判为需复测来规避定位。
4. 当批次含不超过总读数 2% 的极端离群读数时，合成能力指标相对不含离群读数的同批读数的变化幅度不超过 10%，且离群读数须在诊断清单中逐条出现，漏列条数为零；允许指标轻微上移，不得以丢弃整组重复测量换取稳定。
5. 单操作者、单工件、重复测量值完全相同的边界形态须显式给出不参与能力判定的批次或组合名单与原因，不得静默丢弃，边界条目须逐条出现，崩溃与非数值输出次数为零；上述边界形态在批次中可占比不超过三成。
6. 连续评审不少于 300 个批次时，整批评定耗时不超过 240 秒，同时进程峰值常驻内存不超过 320 MiB；允许以峰值内存上浮不超过 20% 换取耗时达标，但该让步不得使逐批次判定错配与覆盖下限放宽。
7. 批次与读数规模扩至约三倍时，逐批次判定错配零条与区间覆盖下限保持不变，耗时增幅不超过 2.5 倍、峰值内存增幅不超过 2 倍；评估质量指标不得因规模扩大而放宽。
8. 同一批次读数与同一评估配置连续两次评估时，方差分量、合成能力指标、区间上下限与两档结论逐字段一致，两次运行耗时相对差不超过 10%；不同工件组合可并行处理，但结果不得依赖运行次序。

验收：
逐批次放行判定与独立参照零错配，区间实测覆盖与上下限稳定共同达标，耗时与峰值内存受限互换且不牺牲判定与覆盖。

---

## 实现与使用

本仓库提供一个可直接构建的 C++17 复核内核，只依赖标准库与本地文件。实现要点：

- 台账按批次流式解析；正常按批号连续组织的台账只保留当前批次，三倍规模时按批次范围并行处理。
- 交叉随机量具 GRR 使用读数级两因素 ANOVA 矩估计，输出重复性、操作者、交互、再现性、工件与 GRR 方差分量。
- 极端读数先逐条列出，再用同组合剩余读数的中位数替换单条读数；不丢弃整组重复测量。
- 系统性操作者偏移按“同工件跨操作者对照”定位到操作者×工件组合；命中后该批直接判复测。
- 单操作者、单工件、全常数重复组合显式写入 `boundary_list`，不参与能力判定且不静默丢弃。
- 区间为确定性的 Satterthwaite-delta 保守区间；评估配置名和分组次序不会改变逐批字段。

### 构建

```bash
./build.sh
# 或
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=/usr/bin/g++
cmake --build build -j"$(nproc)"
ctest --test-dir build --output-on-failure
```

构建产物为 `build/gauge-review`，并在同目录提供 `gauge_review`、`gage-review`、
`gage_review`、`gsb_review`、`review_kernel`、`gauge_rr` 等价入口。

### 命令行

```bash
build/gauge-review process artifacts/corpus/base/ledger.csv \
  --reference artifacts/corpus/base/reference.json \
  --output artifacts/runs/manual/base-report.json

build/gauge-review process artifacts/corpus/triple/ledger.csv \
  --reference artifacts/corpus/triple/reference.json \
  --config stable-b --group-order reverse \
  --output artifacts/runs/manual/triple-report.json

build/gauge-review bench artifacts/corpus/base/ledger.csv \
  --reference artifacts/corpus/base/reference.json --runs 3
```

常用选项：

- `--input PATH` / `--ledger PATH`：台账文件；传目录时自动选择 `ledger.csv`。
- `--reference PATH`：JSON 或 CSV 独立参照；传目录时自动选择 `reference.json`。
- `--output/--json PATH`、`--csv PATH`：落盘 JSON 与逐批 CSV。
- `--format json|csv|none`：标准输出格式。
- `--config canonical|stable-a|stable-b|fast`：评估配置名；区间口径保持稳定。
- `--group-order canonical|reverse|input`：接受不同分组次序；逐批结果不变。
- `--confidence P`、`--interval-z Z`、`--threshold T`：覆盖水平、区间乘数与判定阈值。
- `--threads N`：并行批次范围数；不指定时按批次规模自适应。
- `--strict-reference`：存在判定错配时返回码 2。
- `--selftest`：内置冒烟自测。

### 验收

```bash
bash scripts/run_acceptance.sh
```

该脚本构建并运行 `gauge_tests`，随后对 `artifacts/corpus/{base,triple}` 逐批复核，
检查零判定错配、区间覆盖、配置/次序端点上界稳定、偏移定位、离群逐条列出、离群
配对指标稳定、边界名单完整、确定性、非有限值、300 批耗时/常驻内存和三倍规模
耗时/内存增幅。报告写入 `artifacts/runs/acceptance/acceptance-report.json`，
人读摘要写入 `artifacts/runs/acceptance/summary.txt`。
