"""跨版本法规案例汇编：确定性生成、条文引用解析、事件抽取与归属核对工作台。

仅使用 Python 标准库。模块划分：
- common: 中文数字、日期归一化、切句、标识构造等共享工具
- lexicons: 八类事件触发词典、论元模板线索、回指模式
- extract_refs: 显式条文号 / 简称 / 省略序号引用解析
- extract_events: 法律事件实例与四类论元抽取
- versioning: 跨版本条文消歧与判定记录
- attribution: 引用—事件归属（共现 / 共指 / 作用域 / 歧义）
- context_view: 逐条回看上下文窗口
- verify: 与生成器真值逐条核对
- pipeline: 编排并产出 result.json
"""

__version__ = "1.0.0"
