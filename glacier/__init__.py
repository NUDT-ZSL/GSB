"""冰川高山站点冰温剖面观测裁决包。

仅依赖 Python 标准库（sqlite3 / argparse / random / json / math 等）。
四个阶段：generate（固定种子样本）-> adjudicate（谓词/覆盖/代价/裁决/执行）
-> verify（顺序扫描基准核对）-> reevaluate（迟到批次重估与全量一致核对）。
"""

__version__ = "1.0.0"
