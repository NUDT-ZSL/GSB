"""野外观测终端分层抽样重建内核（GSB / edge-recon）。

模块划分：
- generator : 固定种子确定性样本生成器（含内嵌真值）
- inputs    : 五类输入装载与校验（装载错误清单）
- normalize : 终端—层级—事件规范化视图与覆盖窗口序号标注
- reconstruct: 按采样率与覆盖窗口的样本量加权合成与置信区间
- linkstate : 链路采样切分、可观测状态与同时刻冲突
- gaps      : 中断缺口外推、采样率下限约束与补传能力判定
- tasks     : 观测任务保留/迁移/暂缓裁决与承载余量账目
- storage   : SQLite 增量账目、配置摘要与过期标记、诊断视图
- incremental: 链路恢复事件的作用域增量重算与全量比对
- verify    : 对内嵌真值的验收核对
- report    : CSV/JSON/Markdown 产物输出
- cli       : 命令行入口
"""

__version__ = "1.0.0"
