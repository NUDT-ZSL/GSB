"""假肢适配训练逐时刻推演系统（仅依赖 Python 标准库）。

模块划分：
- fp:        整数定点与 JSON/原子写盘工具
- config:    参数文件读取与合法性校验（关节层级无环、正整数定点、引用完整、优先级唯一）
- engine:    整数定点逐时刻仿真（疲劳/恢复、仲裁、保护、归因、账目）
- truth_ref: 独立参考真值实现（供生成器产出已知真值清单）
- generator:  固定整数种子的确定性样本生成器
- deps:      动作依赖闭包、局部重算与逐时刻/逐关节比对
- store:     记录文件、检查点、CSV 导出与续算
- cli:       命令行入口
"""

__version__ = "1.0.0"
RECORD_FORMAT = "prosthetic-train-record/v1"
CHECKPOINT_FORMAT = "prosthetic-train-checkpoint/v1"
TRUTH_FORMAT = "prosthetic-train-truth/v1"
