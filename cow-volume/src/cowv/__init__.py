"""COW 快照卷内核（仅依赖 Python 标准库）。

模块划分：
  errors    稳定的 E_xxx 业务异常
  models    卷、覆盖写、读取请求等纯数据结构
  loader    卷映像装载与父链合法性校验
  index     增量维护的版本索引与逐块解析
  walker    独立遍历参考实现（不使用版本索引）
  refs      引用计数与保留依据
  deletion  删除指令裁决与延迟回收归属表
  audit     两套实现逐块比对
  accounts  卷空间账目
  store     状态持久化（不修改卷映像源文件）
  engine    端到端编排，支持重启续跑
"""

from .errors import CowError, CODES
from .models import Overwrite, Snapshot, Volume, ReadRequest, ReaderEvent, DeleteOrder
from .engine import Engine

__all__ = [
    "CowError",
    "CODES",
    "Overwrite",
    "Snapshot",
    "Volume",
    "ReadRequest",
    "ReaderEvent",
    "DeleteOrder",
    "Engine",
]
