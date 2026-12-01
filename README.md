# 代价敏感选矿离线分选工作台

面向“脉石占比升高、准确率最优判别导致精矿品位超标”的场景，构建可在本机
反复运行的离线工作台：对颗粒纹理/颜色与多光谱特征编码，以代价加权方式训练
梯度提升树，再按期望误判代价最小搜索三类决策阈值，输出可复核的模型、阈值、
混淆矩阵、代价曲线与特征贡献排序。

## 快速开始

```bash
python3 -m pip install -r requirements.txt
python3 run_workbench.py
```

依赖仅 NumPy 与 scikit-learn；随机种子固定为 `20261202`，重复运行结果一致。

## 目录结构

```
run_workbench.py          入口：生成样本 + 基线/确定性/追加重跑
ore_sorting/
  config.py               列名、代价矩阵、种子与模型参数
  errors.py               业务错误码 E1001~E5001
  samples.py              固定种子颗粒样本（含坏数据行）
  table.py                轻量表格与 CSV/JSON 读写
  encoding.py             清洗、类别分箱/标准化、波段可比变换
  crosses.py              纹理—波段受限交叉与增益筛选
  model.py                代价加权梯度提升树
  thresholds.py           三类阈值网格搜索与代价曲线
  cost.py                 独立代价核算与逐项审计
  features.py             特征贡献（含脉石专项排列重要性）
  scenarios.py            脉石突增与代价反转检验
  pipeline.py             流水线编排与落盘
data/                     生成的样本与代价矩阵配置
outputs/                  base / determinism_check / rerun_append 三套产物
docs/USAGE.md             完整使用说明、错误码与方法细节
```

## 验收对应关系

- 总误判代价最小且独立核算一致：`outputs/base/cost_audit.json`、`thresholds.json`
- 脉石突增分流与代价反转阈值方向：`outputs/base/scenario_tests.json`
- 可复现性：`outputs/determinism_check/file_diff.json`（文本产物逐文件一致）
- 追加样本同口径比对：`outputs/rerun_append/baseline_comparison.json`
- 业务错误码：各输出目录 `error_codes.json`

详细说明见 `docs/USAGE.md`。
