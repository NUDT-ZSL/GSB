"""本地列式存储与查询内核（仅依赖 Python 标准库）。

模块划分：
- errors      业务错误码与异常类型
- config      配置加载与指纹
- model       列模式与记录容器
- generator   确定性交易流水与查询生成器
- codecs      原始/位宽打包/字典/游程编码
- stats       列块统计与编码选择
- tablet      时间分区与列块切分
- skipindex   块级跳过索引
- store       元数据持久化与复用
- query       谓词解析、块排除与候选块解码
- benchmark   多参数组合对比与一致性验收
"""

__all__ = [
    "errors",
    "config",
    "model",
    "generator",
    "codecs",
    "stats",
    "tablet",
    "skipindex",
    "store",
    "query",
    "benchmark",
]
