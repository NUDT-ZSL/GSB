"""独立副本覆盖检查器。

该模块不导入 :mod:`archive_audit.kernel`，而是重新读取批次清单和副本分布，
使用直接的 ``set`` 逐页集合运算复算完整度与归属可行性，再与 SQLite 中的
主归属视图逐批次比对。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import uuid
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any


def load_json_file(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def extract_items(raw: Any, keys: tuple[str, ...]) -> list[Any]:
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict):
        for key in keys:
            value = raw.get(key)
            if isinstance(value, list):
                return value
    return []


def page_values(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, (int, str)):
        return [value]
    return []


def normalize_page(page: Any) -> int | str:
    if isinstance(page, bool):
        return str(page)
    if isinstance(page, int):
        return page
    text = str(page).strip()
    if text.isdigit() or (text.startswith("-") and text[1:].isdigit()):
        return int(text)
    return text


def flatten_replicas(raw: Any) -> list[dict[str, Any]]:
    """独立扁平化副本记录，支持样本使用的扁平结构和常见嵌套结构。"""
    records: list[dict[str, Any]] = []

    def consume(record: Any, context: dict[str, Any] | None = None) -> None:
        if not isinstance(record, dict):
            return
        context = context or {}
        batch_id = record.get("batch_id") or record.get("batch") or context.get("batch_id")
        cluster_id = record.get("cluster_id") or record.get("cluster") or context.get("cluster_id")
        node_id = record.get("node_id") or record.get("node") or context.get("node_id")
        pages = [normalize_page(page) for page in page_values(record.get("pages") or record.get("page_numbers"))]
        if batch_id and cluster_id and pages:
            records.append(
                {
                    "batch_id": str(batch_id),
                    "cluster_id": str(cluster_id),
                    "node_id": str(node_id or "UNKNOWN"),
                    "pages": pages,
                }
            )

    for record in extract_items(raw, ("replicas", "distributions", "records", "copies")):
        consume(record)
        if isinstance(record, dict):
            for node in record.get("nodes") or []:
                consume(node, {"batch_id": record.get("batch_id"), "cluster_id": record.get("cluster_id")})

    if isinstance(raw, dict):
        for cluster in raw.get("clusters") or []:
            if not isinstance(cluster, dict):
                continue
            context = {"cluster_id": cluster.get("cluster_id") or cluster.get("id")}
            for node in cluster.get("nodes") or []:
                if not isinstance(node, dict):
                    continue
                node_context = {**context, "node_id": node.get("node_id") or node.get("id")}
                for replica in node.get("replicas") or node.get("copies") or node.get("batches") or []:
                    consume(replica, node_context)
                consume(node, {"batch_id": node.get("batch_id"), **node_context})
    return records


def independent_check(batches_raw: Any, replicas_raw: Any) -> dict[str, dict[str, Any]]:
    """逐批次、逐集群用集合运算复算覆盖和可行归属。"""
    batch_items = extract_items(batches_raw, ("batches", "batch_list", "items", "records"))
    if not batch_items and isinstance(batches_raw, dict) and batches_raw.get("batch_id"):
        batch_items = [batches_raw]

    replica_records = flatten_replicas(replicas_raw)
    by_batch: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in replica_records:
        by_batch[record["batch_id"]].append(record)

    checked: dict[str, dict[str, Any]] = {}
    for batch in batch_items:
        if not isinstance(batch, dict):
            continue
        batch_id = str(batch.get("batch_id") or batch.get("id"))
        explicit = batch.get("page_numbers") or batch.get("expected_pages") or batch.get("pages")
        if isinstance(explicit, list) and explicit:
            expected = [normalize_page(page) for page in explicit]
            declared = int(batch.get("declared_page_count") or batch.get("page_count") or len(expected))
        else:
            declared = int(batch.get("declared_page_count") or batch.get("page_count") or 0)
            expected = list(range(1, declared + 1))
        expected_set = set(expected)

        cluster_pages: dict[str, set[Any]] = defaultdict(set)
        cluster_total: dict[str, int] = defaultdict(int)
        for record in by_batch.get(batch_id, []):
            cluster_id = record["cluster_id"]
            cluster_total[cluster_id] += len(record["pages"])
            cluster_pages[cluster_id].update(record["pages"])

        clusters: dict[str, dict[str, Any]] = {}
        for cluster_id, pages in cluster_pages.items():
            covered_set = pages & expected_set
            covered_count = len(covered_set)
            clusters[cluster_id] = {
                "covered_page_count": covered_count,
                "completeness": covered_count / declared if declared else 0.0,
                "is_full": bool(declared and covered_count == declared),
                "replica_total": cluster_total[cluster_id],
                "pages": sorted(covered_set, key=lambda p: (0, p) if isinstance(p, int) else (1, str(p))),
            }

        ranked_ids = sorted(
            clusters,
            key=lambda cid: (
                0 if clusters[cid]["is_full"] else 1,
                -clusters[cid]["covered_page_count"],
                -clusters[cid]["replica_total"],
                cid,
            ),
        )
        winner = ranked_ids[0] if ranked_ids else None
        basis = (
            "SINGLE_CLUSTER_FULL"
            if winner and clusters[winner]["is_full"]
            else "CROSS_CLUSTER_ASSEMBLY"
            if winner
            else "NO_AVAILABLE_COPY"
        )
        checked[batch_id] = {
            "declared_page_count": declared,
            "clusters": clusters,
            "winner_cluster_id": winner,
            "ownership_basis": basis,
            "ranked_cluster_ids": ranked_ids,
        }
    return checked


def _connect_db(db_path: str | Path, write: bool = True) -> sqlite3.Connection:
    path = Path(db_path)
    if not path.exists():
        raise FileNotFoundError(f"主核验数据库不存在，请先运行 archive_verify.py run: {path}")
    conn = sqlite3.connect(path, isolation_level=None)
    conn.row_factory = sqlite3.Row
    if write:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS coverage_check_runs (
                check_run_id TEXT PRIMARY KEY,
                checked_at TEXT NOT NULL,
                batch_count INTEGER NOT NULL,
                difference_count INTEGER NOT NULL,
                report_json TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS coverage_check_diffs (
                check_run_id TEXT NOT NULL,
                batch_id TEXT NOT NULL,
                field_name TEXT NOT NULL,
                main_value TEXT,
                checker_value TEXT,
                PRIMARY KEY (check_run_id, batch_id, field_name)
            )
            """
        )
    return conn


def run_check(
    batches_path: str | Path,
    replicas_path: str | Path,
    db_path: str | Path,
    write_db: bool = True,
) -> dict[str, Any]:
    batches_raw = load_json_file(batches_path)
    replicas_raw = load_json_file(replicas_path)
    recomputed = independent_check(batches_raw, replicas_raw)
    conn = _connect_db(db_path, write=write_db)

    differences: list[dict[str, Any]] = []
    try:
        for batch_id, expected in sorted(recomputed.items(), key=lambda item: item[0]):
            main_batch = conn.execute(
                "SELECT owner_cluster_id, ownership_basis FROM batches WHERE batch_id = ?",
                (batch_id,),
            ).fetchone()
            if main_batch is None:
                differences.append(
                    {
                        "batch_id": batch_id,
                        "field_name": "main_batch_presence",
                        "main_value": None,
                        "checker_value": "present",
                    }
                )
                continue

            if main_batch["owner_cluster_id"] != expected["winner_cluster_id"]:
                differences.append(
                    {
                        "batch_id": batch_id,
                        "field_name": "owner_cluster_id",
                        "main_value": main_batch["owner_cluster_id"],
                        "checker_value": expected["winner_cluster_id"],
                    }
                )
            if main_batch["ownership_basis"] != expected["ownership_basis"]:
                differences.append(
                    {
                        "batch_id": batch_id,
                        "field_name": "ownership_feasibility",
                        "main_value": main_batch["ownership_basis"],
                        "checker_value": expected["ownership_basis"],
                    }
                )

            main_coverage = {
                row["cluster_id"]: dict(row)
                for row in conn.execute(
                    "SELECT cluster_id, covered_page_count, completeness, is_full FROM page_coverage WHERE batch_id = ?",
                    (batch_id,),
                )
            }
            for cluster_id, checker_metric in sorted(expected["clusters"].items()):
                main_metric = main_coverage.get(cluster_id)
                if main_metric is None:
                    differences.append(
                        {
                            "batch_id": batch_id,
                            "field_name": f"page_coverage_count:{cluster_id}",
                            "main_value": None,
                            "checker_value": checker_metric["covered_page_count"],
                        }
                    )
                    continue
                if int(main_metric["covered_page_count"]) != checker_metric["covered_page_count"]:
                    differences.append(
                        {
                            "batch_id": batch_id,
                            "field_name": f"page_coverage_count:{cluster_id}",
                            "main_value": main_metric["covered_page_count"],
                            "checker_value": checker_metric["covered_page_count"],
                        }
                    )
                if abs(float(main_metric["completeness"]) - checker_metric["completeness"]) > 1e-9:
                    differences.append(
                        {
                            "batch_id": batch_id,
                            "field_name": f"completeness:{cluster_id}",
                            "main_value": main_metric["completeness"],
                            "checker_value": checker_metric["completeness"],
                        }
                    )
                if bool(main_metric["is_full"]) != checker_metric["is_full"]:
                    differences.append(
                        {
                            "batch_id": batch_id,
                            "field_name": f"is_full:{cluster_id}",
                            "main_value": bool(main_metric["is_full"]),
                            "checker_value": checker_metric["is_full"],
                        }
                    )

            for cluster_id in sorted(set(main_coverage) - set(expected["clusters"])):
                differences.append(
                    {
                        "batch_id": batch_id,
                        "field_name": f"page_coverage_count:{cluster_id}",
                        "main_value": main_coverage[cluster_id]["covered_page_count"],
                        "checker_value": None,
                    }
                )

        report = {
            "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "checker": "independent_set_coverage_checker",
            "batch_count": len(recomputed),
            "difference_count": len(differences),
            "consistent": not differences,
            "differences": differences,
        }

        if write_db:
            check_run_id = (
                f"CHECK-{datetime.now().strftime('%Y%m%dT%H%M%S%f')}-"
                f"{len(differences)}-{uuid.uuid4().hex[:8]}"
            )
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    "INSERT INTO coverage_check_runs(check_run_id, checked_at, batch_count, difference_count, report_json) VALUES (?, ?, ?, ?, ?)",
                    (
                        check_run_id,
                        report["checked_at"],
                        report["batch_count"],
                        report["difference_count"],
                        json.dumps(report, ensure_ascii=False),
                    ),
                )
                for diff in differences:
                    conn.execute(
                        "INSERT INTO coverage_check_diffs(check_run_id, batch_id, field_name, main_value, checker_value) VALUES (?, ?, ?, ?, ?)",
                        (
                            check_run_id,
                            diff["batch_id"],
                            diff["field_name"],
                            json.dumps(diff["main_value"], ensure_ascii=False),
                            json.dumps(diff["checker_value"], ensure_ascii=False),
                        ),
                    )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return report
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="coverage_checker.py",
        description="独立逐页集合覆盖检查器：复算完整度与归属可行性并比对主 SQLite 视图。",
    )
    parser.add_argument("--batches", required=True, help="扫描批次清单 JSON 路径")
    parser.add_argument("--replicas", required=True, help="集群节点副本分布 JSON 路径")
    parser.add_argument("--db", default="archive_audit.db", help="主核验 SQLite 数据库路径")
    parser.add_argument("--report", help="可选：将差异报告写入 JSON 文件")
    parser.add_argument("--no-write-db", action="store_true", help="只输出报告，不写检查结果表")
    args = parser.parse_args(argv)

    report = run_check(
        args.batches, args.replicas, args.db, write_db=not args.no_write_db
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.report:
        Path(args.report).write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return 1 if report["difference_count"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
