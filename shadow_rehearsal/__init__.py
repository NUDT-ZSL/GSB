"""皮影剧团数字彩排复核程序。

模块划分：
- sample_gen   固定种子确定性样本生成
- schema       样本装载与 E_SCHEMA 校验
- posture      关节角度钳制与骨骼链正向运动学
- projection   灯幕正交投影、栅格化与连通性诊断
- reputation   观众圈层声誉传播
- negotiation  声誉/信任到交涉档位的映射
- incremental  指令修改后的依赖闭包增量重推与全量核对
- diagnose     诊断视图（PNG + Markdown 报告）
- cli          命令行入口
"""

__version__ = "1.0.0"

BUSINESS_CODE_OK = "OK"
BUSINESS_CODE_SCHEMA = "E_SCHEMA"

DEFAULT_SEED = 20261206
