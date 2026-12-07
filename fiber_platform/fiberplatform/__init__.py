"""纤维复合材料检索平台 - 本机离线组件包。

模块划分：
- taxonomy:         纤维层级标签树、同义词表、牌号家族目录与文本抽取归一
- sample_generator: 固定种子样本生成器（材料 / 查询意图 / 构造相似度向量 / 历史）
- scoring:          加权统计距离相似度 + 牌号家族平滑先验 -> 材料初检分
- selection:        输入校验、UCB + 层级覆盖缺口加权的批次探索选择
- attribution:      连续未覆盖层级归因（分数门槛 / 预算耗尽）
- storage:          SQLite 账目、层级曝光集合、版本化覆盖快照
- pipeline:         编排样本加载 -> 评分 -> 分批选择 -> 持久化 -> 报告
- reports:          JSON / CSV / Markdown 报告导出
"""

__version__ = "1.0.0"
