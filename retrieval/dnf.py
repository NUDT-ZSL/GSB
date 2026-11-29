"""检索条件结构展开：合取/析取树 -> 合取分支（DNF），分支内按列归并谓词。"""


def to_dnf(node):
    """把 and/or 嵌套结构展开为合取分支列表，每个分支是谓词叶子列表。"""
    if "and" in node:
        branches = [[]]
        for child in node["and"]:
            child_branches = to_dnf(child)
            branches = [head + tail for head in branches for tail in child_branches]
        return branches
    if "or" in node:
        branches = []
        for child in node["or"]:
            branches.extend(to_dnf(child))
        return branches
    return [[node]]


def merge_branch(predicates):
    """分支内按列名归并等值与闭区间谓词。

    返回 {列名: ("eq", 值) 或 ("range", 下界, 上界)}；
    若谓词相互矛盾（等值冲突 / 区间交集为空 / 等值落在区间外）返回 None。
    """
    merged = {}
    for pred in predicates:
        col = pred["col"]
        if "eq" in pred:
            new = ("eq", pred["eq"])
        else:
            lo, hi = pred["range"]
            new = ("range", lo, hi)
        cur = merged.get(col)
        if cur is None:
            merged[col] = new
            continue
        combined = _combine(cur, new)
        if combined is None:
            return None
        merged[col] = combined
    return merged


def _combine(left, right):
    if left[0] == "eq" and right[0] == "eq":
        return left if left[1] == right[1] else None
    if left[0] == "eq":
        eq, rng = left, right
    elif right[0] == "eq":
        eq, rng = right, left
    else:
        lo = max(left[1], right[1])
        hi = min(left[2], right[2])
        return ("range", lo, hi) if lo <= hi else None
    if rng[1] <= eq[1] <= rng[2]:
        return eq
    return None


def key_sequence(merged):
    """把归并结果整理为确定性的索引键序列（按列名排序）。"""
    seq = []
    for col in sorted(merged):
        pred = merged[col]
        if pred[0] == "eq":
            seq.append((col, "eq", pred[1]))
        else:
            seq.append((col, "range", pred[1], pred[2]))
    return seq
