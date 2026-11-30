from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


RECOMMENDATIONS: dict[str, str] = {
    "E_EMPTY_FILE": "确认输入文件存在且非空；CSV 至少需要表头和一行数据。",
    "E_EMPTY_CANDIDATE_LIBRARY": "候选库为空。请补充候选分子行，或检查是否误传了标注集。",
    "E_EMPTY_LABELED_SET": "标注集为空。请提供含 SMILES 与目标值的训练数据。",
    "E_EMPTY_VALIDATION_LIBRARY": "独立校验集为空。请提供人工构造的已知性质分子及实测值。",
    "E_SCHEMA_INVALID": "检查文件表头；SMILES 列可命名为 smiles/SMILES，目标列可命名为 target/activity。",
    "E_INVALID_SMILES": "跳过该分子；检查 SMILES 括号、环闭合、价态与编码是否符合 RDKit 语法。",
    "E_EMPTY_SMILES": "该行 SMILES 为空；补充分子结构或删除空行。",
    "E_NO_VALID_CANDIDATES": "所有候选均无法解析或未通过边界检查；修复结构后重跑，并查看规范化日志。",
    "E_NORMALIZATION_FAILED": "检查该分子的电荷、同位素或互变异构结构；可先单独用 RDKit 解析定位问题。",
    "E_MOLECULAR_WEIGHT_OUT_OF_RANGE": "检查分子量是否落在合理区间；疑似聚合物、盐残余或异常大分子应人工复核。",
    "E_NONFINITE_FEATURE": "描述符出现 NaN/无穷；检查异常价态、金属配位或不完整结构。",
    "E_INVALID_TARGET": "目标值必须是有限数值；删除缺失值、文本标签或改用数值型活性。",
    "E_MISSING_TARGET": "标注行缺少目标值；补齐活性数值，或将无标签分子移出训练集。",
    "E_INSUFFICIENT_TRAINING_DATA": "训练样本过少，无法稳定拟合；至少提供 8 个有效训练分子。",
    "E_EXTREME_CLASS_IMBALANCE": "正负样本比例过于极端；补充少数类样本，或改用连续活性值回归。",
    "E_EMPTY_SPLIT": "训练/验证/留出划分中存在空集合；调整 split 字段或提供更多标注行。",
    "E_INVALID_SPLIT": "split 只能取 train/training、validation/valid/val、holdout/test。",
    "E_MISSING_SPLIT": "部分标注行缺少 split；请补齐每一行的划分，或移除整个 split 列以启用确定性哈希划分。",
    "E_SPLIT_LEAKAGE": "同一规范化分子横跨多个划分；移除重复结构后重新划分，避免评估泄漏。",
    "E_FEATURE_SCHEMA_MISMATCH": "模型与当前数据的特征定义不一致；请使用生成该模型的同一版本流水线。",
    "E_MODEL_NOT_FOUND": "找不到模型文件；先运行 screen 命令生成 model.json。",
    "E_MODEL_INVALID": "模型文件损坏或字段不完整；重新训练模型。",
    "E_THRESHOLD_INVALID": "阈值必须是有限数值；检查 --threshold 参数。",
    "E_TOP_K_INVALID": "入选名额必须是非负整数；检查 --top-k 参数。",
    "E_DUPLICATE_ID": "输入编号重复；建议为每个分子提供唯一 ID。流水线会自动加后缀以保证可追溯性。",
    "E_RDKIT_MISSING": "当前环境缺少 RDKit；安装 numpy 与 rdkit 后重跑。",
}


@dataclass
class BusinessError(Exception):
    code: str
    message: str
    recommendation: str | None = None
    details: dict[str, Any] = field(default_factory=dict)
    exit_code: int = 2

    def __post_init__(self) -> None:
        if self.recommendation is None:
            self.recommendation = RECOMMENDATIONS.get(
                self.code, "查看错误详情与输入文件后修正并重跑。"
            )
        Exception.__init__(self, f"{self.code}: {self.message}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "error_code": self.code,
            "message": self.message,
            "recommendation": self.recommendation,
            "details": self.details,
        }


def warning(code: str, message: str, **details: Any) -> dict[str, Any]:
    return {"code": code, "message": message, **details}

