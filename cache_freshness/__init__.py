"""跨语言检索缓存新鲜度裁决内核。

仅依赖 Python 标准库与 sqlite3。模块划分：

- config:   配置加载与相对路径解析
- normalize: 查询词大小写折叠 / NFKC 全半角归一 / 空白压缩
- dictionary: 本地双语词典装载与跨语言翻译
- retrieval: 原文语种词项召回 + 词典翻译召回 + 融合排序
- storage:  SQLite 缓存、依赖索引、失效/淘汰/查询日志
- generator: 固定种子样本工程生成器
- kernel:    缓存新鲜度裁决、事件精确失效、容量淘汰、载入校验
- runner:    查询流与事件时间线编排（缓存模式 / 全回源基准模式）
- compare:   与全回源基准逐篇比对及语种对汇总
- cli:       命令行入口
"""

__version__ = "1.0.0"
