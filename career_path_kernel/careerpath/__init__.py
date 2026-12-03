"""careerpath —— 离线职业转型学习路径内核。

模块划分：
- errors:    业务错误码与整数退出码
- config:    可配置参数（最小支持数、阈值、权重、破环策略等）
- model:     样本文件解析与引用完整性校验
- database:  sqlite3 本地库与版本快照整体替换
- graph:     依赖图、环路检测、确定性破环与拓扑工具
- demand:    NumPy 职位-技能需求矩阵、归一化与低支持降权
- gaps:      缺口识别与严重度分项
- history:   历史匹配案例证据采纳
- confidence: 置信度因子与人工复核标记
- planner:   带前置约束的路径生成与阻塞缺口报告
- versiondiff: 快照整体替换后的版本对比与边变化归因
- engine:    门面 Kernel / AnalysisResult
- render:    研究员可读的文本渲染
- cli:       命令行与交互式演示入口
"""

__version__ = "1.0.0"
