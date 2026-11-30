"""业务错误码、错误记录与汇总。

错误码分段：
  E1xxx 平行语料 / 词对齐输入问题
  E2xxx 语言模型 / 单语语料问题
  E3xxx 短语切分问题
  E4xxx 快照与版本问题
  E5xxx 解码问题

所有错误均不中断批处理：读取阶段跳过坏行并记录，解码阶段单句失败
只记录该句失败原因，后续句子继续处理。
"""

from dataclasses import dataclass


# 致命：文件无法读取
E_FILE_NOT_FOUND = "E1000"
# 平行句对行格式异常（缺少 ||| 分隔符等）
E_PARALLEL_BAD_FORMAT = "E1001"
# 句长悬殊，跳过整句（长度比超阈值或短句对超长目标）
E_LENGTH_MISMATCH = "E1002"
# 对齐稀疏，跳过整句（对齐点覆盖的源词比例过低）
E_SPARSE_ALIGNMENT = "E1003"
# 对齐行格式异常（无法解析的 i-j 项）
E_ALIGNMENT_BAD_FORMAT = "E1004"
# 对齐越界（索引超出对应句长度）
E_ALIGNMENT_OUT_OF_RANGE = "E1005"
# 对齐行编号缺失 / 重复 / 与平行句数量不符
E_ALIGNMENT_ID_MISMATCH = "E1006"
# 空句
E_EMPTY_SENTENCE = "E1007"
# 重复短语对（聚合时去重，仅记录信息级提示）
E_DUPLICATE_PAIR = "E1008"
# 句对未抽取出任何一致短语
E_NO_PHRASE_EXTRACTED = "E1009"

# 单语语料空行
E_MONO_EMPTY_LINE = "E2001"
# 语言模型阶数非法
E_LM_BAD_ORDER = "E2002"

# 切分数量超过安全上限，截断枚举
E_SEG_OVERFLOW = "E3001"
# 句子无法产生任何完整切分（理论上不应发生，回退路径保底）
E_SEG_IMPOSSIBLE = "E3002"

# 快照文件损坏 / 格式不符
E_SNAPSHOT_CORRUPT = "E4001"
# 快照过期：语料指纹与快照内指纹不一致
E_SNAPSHOT_STALE = "E4002"

# 单句解码失败
E_DECODE_FAILED = "E5001"


SEVERITY_ERROR = "error"
SEVERITY_WARNING = "warning"
SEVERITY_INFO = "info"


@dataclass(frozen=True)
class ErrorRecord:
    """单条业务错误记录，可 JSON 序列化。"""

    code: str
    severity: str
    message: str
    line_no: int | None = None
    sid: int | None = None

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "line_no": self.line_no,
            "sid": self.sid,
        }


class ErrorCollector:
    """收集错误记录，保证输出顺序确定（按加入顺序）。"""

    def __init__(self) -> None:
        self._records: list[ErrorRecord] = []

    def add(
        self,
        code: str,
        message: str,
        *,
        line_no: int | None = None,
        sid: int | None = None,
        severity: str = SEVERITY_ERROR,
    ) -> None:
        self._records.append(
            ErrorRecord(
                code=code,
                severity=severity,
                message=message,
                line_no=line_no,
                sid=sid,
            )
        )

    @property
    def records(self) -> list[ErrorRecord]:
        return list(self._records)

    def codes(self) -> list[str]:
        return [record.code for record in self._records]

    def has_errors(self) -> bool:
        return any(r.severity == SEVERITY_ERROR for r in self._records)

    def to_dicts(self) -> list[dict]:
        return [record.to_dict() for record in self._records]

    def __len__(self) -> int:
        return len(self._records)
