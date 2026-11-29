"""候选复合索引枚举：索引键序列与候选清单求交，计算首列前缀覆盖。"""

from .dnf import key_sequence
from .schema import CANDIDATE_INDEXES


def match_prefix(index_columns, merged):
    """沿复合索引列顺序计算被谓词覆盖的首列前缀。

    规则：等值列可延续前缀；闭区间列只能作为前缀的最后一列；
    遇到无谓词的列即停止。返回 (覆盖前缀列表, 残余谓词列列表)。
    """
    covered = []
    for col in index_columns:
        pred = merged.get(col)
        if pred is None:
            break
        if pred[0] == "eq":
            covered.append((col, "eq", pred[1]))
        else:
            covered.append((col, "range", pred[1], pred[2]))
            break
    covered_cols = {item[0] for item in covered}
    residual = [col for col in sorted(merged) if col not in covered_cols]
    return covered, residual


def enumerate_candidates(merged_branches):
    """对每个分支枚举候选复合索引，给出可用与不可用明细。"""
    details = []
    for branch_no, merged in enumerate(merged_branches, start=1):
        if merged is None:
            details.append({
                "branch": branch_no,
                "satisfiable": False,
                "key_sequence": [],
                "usable": [],
                "unusable": [],
            })
            continue
        usable, unusable = [], []
        for index_name, index_cols in CANDIDATE_INDEXES:
            covered, residual = match_prefix(index_cols, merged)
            entry = {
                "index": index_name,
                "columns": index_cols,
                "covered_prefix": covered,
                "residual_columns": residual,
            }
            if covered:
                usable.append(entry)
            else:
                entry["missing_prefix"] = (
                    "索引首列 %s 上没有任何等值或闭区间谓词" % index_cols[0]
                )
                unusable.append(entry)
        details.append({
            "branch": branch_no,
            "satisfiable": True,
            "key_sequence": key_sequence(merged),
            "usable": usable,
            "unusable": unusable,
        })
    return details
