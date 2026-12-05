"""海洋观测网络夜间训练协调系统（确定性本地仿真）。

模块划分对应业务阶段：
    scenario     固定种子确定性上报事件生成与规范化序列化
    estimation   逐站点预计完成时刻 / 预算占用 / 在线窗口可行性
    scheduler    预算约束下的参与集合与上报窗口编排
    aggregation  NumPy 加权聚合内核（含零权重空聚合标记）
    adjudication 迟到 / 缺失更新的容错裁决与归因
    ledger       逐轮预算账目、参与账目与对账守恒
    persistence  SQLite 轮次快照与中断续算
    verification 独立加权聚合核算与浮标级纳入比例统计
    pipeline     端到端逐轮编排
    acceptance   验收场景自检（构造迟到/缺失样本、续算一致性等）
"""

__version__ = "1.0.0"
