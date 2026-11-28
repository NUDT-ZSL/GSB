# 天文馆虚拟观测向导决策内核

这是面向天象厅交互穹幕原型阶段的可重复运行向导内核。项目只使用 Python 3 标准库，不访问真实天文服务。仓库内的固定种子生成器会产出样本天球目录、2026 年逐日行星/月亮位置表、观众交互序列、增量修改清单和参考真值。

核心目标是让“何时讲解、讲哪个星座、讲多重、为什么推迟”成为可审计的确定性计算，而不是直接绑定穹幕渲染层。

## 快速运行

环境：Linux / WSL Ubuntu，Python 3.10+。

```bash
# 一键生成样本、全量推演、独立参考复核、增量重算与逐步比对
python3 -m star_guide demo --out artifacts/demo

# 分步执行
python3 -m star_guide generate --out artifacts/sample --seed 20261115
python3 -m star_guide run --data artifacts/sample --out artifacts/run
python3 -m star_guide verify \
  --data artifacts/sample \
  --timeline artifacts/run/timeline.json
python3 -m star_guide incremental \
  --data artifacts/sample \
  --mutations artifacts/sample/mutations.json \
  --out artifacts/incremental

# 单元测试
python3 -m unittest discover -s tests -v
```

`demo` 成功时进程退出码为 `0`，并输出三类复核结果：

- `run/report.json`：全量推演汇总。
- `verification_report.json`：独立参考回放逐步骤一致性及真值校验。
- `incremental/incremental_report.json`：增量与全量逐步骤比对。

## 样本

默认种子为 `20261115`，样本观测条件为：

- 季节：秋季
- 纬度：北纬 `31.23°`
- 时刻：`2026-11-15T13:00:00+00:00`（上海当地约 21:00）
- 交互：32 步，包含停留、拖拽、缩放和点选

样本预期结果：

- 当季可观测候选：`AND, ARI, CAS, CYG, PEG, PER, PSC, TRI`
- 观众实际注视：`AND, CAS, PEG`
- 三级提示：`PER` 轻提示、`TRI` 重点提示、`ARI` 收束提示
- 已观测但未提示（记忆抑制）：`AND, CAS, PEG`
- 既未观测也未提示（预算不足）：`CYG, PSC`
- `AQR` 因视星等超出范围排除；`OCT/HER/SER/OPH` 因地平线遮挡排除

样本位置表是确定性合成数据，用于验证决策内核，不用于真实天文预报。

## 输出

`run` 命令写出：

| 文件 | 内容 |
| --- | --- |
| `timeline.json` | 输入摘要、模型参数、每步兴趣度、警觉值、状态、提示和记忆记录 |
| `diagnostics.jsonl` | 每步一行，便于外部工具复盘 |
| `report.json` | 提示序列、覆盖报告、遗漏原因、记忆命中、可见性依据 |
| `manifest.json` | 输入/输出 SHA-256 与运行摘要 |

`incremental` 命令额外写出：

| 文件 | 内容 |
| --- | --- |
| `incremental_report.json` | 受影响区间、逐步比对、首个不一致步骤与采用结果 |
| `full_timeline.json` | 修改后全量重算时间线 |
| `incremental_timeline.json` | 前缀快照复用后的增量时间线 |
| `mutated_interactions.json` | 应用全部局部调整后的交互序列 |
| `diagnostics_full.jsonl` / `diagnostics_incremental.jsonl` | 两条路径的逐步诊断 |

## 业务错误码

错误同时写入 `error.json`、`report.json` 和进程退出码。若错误发生在交互序列中途，已完成步骤仍保留在 `timeline.json` 与 `diagnostics.jsonl` 中。

| 业务码 | 退出码 | 含义 |
| --- | ---: | --- |
| `E_MISSING_MEMBERSHIP` | 10 | 恒星缺少星座归属 |
| `E_TIME_OUT_OF_RANGE` | 11 | 观测时刻超出逐日位置表范围 |
| `E_UNKNOWN_CONSTELLATION` | 12 | 交互或恒星引用了不存在的星座 |
| `E_TIME_REVERSED` | 13 | 交互逻辑时间倒序 |
| `E_INVALID_INPUT` | 14 | 数据格式、动作或取值范围非法 |
| `E_IO` | 15 | 输入/输出失败 |
| `E_INCREMENTAL_MISMATCH` | 20 | 增量结果与全量重算不一致 |
| `E_REFERENCE_MISMATCH` | 21 | 独立参考回放或真值核对失败 |
| `E_INTERNAL` | 99 | 未预期内部异常 |

增量不一致时不会静默采用增量值：`incremental_report.json` 保留两边结果与首个不一致步骤，`adopted_result` 为 `null`，进程以 `20` 退出。参考复核失败时以 `21` 退出。

## 代码结构

```
star_guide/
  astronomy.py     # UTC、恒星时、地平高度、合成天体位置
  cli.py           # generate/run/verify/incremental/demo
  engine.py        # 输入校验、可见性、注意度、警觉、提示、记忆
  generator.py     # 固定种子样本与真值
  incremental.py   # 局部修改、前缀快照复用、逐步比对
  reference.py     # 不调用引擎决策函数的独立参考回放
  reports.py       # 覆盖、遗漏、记忆和可见性报告
  runner.py        # 文件读写与失败诊断落盘
tests/
  test_kernel.py
docs/
  MODEL.md
```

## 设计边界

- 天球坐标、星座中心、季节代表性和行星轨道均为合成模型；星座成员和视星等由目录显式给出。
- 候选星座必须同时满足：属于当季代表星座、星座中心高于地平线、至少两颗成员星同时满足星等与地平高度限制。行星/月亮位置用于补充候选附近的可见动态目标证据，不能让全体恒星过暗的星座绕过星等限制。
- 兴趣度表达的是“当前交互证据下的注视投入”，不是观众生理注意力测量。
- 增量复用前缀状态快照；由于注意度、警觉、提示与记忆构成前向递推，保守依赖边界为最早变更步骤到序列末尾。内核再将增量结果与全量结果逐步核对，不以性能为由跳过正确性检查。

完整公式、阈值和审计字段见 [docs/MODEL.md](docs/MODEL.md)。
