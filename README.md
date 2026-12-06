# 风机叶片多源证据贝叶斯诊断

本项目从内置生成的风机叶片巡检样本中显式学习图像纹理、振动频谱和运行工况
变量之间的依赖，学习带平滑的条件概率表，并用变量消元推断叶片损伤与异常振动
的后验概率及逐证据贡献。程序只依赖 Python 3 与 NumPy，不访问任何外部服务。

## 快速运行

```bash
python3 -m pip install -r requirements.txt
python3 main.py
python3 -m unittest discover -s tests -v
```

默认配置为 `config.json`，样本量为 4800，固定随机种子为 1048。输出写入
`outputs/run_<model_version>/`，`outputs/latest.json` 指向最近一轮。

## 核心流程

1. `wind_bn/generator.py` 按配置和固定种子生成图像、频谱、转速样本，并嵌入
   真实标签依赖结构。配置可将指定变量常数化、按数据划分注入缺失值，并在测试集
   注入“图像异常/频谱平稳”和“图像正常/频谱异常”两类证据冲突样本。
2. `wind_bn/discretization.py` 对连续特征拟合分位数分箱，计算每个变量分别与
   损伤、异常振动标签的互信息，并使用两者最大值执行阈值筛选。低于阈值的节点
   会从节点集合、邻接矩阵、父节点集合和后续 CPT 学习中完全移除，所有涉及它的
   领域声明都会记录为拒绝项及原因。
3. `wind_bn/structure.py` 接收领域声明，去重冗余边，用深度优先搜索检测有向环，
   输出完整环上节点序列，并按“优先删除冲突/冗余/低置信度边且尽量保护诊断目标”
   的规则断边。断边记录包含恢复边及替代断边建议。最终输出邻接矩阵、父节点集合
   和逐边追溯信息。
4. `wind_bn/learning.py` 在筛选后的离散训练集上计算最大似然条件概率，并应用
   可配置 Dirichlet/Laplace 平滑。父节点组合会完整枚举；零计数组合回退到平滑
   全局先验，稀疏组合使用同一平滑强度。每个节点均记录平滑前后最大概率差、
   被修正组合数、零计数/稀疏组合数和完整参数表。
5. `wind_bn/inference.py` 实现通用变量消元，对每个测试叶片联合推断
   `damage` 与 `abnormal_vibration`。对每个已观测证据逐项移除并重新推断，
   输出该证据的取值状态、后验变化量、方向、完整贡献排序和每个目标的前三项。
   同一目标的正、负方向贡献会生成抵消关系说明。
6. `wind_bn/evaluation.py` 在独立验证集上比较不同分箱数和平滑强度候选，输出
   两目标的布里尔分数、校准曲线各分档偏差及 ECE。逻辑回归基线使用相同训练/
   验证划分、训练集中位数填补和标准化。配置按 `Brier + 0.35 * ECE` 选择，
   不使用准确率单独选模，也不使用测试集调参。
7. `wind_bn/persistence.py` 持久化模型、CPT、分箱边界、图结构、评估指标、
   每个测试样本推断和诊断视图。每项推断均带 `model_version`；通过
   `blade_index.json` 可按叶片编号定位结果和参数版本。

## 回看与一致性校验

```bash
# 从磁盘加载模型和持久化证据，复算全部测试样本的后验与贡献
python3 main.py --verify-reload

# 按叶片编号查看上一轮结果
python3 main.py --show-blade BLD-0053

# 强制从磁盘模型重新推断该叶片
python3 main.py --show-blade BLD-0053 --reload-infer
```

`--verify-reload` 还会用配置快照重新生成样本并核对样本束指纹，验证固定种子
重跑一致。默认容差为 `1e-12`。

## 主要输出

| 文件 | 内容 |
| --- | --- |
| `variable_selection.json` | 互信息、分箱边界、保留/剔除清单及理由 |
| `structure.json` | 邻接矩阵、父节点集合、环序列、断边建议、边追溯 |
| `parameters.json` | 完整 CPT、逐节点收敛/平滑日志 |
| `model.json` | 可重新加载的完整模型参数 |
| `inference_results.json` | 每个测试叶片的后验、证据和贡献排序 |
| `diagnostics.json` | 按叶片逐条诊断视图、检修优先级队列、边界不确定性与补测建议 |
| `evaluation.json` | 候选配置、校准曲线、逻辑回归基线及选择结论 |
| `truth_crosscheck.json` | 真值结构、CPT 完整性和后验方向核对 |
| `verification.json` | 重载逐样本复算与固定种子再生成核对 |
| `blade_index.json` | 叶片编号到结果与参数版本的索引 |
| `data/*.csv` | 训练、验证、测试原始记录 |
| `data/test_evidence.json` | 测试叶片持久化的原始值和离散证据 |

## 注入参数

在 `config.json` 的 `data.perturbations` 中调整：

```json
{
  "missing_rate_by_split": {
    "train": 0.0,
    "validation": 0.04,
    "test": 0.04
  },
  "constant_features": {
    "ambient_temperature": 25.0
  },
  "conflict_test_samples": 8
}
```

- 提高 `missing_rate_by_split` 可注入缺失特征；推断时缺失值作为未观测证据，
  变量消元会自动边缘化该节点。
- `constant_features` 可将任意单变量常数化，互信息会变为零并在筛选阶段剔除。
- `conflict_test_samples` 在测试划分中注入方向相反的图像/频谱证据，用于检查
  后验抵消说明。

## 验收检查

- `truth_crosscheck.json` 必须为 `PASS`：学习边与生成器真值结构一致，CPT 每行
  归一化并按计数和平滑强度可复算，真实阳性样本的平均后验高于真实阴性样本。
- `verification.json` 必须为 `PASS`：重载模型后每个测试样本的后验和贡献与
  落盘结果在 `1e-12` 内一致，固定种子重新生成的样本束指纹一致。
- `evaluation.json` 同时给出 Brier、ECE、分档校准曲线、准确率和逻辑回归基线；
  配置选择依据为概率评分与校准误差，而不是单独最大化准确率。
