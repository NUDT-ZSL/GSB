# 舞蹈动作-节拍本地对齐内核

仅依赖 NumPy 的本地离线工具：输入固定种子生成的骨骼关键帧时间线与带强度
节拍点表，自动求解每个动作片段的时移与时间缩放比例，输出对齐时间线、
逐片段参数、误差与梯度收敛记录，并标出超出编舞容差的片段。

## 运行环境

- Python 3.10+（开发机为 3.14，NumPy 2.x）
- 安装依赖：`python3 -m pip install -r requirements.txt`
- 全程无网络调用，样本生成、梯度求解与报告输出均在本机完成。

## 一键运行

```bash
python3 run_alignment.py --check-resume
```

常用参数：

```bash
python3 run_alignment.py \
  --seed 20261204 \
  --max-iter 6000 \
  --lr-shift 1.0 --lr-scale 0.04 \
  --output artifacts/alignment_report.json \
  --sample-output artifacts/sample.json \
  --curve-output artifacts/convergence_curve.json

# 从已保存报告读取配置与最终参数续跑
python3 run_alignment.py --resume
```

## 模块结构

- `beat_align/config.py`：全部对齐配置与容差声明（含片段权重归一方式）。
- `beat_align/sample.py`：固定种子样本生成器，输出节拍 `(时间, 强度)`、
  关键帧 `(片段, 帧序, 关节, 坐标)` 与埋入/校正两套真值。
- `beat_align/autodiff.py`：计算图节点与反向拓扑序伴随传播，含最近节拍
  选择的次梯度规则（等距取最小索引，选择器局部敏感度取 0）。
- `beat_align/objective.py`：强度加权最近节拍可微目标，支持
  `sum / per_keyframe / segment_equal` 三种片段权重归一。
- `beat_align/gradcheck.py`：独立一维中心差分梯度核对，超阈输出
  `E_GRAD` 与参数路径。
- `beat_align/initialization.py`：逐片段排序强拍最小二乘稳健粗对齐。
- `beat_align/optimizer.py`：居中参数空间投影梯度下降，缩放越界投影回退。
- `beat_align/report.py`：对齐时间线、踩点偏差分布、容差与真值核对。
- `beat_align/persistence.py`：JSON 持久化、续跑与一致性比较。

## 参数模型

埋入（表演）真值与求解（校正）参数互为逆仿射：

```text
t_observed = embedded_shift + embedded_scale * t_ideal
t_aligned  = shift + scale * t_observed
当 t_aligned = t_ideal 时：
    scale = 1 / embedded_scale
    shift = -embedded_shift / embedded_scale
```

优化器内部在居中坐标 `t = d + c*(t_obs - mean(t_obs))` 上更新以降低
Hessian 条件数，报告仍输出标准形式 `shift/scale`，两者严格等价。

## 输出文件

- `artifacts/sample.json`：片段清单、节拍、关键帧、帧时间线与真值。
- `artifacts/alignment_report.json`：配置、计算图、梯度核对、逐轮摘要、
  最终参数、真值核对、容差质量报告与对齐时间线。
- `artifacts/convergence_curve.json`：可直接绘制的完整收敛曲线。
- `artifacts/resume_consistency.json`：续跑与一次性运行一致性结论。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

覆盖确定性逐元素一致、中心差分梯度核对、`E_GRAD` 路径、真值收敛、
缩放投影、超差片段标记、JSON 持久化与分段续跑一致性。
