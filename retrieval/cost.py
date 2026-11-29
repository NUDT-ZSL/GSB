"""访问路径代价模型：基于当前实际行数与谓词列取值分布现算，不依赖统计摘要。"""

import math

# 代价模型常量（写入报告，保证可复算）。
ROWS_PER_PAGE = 40           # 消息表每页行数
INDEX_ENTRIES_PER_PAGE = 80  # 索引叶页每页条目数
PAGE_WEIGHT = 10             # 一次页面访问折合的键比较次数


def row_count(conn):
    return conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]


def _prefix_where(covered):
    clauses, params = [], []
    for item in covered:
        if item[1] == "eq":
            clauses.append("%s = ?" % item[0])
            params.append(item[2])
        else:
            clauses.append("%s BETWEEN ? AND ?" % item[0])
            params.extend((item[2], item[3]))
    return " AND ".join(clauses), params


def prefix_match_count(conn, covered):
    """现查候选索引前缀谓词当前命中的行数（取值分布的实时度量）。"""
    where, params = _prefix_where(covered)
    sql = "SELECT COUNT(*) FROM messages"
    if where:
        sql += " WHERE " + where
    return conn.execute(sql, params).fetchone()[0]


def full_scan_cost(n_rows):
    """全表扫描：逐行比较 + 顺序页访问。"""
    comparisons = n_rows
    pages = math.ceil(n_rows / ROWS_PER_PAGE)
    return {
        "path": "full_scan",
        "comparisons": comparisons,
        "pages": pages,
        "total": comparisons + pages * PAGE_WEIGHT,
    }


def index_scan_cost(conn, n_rows, branch_details):
    """索引扫描：按分支累加定位比较、区间条目扫描、索引页与回表页。

    每个分支取该分支可用候选中代价最低的一个复合索引。
    返回 (总代价, 每分支选用明细)；任一分支无可用候选时返回 (None, 明细)。
    """
    total = {"comparisons": 0, "pages": 0, "total": 0}
    per_branch = []
    seek = math.ceil(math.log2(n_rows)) if n_rows > 1 else 1
    for detail in branch_details:
        if not detail["satisfiable"]:
            per_branch.append({
                "branch": detail["branch"],
                "satisfiable": False,
                "note": "分支谓词矛盾，贡献 0 行",
            })
            continue
        if not detail["usable"]:
            per_branch.append({
                "branch": detail["branch"],
                "satisfiable": True,
                "note": "无候选索引覆盖该分支谓词首列前缀",
            })
            return None, per_branch
        best = None
        for cand in detail["usable"]:
            matched = prefix_match_count(conn, cand["covered_prefix"])
            residual_evals = matched * len(cand["residual_columns"])
            comparisons = seek + matched + residual_evals
            index_pages = math.ceil(matched / INDEX_ENTRIES_PER_PAGE)
            table_pages = matched  # 回表按行计，最坏每行一次页访问
            pages = index_pages + table_pages
            cand_cost = {
                "index": cand["index"],
                "matched_rows": matched,
                "seek_comparisons": seek,
                "residual_evals": residual_evals,
                "comparisons": comparisons,
                "index_pages": index_pages,
                "table_pages": table_pages,
                "pages": pages,
                "total": comparisons + pages * PAGE_WEIGHT,
            }
            if best is None or cand_cost["total"] < best["total"]:
                best = cand_cost
        best["branch"] = detail["branch"]
        best["satisfiable"] = True
        per_branch.append(best)
        total["comparisons"] += best["comparisons"]
        total["pages"] += best["pages"]
        total["total"] += best["total"]
    return total, per_branch


def decide(conn, branch_details):
    """访问路径裁决：索引扫描与全表扫描取总代价较小者，平手回全表。"""
    n_rows = row_count(conn)
    full = full_scan_cost(n_rows)
    index_cost, per_branch = index_scan_cost(conn, n_rows, branch_details)
    if index_cost is None:
        return {
            "n_rows": n_rows,
            "path": "full_scan",
            "reason": "存在分支没有任何候选复合索引覆盖其谓词首列前缀，退回全表扫描",
            "fallback": True,
            "full_cost": full,
            "index_cost": None,
            "per_branch": per_branch,
        }
    if index_cost["total"] < full["total"]:
        return {
            "n_rows": n_rows,
            "path": "index_scan",
            "reason": "索引扫描总代价 %d 低于全表扫描总代价 %d"
                      % (index_cost["total"], full["total"]),
            "fallback": False,
            "full_cost": full,
            "index_cost": index_cost,
            "per_branch": per_branch,
        }
    return {
        "n_rows": n_rows,
        "path": "full_scan",
        "reason": "索引扫描总代价 %d 不低于全表扫描总代价 %d，裁决回全表扫描"
                  % (index_cost["total"], full["total"]),
        "fallback": False,
        "full_cost": full,
        "index_cost": index_cost,
        "per_branch": per_branch,
    }
