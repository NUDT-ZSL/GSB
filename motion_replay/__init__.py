"""动作捕捉轨迹到文本条件骨骼动画的离线可复现流水线。

模块对应关系：
- skeleton: 骨架拓扑、父子层级、欧拉 FK、关节几何角与活动度表
- motion_lib: 确定性跳跃阶段模板与语义映射（样本真值与生成先验共用）
- sample_gen: 固定种子样本生成器（阶段边界/遮挡/注入超限/注入滑步/噪声真值）
- markers: 标记点解析、规范化、缺口插值、遮挡与噪声清单
- textparse: 动作文本切分、阶段语义抽取、三链条件向量与对齐告警
- generator: 固定种子潜变量更新、旋转增量、层级 FK 解码
- constraints: 关节限位与足底接触核验、缺口/生成归因交叉
- deviation: 生成关键点对原始标记点的偏差统计、超阈区间与互斥归因
- snapshot: 参数快照、哈希守卫、按快照重跑逐字段核对
- database: SQLite 版本化追加与按记录号回读
- pipeline: 端到端编排与结果束
- cli: argparse 命令入口
"""

__version__ = "1.0.0"
SKELETON_VERSION = "gsb-humanoid-v1"
