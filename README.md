材料评估员要把旧楼拆解下来的构件按原建筑位置分档入库，入库前先让外包训练的分片模型对每个构件的实测记录做一次质量等级推断。重建工程队提供的不再是整批可一次读入的小台账，而是按分片存档的模型参数与优化器状态，以及由几个采集班组各自上报的构件记录，记录里有构件的实测序列、有效位置掩码、采信标记、重复上报与乱序到达。评估员现在拿到的是重组后分片模型的批量推断结果，它应当和整批一次推理逐构件对得上；实际比对时短记录和高填充比例构件偏差最大，个别构件被记到相邻楼层编号下，重复上报的构件被计入两次，评估员无法判断当天的构件能否按同等级入库。

运行条件：
运行环境为 Linux（WSL Ubuntu），Python 解释器可用，PyTorch 与 NumPy 已安装；输入为符合题面定义的本地构件评估台账、分片存档与推理配置，以及整批一次推理参考与逐步串行计权真值；不依赖网络、外部服务或 GPU。

业务要求：
1. 在构件台账规模为五百至八百条、单体量测序列长度自数十至数千个位置、有效位置比例覆盖偏低与偏高两档、进程数取 2 与 4、微批次与累积窗口上限各取配置中声明的两档条件下，每个构件唯一标识在推断结果中恰好出现一次，重复计入与漏计构件数为零，构件均按其原建筑位置归属，错归条数为零，重复与漏计清单能定位到构件标识与原建筑位置。
2. 在同一前台账与同一构件到达次序下，进程数取 2 与 4、微批次与累积窗口取各档的组合中，逐构件有效位置计权统计相对逐步串行整批参考的偏差不超过 1e-5，该界限在有效位置比例偏低与偏高两档下均须成立，且不得靠剔除短记录或高填充构件达成；允许少量构件等级与参考不同以换取计权口径稳定，但等级一致率不得低于第 4 条界限。
3. 分片存档重组后的参数与优化器状态逐指标对照中，重组视图与整批一次推理所用整块参数视图的逐张量最大差异不超过 1e-6，且该差异在分片存档切分份数与每份张量边界变化时仍成立；允许以重组耗时增加换取差异收敛，但第 5 条的墙钟上限不得突破。
4. 在上限填充档位中填充位置占批次总位置数超过六成、且重复上报与乱序到达交错出现的条件下，第 1 条至第 3 条的界限仍须成立，逐构件等级与整批参考一致率不低于 99.5%；该档位下计权偏差与重组差异界限不得相较第 2、3 条放宽。
5. 允许以增大微批次或减少进程数换取更低单位构件开销，但在五百至八百条构件的整批批量推断上墙钟耗时不超过 150 s，且全部进程峰值常驻内存合计不超过 640 MiB；若以牺牲耗时换取内存下降，耗时仍须在 150 s 以内，资源达标不得以突破第 2 至第 4 条的计权偏差、重组差异与等级一致率界限换取。
6. 当分片存档中某份参数块缺失或同一分片标识出现两次时，重组后的批量推断须给出明确的不可采信结论并指明涉及的构件批次范围，不得输出会引发归错位置或重复计入的结果；其余无涉及分片的构件批次仍须按第 1、2 条界限完成推断，且可采信总体范围的构件数与台账总量对得上。
7. 全部测点无效、单点有效、构件数不足以填满一个微批次以及全部构件序列等长这几类边界构件批次，在批量推断中仍须给出明确的采信结论，不抛未处理异常、不产生 NaN，短记录高峰批次不得被整体丢弃；输出中能识别该批是否处于边界配置。
8. 逐构件有效位置计权贡献汇总须按原建筑位置汇总给出可入库构件数、需人工复核构件数与拒收构件数三类采信裁定，使评估员据此划定当日入库范围；该汇总在重复上报与乱序到达交错出现时仍与第 1、2 条的归属和计权结果一致，三类裁定数之和等于台账中的唯一构件数。

验收：
多档进程与微批次配置下逐构件归属恰好一次、计权偏差与重组差异各自达标，高填充重复乱序档位等级一致率不低于99.5%，墙钟与峰值内存共同合规且三类采信裁定与唯一构件数相符。

## 实现与运行

本仓库提供 `component_quality` Python 包。台账中的 `component_id` 与
`position` 是唯一归属来源；采集记录只提供实测序列、掩码、采信标记与到达
序号。重复上报按采信状态、有效点数、到达序号和内容摘要确定唯一记录，乱序
到达不会改变结果。所有计权只使用有效且有限的测点，因此短记录、高填充记录、
整段无效记录和单点有效记录都保留在输出中。

```bash
# 生成四类可复现样本（低有效比例、高有效比例、高填充重复乱序、边界）
python3 -m component_quality generate --out artifacts/demo

# 对单个台账执行分片批量推断
python3 -m component_quality infer \
  --ledger artifacts/demo/low_validity/ledger.jsonl \
  --records artifacts/demo/low_validity/records.jsonl \
  --archive artifacts/demo/low_validity/archive \
  --config artifacts/demo/low_validity/config.json \
  --processes 4 --micro-batch 32 --accum-window 2048 \
  --backend process --out artifacts/demo/candidate.json

# 整批串行参考、逐构件审计与分片参数对照
python3 -m component_quality reference \
  --ledger artifacts/demo/low_validity/ledger.jsonl \
  --records artifacts/demo/low_validity/records.jsonl \
  --checkpoint artifacts/demo/low_validity/monolithic.pt \
  --out artifacts/demo/reference.json
python3 -m component_quality compare \
  --candidate artifacts/demo/candidate.json \
  --reference artifacts/demo/reference.json \
  --out artifacts/demo/audit.json
python3 -m component_quality verify-archive \
  --archive artifacts/demo/low_validity/archive \
  --checkpoint artifacts/demo/low_validity/monolithic.pt \
  --out artifacts/demo/archive_verify.json

# 全矩阵验收：3 个常规场景 × 2×2×2 配置、边界、分片变体、故障注入
bash scripts/run_acceptance.sh
```

完整输入/输出协议见 `docs/protocol.md`。`artifacts/result.json` 保存验收结论
与逐配置指标，`artifacts/trace.jsonl` 保存每次运行的墙钟、聚合峰值内存、
计权偏差、等级一致率与三类采信裁定。验收输出中的
`accepted`/`manual_review`/`rejected` 分别对应可入库、需人工复核与拒收。

核心不变量在每次推断后强制检查：输出组件数等于台账唯一组件数，重复输出与
漏计均为零，归属错误为零，`trusted + untrusted` 等于台账总量，三类裁定之和
等于唯一组件数，且可信构件的所有计权指标均为有限值。
