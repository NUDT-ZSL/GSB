"""连锁门店会话兴趣推荐求解器（离线、固定种子、可复算）。

模块组成：
- config:   样本配置与求解参数
- codes:    业务诊断码与进程退出码
- models:   领域数据结构
- generator: 固定种子合成样本生成器
- loader:   货架识别记录 / 陈列位规则 / 事件流装载与校验
- interests: 停留归一加权、商品/主题兴趣、主导主题转移序列
- recall:   相邻事件图像余弦召回、多主题合并
- constraints: 陈列位几何规则约束重排与贪心位分配
- evidence:  序列兴趣特征贡献分解
- storage:  SQLite 持久化与快照版本事务
- pipeline: 端到端编排
- cli:      本机命令行入口
"""

__version__ = "1.0.0"

SCHEMA_VERSION = 1
