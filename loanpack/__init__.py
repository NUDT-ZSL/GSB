"""藏品借展多任务联合训练批次：确定性生成、首次适配装箱、
段内位置重置、块对角因果掩码、逐样本前向一致性比对与 SQLite 快照。

模块划分：
- errors:   整数业务码（含 E_DIFF_POS / E_DIFF_MASK）
- config:   配置模型与配置摘要
- samples:  固定种子样本/批预算生成、非法输入校验
- packing:  首次适配装箱与延后重试/终态丢弃状态机
- positions: 段内重置位置编号与全局偏移
- mask:     NumPy 块对角下三角可见性掩码
- forward:  确定性微型前向（位置编码 + 掩码注意力）
- reference: 独立逐样本参考路径与逐段一致性比对/分歧定位
- snapshot:  SQLite 版本化快照写入与回读
- pipeline:  编排与 JSON 产物
- verify:    验收套件（真值核对、边界场景、故障注入、重复运行）
- cli:       命令行入口
"""

__version__ = "1.0.0"
