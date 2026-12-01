"""业务错误码定义与错误记录收集。"""

from dataclasses import dataclass

# ---- 业务错误码 ---------------------------------------------------------
E1001_MISSING_COLUMN = "E1001"      # 缺少必需列（文件级，终止本次读取）
E1002_NON_FINITE = "E1002"          # 存在缺失/非有限值，跳过该样本
E1003_LABEL_OUT_OF_RANGE = "E1003"  # 类别标签越界，跳过该样本
E2001_CROSS_REJECTED = "E2001"      # 交叉组合因增益/相关性被淘汰（记录，非致命）
E3001_NO_VALID_SAMPLE = "E3001"     # 清洗后无有效样本
E4001_AUDIT_MISMATCH = "E4001"      # 独立核算与阈值搜索结果不一致
E4002_THRESHOLD_FAIL = "E4002"      # 阈值优化后代价未低于/等于基线
E5001_SCENARIO_FAIL = "E5001"       # 人工场景检验未通过

ERROR_TEXT = {
    E1001_MISSING_COLUMN: "缺少必需列",
    E1002_NON_FINITE: "字段存在缺失或非有限值，跳过该样本",
    E1003_LABEL_OUT_OF_RANGE: "类别标签越界，跳过该样本",
    E2001_CROSS_REJECTED: "交叉组合被淘汰",
    E3001_NO_VALID_SAMPLE: "清洗后无有效样本，终止流程",
    E4001_AUDIT_MISMATCH: "独立代价核算与阈值搜索结果不一致",
    E4002_THRESHOLD_FAIL: "阈值优化未达到代价最小目标",
    E5001_SCENARIO_FAIL: "人工场景检验未通过",
}


@dataclass
class ErrorRecord:
    """单条业务错误记录。"""

    code: str
    stage: str
    detail: str
    row_id: str = ""

    def as_dict(self):
        return {
            "code": self.code,
            "text": ERROR_TEXT.get(self.code, ""),
            "stage": self.stage,
            "row_id": self.row_id,
            "detail": self.detail,
        }


class ErrorLog:
    """收集整条流水线的业务错误，便于写入工作目录核对。"""

    def __init__(self):
        self.records: list[ErrorRecord] = []

    def add(self, code: str, stage: str, detail: str, row_id: str = ""):
        self.records.append(ErrorRecord(code, stage, detail, str(row_id)))

    def codes(self):
        return sorted({r.code for r in self.records})

    def has(self, code: str) -> bool:
        return any(r.code == code for r in self.records)

    def as_dicts(self):
        return [r.as_dict() for r in self.records]
