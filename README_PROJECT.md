# 晶圆缺陷空间模式划分（GMM）项目

仅依赖 NumPy 的端到端项目：固定种子生成晶圆显微缺陷样本，构建空间强度特征，
用高斯混合模型（GMM）划分缺陷空间分布模式，并通过独立参考计算器与隐藏模式
标签核对，最终写出可重新读取、可复算的批次档案。

## 目录结构

```
config/default_config.json   全部生成/拟合/归因参数（配置声明，禁止硬编码）
wafer_gmm/
  config.py                  配置加载与校验
  rng.py                     分层确定性随机数（FNV-1a 派生种子）
  generator.py               固定种子晶圆样本生成器（含每缺陷隐藏模式标签）
  features.py                扇区×环带密度 + 缺陷类型计数比，含取值依据
  scaling.py                 标准化与零方差/常数列稳定处理
  gmm.py                     主 GMM：多起点、对数空间 EM、协方差正则、BIC/AIC
  reference.py               独立参考 GMM（显式循环重写）+ 逐片复核 + 合成晶圆
  attribution.py             归属判决、过渡判据、异常识别、工序归因
  archive.py                 批次档案写出/重读/复算校验（npz 全精度 + json）
  pipeline.py                端到端编排与隐藏标签核对
run_pipeline.py              运行入口：生成→划分→写档案
reload_archive.py            重读档案并复算归属判决与异常标记
tests/test_pipeline.py       13 项单元/集成测试
```

## 运行方式

```bash
pip install -r requirements.txt
python3 run_pipeline.py                 # 全流程，写档案与汇总报告
python3 reload_archive.py               # 重读档案并复算核对
python3 -m unittest discover -s tests   # 运行测试
```

## 关键设计说明

- **确定性**：主种子经 FNV-1a 按“用途/晶圆/成分”分层派生独立随机流，重复执行
  逐条复现缺陷坐标、类型、工序与隐藏标签。
- **空间特征**：维度 = 扇区数×环带数 + 缺陷类型数，随配置变化；每个扇区-环带
  单元的计数、面积、密度与类型计数比均写入 `feature_basis` 供复核。
- **标准化**：常数列（含全零列）以配置的稳定替代尺度处理，保证结果恒为有限值；
  均值/尺度/常数列掩码随档案保存，可从样本完整重算。
- **GMM**：k-means++ 多起点初始化、log-sum-exp 的 EM、协方差加对角正则保证正定；
  在配置的成分数候选区间内按 BIC（同时输出 AIC）择优，成分按均值字典序规范排序。
- **过渡判据**：绝对后验差距阈值 OR 批次内相对低分位阈值，二者满足其一即标记，
  并记录触发依据与后验差距。强可分数据下后验天然偏硬，故同时给出与隐藏过渡标签
  的查准/查全报告（`transition_detection`）。
- **异常与工序归因**：异常 = 归属小权重成分的晶圆 + 过渡晶圆；按工序汇总成分
  分布与异常集中度，区分单工序集中（占比≥阈值）与多工序混合。
- **独立参考**：`reference.py` 不导入主拟合函数，以逐样本显式循环独立实现 EM、
  信息准则与选 K；逐成分、逐片复核参数与后验，报告首个不一致的晶圆与维度，并对
  人工构造的单一模式晶圆与决策边界过渡晶圆做后验复核。
- **档案**：数值数组以 float64 写入 `.npz`（全精度），结构化清单写入 `.json`；
  重读后用保存的标准化与 GMM 参数复算，验证归属判决与异常标记完全一致。

## 验收对照

运行 `run_pipeline.py` 后，`artifacts/pipeline_report.json` 与
`artifacts/batch_archive/` 中包含：

- 隐藏标签一致率 `hidden_label_agreement.agreement_rate`；
- 独立参考选 K 是否一致、逐片参数/后验复核 `reference_cross_check.consistent`；
- 人工单一/过渡晶圆复核 `synthetic_check`；
- 异常工序归因清单 `process_summary.attribution_suggestions`；
- 档案重读复算结果 `reload_report`（标准化、归属、异常标记三项全部匹配）。
