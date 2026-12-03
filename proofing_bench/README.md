# 醒发判级工作台（proofing-bench）

在本机反复运行的多视图判级工作台：把醒发箱内逐分钟采集的**可见光纹理视图**与
**同位置红外测温视图**汇成成对样本，输出每批次的醒发阶段、表面状态、融合权重、
多视图一致性得分，并把两路视图贡献撕裂的批次列入人工复核清单。

全部样本由仓库内固定种子生成器产出，不依赖真实影像或外部数据集；运行期仅依赖
NumPy，所有随机过程与文件输出均逐字节可复现。

## 环境准备

```bash
python3 -m virtualenv .venv
.venv/bin/python -m pip install -r requirements.txt
# 开发与测试额外安装
.venv/bin/python -m pip install -r requirements-dev.txt
```

## 运行

```bash
# 端到端演示，自动执行三项验收并打印结论
PYTHONPATH=. .venv/bin/python run_demo.py --out-dir artifacts/run

# 命令行入口（生成数据集、判级、落盘报告）
PYTHONPATH=. .venv/bin/python -m proofing_bench.cli --out-dir artifacts/run

# 测试
.venv/bin/python -m pytest tests/
```

## 输出产物

运行后在输出目录生成：

- `dataset/*.npk` 与 `dataset/*.json`：确定性成对视图数据包与内嵌真值元数据；
- `dataset/manifest.json`：全部批次的清单与已知阶段、表面状态、真实可靠度；
- `artifacts/fusion.npk`：统一表示、阶段模板、模板距离、离群度与一致性中间量；
- `artifacts/report.json`：逐批次判级、证据、权重台账、复核清单与独立参考比对；
- `summary.json`：批次数、分歧批次与参考判定摘要。

`.npk` 是本项目自定义的确定性数组容器（底层为 npy 编码，不含 ZIP 时间戳），
因此同一 seed 与参数下重复运行产出的文件逐字节一致。

## 模块与业务要求对应

| 业务要求 | 实现位置 | 说明 |
| --- | --- | --- |
| 1. LBP 直方图 + GLCM 对比度/相关性，缺失标记不补零 | `proofing_bench/texture_features.py` | riu2 LBP（10 桶）、水平/垂直 GLCM；缺损返回 `channel_missing=True` |
| 2. 温度分位/均值/升温斜率 + 时间戳对齐 | `proofing_bench/thermal_features.py` | 整段/首段/末段统计与最小二乘斜率；错位超容差标记不可对齐 |
| 3. 双路可靠度、归一化权重、加权拼接 | `proofing_bench/fusion.py` | 纹理质量熵与热梯度估计可靠度；块紧致度权重 + 批次可靠度权重，台账留痕 |
| 4. 固定种子采样扰动、聚类、一致性得分与分歧标记 | `proofing_bench/clustering.py` | 视图级采样（纯纹理/纯温度/侧重）+ 掩码 k-means++ + 匈牙利标签对齐 |
| 5. 阶段模板距离、密度离群度、判级与三部分证据 | `proofing_bench/grading.py` | 最近阶段模板判级，输出置信度与模板距离/离群度/一致性证据 |
| 6. 分歧归因、复核清单（按一致性升序） | `proofing_bench/attribution.py` | 比较两路独立阶段判断与融合结论的偏离，定位矛盾视图 |
| 7. 固定种子成对视图生成器，逐字节一致 | `proofing_bench/generator.py`、`io_utils.py` | 内嵌阶段、表面状态与真实可靠度 |
| 8. 独立参考模块重算与比对 | `proofing_bench/reference.py` | 独立实现的模板距离、k-means++、视图采样与一致性，输出偏差分布 |

## 关键设计

- **两级融合权重**：先由无监督块紧致度（最近邻距离倒数）确定纹理/温度块权重，
  抑制维度更多的纹理块在欧氏距离中的平方累积优势；再叠加批次级可靠度权重。
  两层权重都写入融合台账。
- **视图采样一致性**：每轮在固定种子下做视图级 dropout / 侧重采样后重新聚类。
  正常批次两路结论一致或仅相邻阶段分歧；矛盾批次在纯纹理视角判为早期、
  纯温度视角判为过度醒发，跨阶段翻转达到阈值才标记为分歧。
- **矛盾归因**：温度先升而纹理未起时，温度视图主导了“过度醒发”的融合结论
  （自身阶段偏差小），纹理的早期判断被压制（偏差大），因此归因指向温度通道。
- **独立参考**：参考模块不复用主流程的聚类/距离函数，以独立代码重算，并通过
  匈牙利算法与主流程对齐簇标签；距离偏差控制在 1e-8 容差内。
