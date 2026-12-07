"""业务诊断码与命令行退出码。"""

from __future__ import annotations

from dataclasses import dataclass


# 退出码约定：0 成功；1 用法/配置/数据缺失；2 会话无事件；3 陈列位容量为零；
# 4 数据装载致命错误；5 查询目标不存在。
EXIT_OK = 0
EXIT_USAGE = 1
EXIT_SESSION_NO_EVENTS = 2
EXIT_POSITION_CAPACITY_ZERO = 3
EXIT_DATA_FATAL = 4
EXIT_NOT_FOUND = 5


@dataclass(frozen=True)
class Diagnostic:
    code: str
    exit_code: int
    message: str
    record_id: str | None = None

    def format(self) -> str:
        target = f" [record={self.record_id}]" if self.record_id else ""
        return f"[{self.code}]{target} {self.message}"


# 业务码字典（同时写入报告，便于核对）
BIZ_CODES = {
    "E0001_CONFIG_NOT_FOUND": "样本配置文件不存在或无法解析",
    "E0002_DATA_NOT_FOUND": "样本数据文件缺失，请先执行 generate 子命令",
    "E0003_DB_ERROR": "SQLite 持久化失败",
    "E1001_SESSION_NO_EVENTS": "巡检会话缺少任何事件，无法计算兴趣",
    "E1002_POSITION_CAPACITY_ZERO": "陈列位规则容量上限为零，无法承载任何陈列/补货",
    "E2001_SNAPSHOT_NOT_FOUND": "指定会话/批次/版本的推荐快照不存在",
    "W3001_PRODUCT_UNKNOWN_POSITION": "商品引用了不存在的陈列位",
    "W3002_POSITION_DUPLICATE_REGISTRATION": "同一陈列位在规则表中重复登记",
    "W3003_PRODUCT_DUPLICATE_ID": "商品标识重复登记",
    "W3004_EVENT_UNKNOWN_PRODUCT": "事件引用了商品识别记录中不存在的商品",
    "W3005_EVENT_INVALID_DWELL": "事件停留时长非法，已跳过该事件",
    "W3006_POSITION_BAD_CAPACITY": "陈列位容量字段非法",
    "W3007_PRODUCT_BAD_FEATURE": "商品图像特征向量缺失或维度不一致",
}


class BusinessDiagnostic(Exception):
    """携带业务码的致命诊断集合，CLI 据此输出并返回非零退出码。"""

    def __init__(self, diagnostics: list[Diagnostic]):
        self.diagnostics = diagnostics
        codes = ", ".join(d.code for d in diagnostics)
        super().__init__(f"business diagnostics: {codes}")

    @property
    def exit_code(self) -> int:
        # 多个致命诊断同时出现时，取最严重（退出码数值最大的业务类）。
        return max(d.exit_code for d in self.diagnostics)


class ConfigError(Exception):
    """配置文件缺失或字段非法。"""


class DataNotFoundError(Exception):
    """生成的样本数据目录缺少必需文件。"""
