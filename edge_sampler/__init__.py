"""edge_sampler — 野外边缘观测网络自适应采样裁决与守恒核对内核。

仅使用 Python 标准库。模块划分：
- generator   固定种子边缘事件流 / 站点登记表 / 真值清单构造器
- registry    站点登记表读取与 E_SITE 冲突校验
- layering    基线/窗口速率、突变幅度、错误密度、零样本分层依据
- allocation  依据分层依据与站点预算分配整数采样率（E_BUDGET）
- hierarchy   链路层级依赖、上下游冲突仲裁（E_ARB）
- sampling    按最终采样率执行确定性等距抽样
- reconcile   折算总量与原始到达计数守恒比对
- diagnose    触发事件回查与调整建议（E_DIAG）
- snapshots   递增版本快照、版本比对与 E_VER
- acceptance  以构造器内嵌真值为准的验收核对
- pipeline    端到端编排
"""

__version__ = "1.0.0"
