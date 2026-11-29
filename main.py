"""检索内核命令行入口：生成样本、枚举、裁决、执行、基准比对、报告。"""

import os

from retrieval.baseline import diff_results, run_baseline
from retrieval.cost import decide, row_count
from retrieval.datagen import generate
from retrieval.dnf import merge_branch, to_dnf
from retrieval.enumerate import enumerate_candidates
from retrieval.executor import execute
from retrieval.queries import QUERIES
from retrieval.report import render_header, render_query, render_summary
from retrieval.schema import init_db
from retrieval.validate import validate_query

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "data", "meeting.db")
REPORT_PATH = os.path.join(BASE_DIR, "reports", "retrieval_report.txt")


def run_query(conn, query):
    reject_reason = validate_query(conn, query)
    if reject_reason is not None:
        return {
            "id": query["id"],
            "desc": query["desc"],
            "rejected": True,
            "reject_reason": reject_reason,
        }
    branches = to_dnf(query["where"])
    merged_branches = [merge_branch(branch) for branch in branches]
    enumeration = enumerate_candidates(merged_branches)
    decision = decide(conn, enumeration)
    hits_first = execute(conn, decision, merged_branches)
    hits_second = execute(conn, decision, merged_branches)
    baseline_hits = run_baseline(conn, query)
    return {
        "id": query["id"],
        "desc": query["desc"],
        "rejected": False,
        "enumeration": enumeration,
        "decision": decision,
        "hits": hits_first,
        "repeat_identical": hits_first == hits_second,
        "diffs": diff_results(hits_first, baseline_hits),
    }


def main():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    os.makedirs(os.path.dirname(REPORT_PATH), exist_ok=True)
    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)
    conn = init_db(DB_PATH)
    stats = generate(conn)
    n_rows = row_count(conn)

    results = [run_query(conn, query) for query in QUERIES]

    lines = render_header(stats, n_rows)
    for result in results:
        lines.append("")
        lines.extend(render_query(result))
    lines.append("")
    lines.extend(render_summary(results))
    text = "\n".join(lines)

    print(text)
    with open(REPORT_PATH, "w", encoding="utf-8") as fh:
        fh.write(text + "\n")
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
