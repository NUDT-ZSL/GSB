"""文化遗产多任务指令微调：梯度冲突检测与动态任务重加权。

包内模块：

* :mod:`sft_conflict.errors`       业务错误码与显式异常
* :mod:`sft_conflict.schemas`      样本结构、校验与分层任务清单
* :mod:`sft_conflict.tokenizer`    确定性字符/词级分词器
* :mod:`sft_conflict.model`        参数量受控的小型基座模型
* :mod:`sft_conflict.synthdata`    固定种子的合成样本生成
* :mod:`sft_conflict.conflict`     梯度余弦/投影冲突量化
* :mod:`sft_conflict.sampler`      动态任务采样权重与课程暂存
* :mod:`sft_conflict.trainer`      监督微调训练循环与验证
* :mod:`sft_conflict.manifest`     可复现运行清单
* :mod:`sft_conflict.recompute`    由清单独立复算冲突与权重
* :mod:`sft_conflict.report`       诊断报告
* :mod:`sft_conflict.cli`          命令行入口
"""

__version__ = "1.0.0"
