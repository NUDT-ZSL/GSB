# 晶圆检测评分算子：带广播复合激活的离线复算与梯度核对

仅依赖 NumPy，使用固定种子在本地合成候选特征与参数，无需外部数据集或服务。

## 复合激活链路

对每个特征输入（输入数可变，参数在输入间共享）：

1. 逐元素线性缩放：`u = x * scale + bias`
2. 沿尾维归一化：`n = (u - mean(u)) / sqrt(var(u) + eps)`
3. 软阈值：`t = sign(n) * max(|n| - thr, 0)`
4. 平滑激活 softplus：`s = logaddexp(0, t)`

多个输入取算术平均得到候选得分；标量损失取 `score.sum()`，因此解析反向
的上游梯度全为 1。

## 目录结构

- `errors.py`：区分化业务异常码（`E_BROADCAST` / `E_PARAM_OVERFLOW` /
  `E_NO_INPUT` / `E_NEG_STRIDE`）与结构化错误。
- `broadcast.py`：右对齐逐维广播判定、手写步幅视图（与 `np.broadcast_to`
  对照）、复用计数、归约回填与访存统计。
- `activation.py`：复合激活前向与解析反向（含 LayerNorm 反向闭式推导）。
- `contrib.py`：被广播参数维度的逐下标贡献分解与输出位置范围。
- `numeric_ref.py`：独立标量前向 + 逐元素中心差分，不导入 `activation`。
- `generate.py` / `loader.py`：固定种子描述生成与张量物化（含异常注入）。
- `runner.py`：逐样本管线、错误跳过、双跑逐字段一致性。
- `main.py`：命令行入口，落盘 `reports/pipeline.json`。

## 运行

```bash
pip install -r requirements.txt
python -m wafer_broadcast.main
python -m unittest tests.test_pipeline -v
```

## 业务要求对照

1. 逐维兼容判定与错误清单：`broadcast.build_plan`（不抛中断，含张量名、
   维度下标、两输入尺寸）。
2. 可变输入复合激活与逐元素得分、参数复用计数：`activation.forward`、
   `BroadcastEntry.reuse_per_element`。
3. 三类输入梯度与广播归约回填：`activation.backward` +
   `broadcast.reduce_to_original`，长度 1 可扩展轴显式 `sum` 压缩。
4. 被广播维度贡献分解：`contrib.decompose`，区分前导缺失维与长度 1 轴。
5. 独立数值微分与降序差异清单（标注 `broadcast_reduction` /
   `activation_derivative`）：`numeric_ref`。
6. 不兼容注入输出 `E_BROADCAST` 定位报告并跳过，其余样本不受影响：
   `runner.run_pipeline`。
7. 双跑逐字段一致 + 含逐维步长、复用计数、归约元素总数的访存统计：
   `runner.rerun_consistency` 与 `broadcast.memory_stats`。
8. 参数维过长 / 零输入 / 负步长分别命中 `E_PARAM_OVERFLOW` /
   `E_NO_INPUT` / `E_NEG_STRIDE` 并中止该样本。

## 合成样本

| 样本 | 形状要点 | 注入 | 预期 |
| --- | --- | --- | --- |
| S1 | 特征 (3,2,4,5)，scale (4,5)，bias (2,1,5) | 无 | 正常，前导维广播 |
| S2 | scale (1,3,4)，bias (1,1,1,4) | 无 | 正常，可扩展轴 |
| S3 | scale (3,5) 与第 2 维 4 冲突 | mismatch | E_BROADCAST |
| S4 | bias 尾维 7 > 5 | overflow | E_PARAM_OVERFLOW |
| S5 | 0 个特征输入 | no_input | E_NO_INPUT |
| S6 | scale 末维翻转负步长 | neg_stride | E_NEG_STRIDE |
