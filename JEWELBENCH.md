# 珠宝微距平场 / Alpha / 合成处理台（jewelbench）

纯 NumPy 实现，本机固定种子生成样本与全套真值，不依赖网络或外部素材。
适用于 WSL Ubuntu，Python 3.10+（开发环境为 Python 3.14 + NumPy 2.x）。

## 运行

```bash
python3 -m jewelbench run --out artifacts/run     # 完整流水线并落盘 npy/JSON
python3 -m jewelbench replay                      # 仅校验固定种子重放逐字节一致
python3 -m jewelbench verify                      # 运行并打印验收结论
python3 -m unittest tests.test_pipeline -v        # 16 项单元/端到端测试
```

## 业务要求与模块对应

1. 平场校正：`flatfield.py`
   - `morphology.gray_closing` 大尺度圆盘闭运算提取低频照明背景；
   - 低阶径向多项式（约束 v(0)=1）拟合偏心暗角，网格搜索估计暗角中心；
   - 增益峰值硬上限 = 真值峰值 × 1.2（`Config.gain_peak_margin`），超出即截断并计数；
   - 输出逐焦面校正图、增益场、系数、中心、平场前后照明不均匀度。
2. 掩码分割：`masks.py`
   - 保护掩码 = 镶口金属环 + 向宝石内缩 `transition_band` 的过渡带；
   - 输出两套掩码、边界坐标、包围盒、面积、交叠像素数与位置。
3. 覆盖率与 alpha：`alpha.py`
   - 由边界梯度 + 曲率（拉普拉斯代理）估计次像素覆盖率；
   - `morphology.edt` / `distance_to_foreground` 计算内外距离，核心 alpha=1、
     边界取覆盖率、外部笔刷羽化环按 (1-d/R) 单调衰减，alpha 始终落在 [0,1]。
4. 合成：`composite.py`
   - 固定次序：平场背景 → 重绘层 → alpha 混合；
   - 保护区内任何非零 alpha 清零并登记到越界清单；
   - 另产出含渗色/违序覆盖的对照合成图与违序像素记录。
5. 接缝分析：`seam.py`
   - 逐段计算两侧亮度均值差（亮度跨度）与环形色相偏差；
   - 超阈值段进入超限清单，逐像素归因为覆盖率偏差 / 合成次序错误 / 平场残差。
6. 局部重算：`pipeline.py`
   - `mark_mask_changed(focus_range=...)` / `mark_gain_changed(focus_range=...)`
     只把受影响焦面与像素邻域标脏，其余焦面沿用缓存；
   - `verify_incremental()` 与全量重算逐像素比对，输出首个差异坐标与逐焦面结论。
7. 固定种子生成器：`generator.py`
   - 多焦面整数像素序列、暗角增益场真值、几何/切面标注、两套掩码、
     接缝覆盖率真值、注入的保护区渗色与违序样本；
   - 随机数全部来自 `np.random.default_rng(seed)`，`replay_consistency` 校验逐字节一致。
8. 逐像素诊断：`diagnostics.py`
   - 包围盒范围内的 alpha、覆盖率估计、接缝亮度跨度、色相偏差与归因标签；
   - `segment_summary` 按接缝段汇总主导问题来源。

## 主要输出（artifacts/run）

- `flatfield_focus{k}.npy`、`gain_field_focus{k}.npy`：逐焦面平场图与增益场；
- `alpha_focus{k}.npy`、`coverage_focus{k}.npy`：生效 alpha（保护区已清零）与覆盖率；
- `composite.npy`、`misordered_composite.npy`：正确次序合成与违序对照；
- `gain_truth.npy`、`seam_coverage_truth.npy`：随样本给出的真值；
- `diag_*_bbox.npy`：包围盒内逐像素诊断数组；
- `summary.json`：掩码统计、平场参数与不均匀度、越界/违序/超限清单、
  局部重算说明、重放一致性与全部验收结论。

## 验收口径

`acceptance.py` 以真值核对：平场照明不均匀度逐焦面下降、增益峰值不越上限、
保护掩码完整覆盖镶口、保护区 alpha 恒为 0、alpha 落在 [0,1]、
交叠像素全部清零并登记、注入缺陷归因到合成次序，以及局部重算与全量逐像素一致。
