# 土壤剖面聚类的嵌套验证项目（soil-nested-cv）

把“换特征子集、换簇数、直接看内部分数”的做法，替换为一次带外层留出的
嵌套验证流程：外层按采样点留出，内层只在训练折上重做标准化与特征选择并
选优，最后由未参与任何选择的外层样本裁决组合；同时保留直接全量选优作为
对照，量化其选择偏差。

## 1. 环境准备

- Linux / WSL Ubuntu，Python 3.11+（开发环境为 Python 3.14）。
- 依赖仅 NumPy 与 scikit-learn：

```bash
python3 -m pip install -r requirements.txt
# 或安装为本地包（提供 soil-ncv 命令）
python3 -m pip install -e .
```

## 2. 目录结构

```text
soil-nested-cv/
├── configs/
│   ├── default.json        # 标准单位刻度配置
│   └── permille.json       # 千分比刻度配置（同一逻辑内容）
├── scripts/
│   ├── verify_reference.py # 验收：独立参考实现核对外层成绩与泄漏
│   └── sanity_groups.py    # 辅助：与已知分组的 ARI（不参与选择）
├── src/soil_ncv/
│   ├── generator.py        # 确定性土壤采样生成器（双刻度序列化）
│   ├── loader.py           # 双刻度归一到同一内部模型 + 采样点聚合
│   ├── splits.py           # 种子驱动的外层/内层折与划分指纹
│   ├── transform.py        # 折内标准化 + 无监督方差特征选择
│   ├── scoring.py          # KMeans、轮廓系数与退化惩罚规则
│   ├── nested.py           # 嵌套验证主流程与泄漏审计
│   ├── direct.py           # 直接全量选优
│   ├── adjudicate.py       # 均值/离散度裁决与人工复核规则
│   ├── bias.py             # 选择偏差方向与幅度
│   ├── reference.py        # 独立参考实现（验收用）
│   ├── reports.py          # JSON / CSV / Markdown 确定性输出
│   ├── pipeline.py         # 端到端编排
│   └── cli.py              # 命令行入口
└── tests/                  # 16 个单元/集成测试
```

## 3. 运行方式

```bash
# 默认配置（无需安装，脚本自动设置 PYTHONPATH）
./run.sh

# 指定配置
./run.sh configs/permille.json

# 等价的模块调用
PYTHONPATH=src python3 -m soil_ncv.cli \
  --config configs/default.json --project-dir .
```

## 4. 生成器与内部模型

- 输入固定整数种子、采样点数、分组数与层位数；所有随机量来自种子派生的
  独立 `numpy.random.Genernerator` 流，重复执行逐字节一致。
- 每个采样点带生成时已知的 `latent_group`，产出层位描述（深度+层位名）、
  砂粒、黏粒、有机质、pH、含水率，含点级与层位两级噪声和系统性层位偏移。
- 所有随机量来自种子派生的独立 `numpy.random.Generator` 流。
- 标准刻度：`*_pct`（%）、`organic_matter_gkg`（g/kg）、`ph`；
  千分比刻度：`*_permille`（×10）、`organic_matter_mgkg`（×1000）、pH 不变。
- `loader.py` 把两种刻度归一为统一内部单位，并按层位均值聚合为采样点级
  特征矩阵；两刻度装载后的成绩最大差异仅为浮点误差（约 1e-16）。

## 5. 嵌套流程与防泄漏约束

1. 外层折由种子与折数决定的采样点置换生成，报告记录每个采样点的留出折
   与训练折，以及每折训练/测试索引集合的 SHA-256 指纹。
2. 内层折只在外层训练点上构造；对每个（特征子集，簇数）组合、每个内层
   训练折，**重新**拟合 `StandardScaler` 与方差特征选择器，再在内层验证
   折计算轮廓系数；绝不复用上层标准化参数或特征排序。
3. 内层选优结束后，所有组合才在完全未参与内层选择的外层留出折上评分；
   `leakage_audit` 逐个事件断言留出点不出现在任何内层训练/验证索引中。

## 6. 退化惩罚规则（`penalty_score = -1.0`）

| 原因 | 触发条件 |
| --- | --- |
| `k_too_large_train` | 簇数大于训练样本数，无法拟合 |
| `k_too_large` | 簇数大于验证折有效样本数 |
| `empty_cluster` | 验证折上至少一个簇没有样本 |
| `singleton_cluster` | 验证折上出现单样本簇（轮廓系数无定义） |
| `all_one_cluster` | 验证折全部落入同一簇 |

被惩罚组合保留在全部成绩表中并标注原因，不会被静默丢弃。

## 7. 裁决、复核与偏差

- 排名按外层均值降序、外层标准差升序，并以特征数/簇数做确定性兜底。
- 出现以下任一情况标记人工复核而非强行取优：外层标准差超过
  `dispersion_threshold`；均值与最优之差在 `tie_tolerance` 内（并列）；
  某组合所有外层折均被惩罚。
- 直接全量选优在全量样本上一次性标准化、选择并按样本内轮廓系数取优。
  其分数与嵌套外层分不可直接比较：前者用被选择过程优化过的同样本
  in-sample 指标，后者是未参与选择样本的留出均值；两者之差度量的是
  样本内乐观偏差（选择偏差）的方向与幅度。

## 8. 输出文件（位于配置的 `output_dir`）

- `results.json`：完整结果，含逐点折归属、内层选优记录、外层成绩表、
  泄漏审计、直接选优、最终裁决与偏差对比。
- `outer_scores.csv`：每组合各外层折成绩、惩罚、原因、划分指纹、均值与
  标准差；同一外层折所有组合共享同一指纹。
- `inner_selection.csv`：内层逐折成绩、所选特征、标准化参数与指纹。
- `ranking.csv`：逐组合排名。
- `report.md`：中文可读报告。
- `soil_records_*.json`：当次确定性生成的原始采样记录。

## 9. 验收与复现

```bash
# 单元与集成测试（含独立参考实现一致性、泄漏审计、逐字节复现）
PYTHONPATH=src python3 -m unittest discover -s tests

# 独立参考实现核对
PYTHONPATH=src python3 scripts/verify_reference.py --config configs/default.json

# 已知分组一致性辅助检查（ARI 不参与模型选择）
PYTHONPATH=src python3 scripts/sanity_groups.py --config configs/default.json
```

所有输出使用固定键序、固定小数位与 `\n` 换行，不含时间戳；同一配置重复
运行产生逐字节一致的结果文件。
