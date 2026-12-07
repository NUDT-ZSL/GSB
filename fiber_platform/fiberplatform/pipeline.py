"""端到端编排：加载样本 -> 抽取归一 -> 初检分 -> 分批选择 -> SQLite -> 报告。

``run_pipeline`` 是验收脚本与 ``run_demo.py`` / CLI 共用的唯一入口，
全部业务结果以 JSON 可序列化字典返回，保证“重跑一致”可被独立比对。
"""

from __future__ import annotations

import hashlib
import json
import os
from typing import Any, Dict, List, Optional, Sequence

from . import storage
from .attribution import latest_attribution_by_node
from .reports import export_all
from .sample_generator import DEFAULT_SEED, generate_samples
from .scoring import (
    DIMENSIONS, DIM_WEIGHTS, GAP_LAMBDA, PRIOR_ALPHA, PRIOR_WEIGHT,
    SATURATION_PULLS, SCORE_ENTRY_GATE, SIM_WEIGHT, UCB_C,
    build_family_priors, query_similarity_matrix, score_all,
)
from .selection import ScenarioState, material_text, run_batch
from .taxonomy import GRADE_FAMILIES, NODES, TREE_ORDER, extract_material


PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DATA_DIR = os.path.join(PROJECT_ROOT, "data")
DEFAULT_OUTPUT_DIR = os.path.join(PROJECT_ROOT, "output")
DEFAULT_DB_PATH = os.path.join(DEFAULT_OUTPUT_DIR, "fiber_platform.db")

CONSTANTS = {
    "dimensions": list(DIMENSIONS),
    "dim_weights": [float(w) for w in DIM_WEIGHTS],
    "sim_weight": SIM_WEIGHT,
    "prior_weight": PRIOR_WEIGHT,
    "prior_alpha": PRIOR_ALPHA,
    "score_entry_gate": SCORE_ENTRY_GATE,
    "ucb_c": UCB_C,
    "gap_lambda": GAP_LAMBDA,
    "saturation_pulls": SATURATION_PULLS,
}


def load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def ensure_samples(data_dir: str, seed: int = DEFAULT_SEED) -> None:
    required = ["materials.json", "query_intents.json", "similarity_vectors.json",
                "history_materials.json", "edge_cases.json", "batch_scenarios.json"]
    if not all(os.path.exists(os.path.join(data_dir, name)) for name in required):
        generate_samples(seed=seed, data_dir=data_dir)


def load_samples(data_dir: str) -> Dict[str, Any]:
    return {
        "materials": load_json(os.path.join(data_dir, "materials.json"))["materials"],
        "vectors": {v["material_id"]: v["vector"]
                    for v in load_json(os.path.join(data_dir, "similarity_vectors.json"))["vectors"]},
        "history": load_json(os.path.join(data_dir, "history_materials.json"))["history"],
        "queries": load_json(os.path.join(data_dir, "query_intents.json"))["queries"],
        "scenarios": load_json(os.path.join(data_dir, "batch_scenarios.json"))["scenarios"],
        "edge_records": load_json(os.path.join(data_dir, "edge_cases.json"))["records"],
        "manifest": load_json(os.path.join(data_dir, "manifest.json")),
    }


def extract_all(materials: Sequence[dict]) -> Dict[str, dict]:
    index: Dict[str, dict] = {}
    for record in materials:
        text = material_text(record)
        result = extract_material(record["material_id"], text)
        index[record["material_id"]] = result.to_dict()
    return index


def _config_hash(seed: int, scenarios: Sequence[dict]) -> str:
    payload = json.dumps({"seed": seed, "scenarios": scenarios, "constants": CONSTANTS},
                         ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _build_coverage_series(scenario: dict, batches: Sequence[dict]) -> List[dict]:
    series: List[dict] = []
    for nid in TREE_ORDER:
        points = []
        for batch in batches:
            row = next((r for r in batch.get("coverage", []) if r["node_id"] == nid), None)
            if row is None:
                continue
            points.append({
                "batch_no": batch["batch_no"],
                "batch_seq": batch["batch_seq"],
                "candidate_count": row["candidate_count"],
                "exposed_distinct": row["exposed_distinct"],
                "batch_exposure_count": row["batch_exposure_count"],
                "coverage_rate": row["coverage_rate"],
                "uncovered_streak": row["uncovered_streak"],
            })
        if points:
            series.append({
                "scenario_id": scenario["scenario_id"],
                "node_id": nid,
                "node_name_zh": NODES[nid].name_zh,
                "node_level": NODES[nid].level,
                "points": points,
            })
    return series


def _run_scenario(scenario: dict, pool_records: Sequence[dict],
                  score_by_query: Dict[str, Dict[str, float]]) -> List[dict]:
    state = ScenarioState()
    score_map = score_by_query[scenario["query_id"]]
    batches: List[dict] = []
    for seq, cfg in enumerate(scenario["batches"], start=1):
        batch = run_batch(
            cfg, scenario["scenario_id"], seq, pool_records, score_map,
            state, query_id=scenario["query_id"], strategy="ucb_gap")
        batches.append(batch)
    return batches


def _run_baseline_main(main_scenario: dict, material_pool: Sequence[dict],
                       score_map: Dict[str, float]) -> dict:
    """对照基线：仅按初检分竞争探索预算（模拟旧投放），不落正式账目。"""
    state = ScenarioState()
    batches = []
    for seq, cfg in enumerate(main_scenario["batches"], start=1):
        batch = run_batch(cfg, "MAIN_BASELINE", seq, material_pool, score_map,
                          state, query_id=main_scenario["query_id"],
                          strategy="score_only")
        batches.append(batch)

    official_main_batches = None  # 由调用方补充对照数字
    node_coverage_final = []
    last_baseline = batches[-1] if batches else {}
    for row in last_baseline.get("coverage", []):
        if NODES[row["node_id"]].level != 2:
            continue
        node_coverage_final.append({
            "node_id": row["node_id"],
            "node_name_zh": row["node_name_zh"],
            "baseline_covered": row["exposed_distinct"],
            "baseline_coverage_rate": row["coverage_rate"],
            "baseline_streak": row["uncovered_streak"],
            "ucb_gap_covered": None,
            "ucb_gap_coverage_rate": None,
        })
    all_attr = [row for b in batches for row in b.get("attribution", [])]
    return {
        "strategy": "score_only",
        "description": "旧投放对照：探索预算仅按初检分排序消耗，无 UCB 奖金与覆盖缺口加权",
        "scenario_id": main_scenario["scenario_id"],
        "batches": batches,
        "node_coverage_final": node_coverage_final,
        "attribution_latest": latest_attribution_by_node(all_attr),
    }


def run_pipeline(data_dir: Optional[str] = None,
                 output_dir: Optional[str] = None,
                 db_path: Optional[str] = None,
                 reset_db: bool = True,
                 persist: bool = True,
                 write_reports: bool = True,
                 seed: Optional[int] = None) -> Dict[str, Any]:
    data_dir = data_dir or DEFAULT_DATA_DIR
    output_dir = output_dir or DEFAULT_OUTPUT_DIR
    db_path = db_path or os.path.join(output_dir, "fiber_platform.db")
    ensure_samples(data_dir, seed or DEFAULT_SEED)

    samples = load_samples(data_dir)
    seed = seed or int(samples["manifest"].get("seed", DEFAULT_SEED))
    materials = samples["materials"]
    vectors = samples["vectors"]
    history = samples["history"]
    queries = samples["queries"]
    scenarios = samples["scenarios"]
    edge_records = samples["edge_records"]

    # 1) 抽取归一（主材料 + 异常样本）
    ext_by_id = extract_all(materials)
    edge_extractions: List[dict] = []
    for record in edge_records:
        ext = extract_material(record.get("material_id") or f"__edge_{record['expect_code']}",
                                material_text(record)).to_dict()
        edge_extractions.append({
            "record_id": record.get("material_id"),
            "expect_code": record.get("expect_code"),
            "extraction": ext,
        })

    extraction_rows: List[dict] = []
    truth_exact = 0
    for record in materials:
        mid = record["material_id"]
        ext = ext_by_id[mid]
        truth = record["truth"]
        node_match = ext["leaf_node_id"] == truth["node_id"]
        family_match = ext["family_id"] == truth["family_id"]
        if node_match and family_match:
            truth_exact += 1
        row = dict(ext)
        row["material_name"] = record["name"]
        row["manual_label"] = record.get("manual_label")
        row["truth_node_id"] = truth["node_id"]
        row["truth_family_id"] = truth["family_id"]
        row["truth_node_match"] = node_match
        row["truth_family_match"] = family_match
        extraction_rows.append(row)

    # 2) 家族先验 + 初检分（按场景实际引用的查询分别计算）
    priors = build_family_priors(history)
    used_query_ids = sorted({sc["query_id"] for sc in scenarios})
    queries_by_id = {q["query_id"]: q for q in queries}
    score_by_query: Dict[str, Dict[str, float]] = {}
    score_report_scores: List[dict] = []
    for qid in used_query_ids:
        query = queries_by_id[qid]
        scored = score_all(materials, vectors, query, priors, ext_by_id)
        score_by_query[qid] = {s["material_id"]: s["initial_score"] for s in scored}
        score_report_scores.extend(scored)

    primary_query_id = scenarios[0]["query_id"]
    primary_scores = [s for s in score_report_scores if s["query_id"] == primary_query_id]
    primary_scores.sort(key=lambda s: (-s["initial_score"], s["material_id"]))
    matrix = query_similarity_matrix(materials, vectors, queries)

    # 3) 准备带抽取结果的批次材料池
    material_pool = [dict(r, _extraction=ext_by_id[r["material_id"]]) for r in materials]
    edge_pool: List[dict] = []
    for record, edge_ext in zip(edge_records, edge_extractions):
        edge_pool.append(dict(record, _extraction=edge_ext["extraction"]))
    pool_by_scenario: Dict[str, List[dict]] = {}
    for sc in scenarios:
        if sc.get("pool") == "materials+edge_cases":
            pool_by_scenario[sc["scenario_id"]] = material_pool + edge_pool
        else:
            pool_by_scenario[sc["scenario_id"]] = material_pool

    # 4) 逐场景逐批选择
    scenario_results: List[dict] = []
    all_batches: List[dict] = []
    all_exceptions: List[dict] = []
    all_attribution: List[dict] = []
    for sc in scenarios:
        batches = _run_scenario(sc, pool_by_scenario[sc["scenario_id"]], score_by_query)
        scenario_results.append({
            "scenario_id": sc["scenario_id"],
            "title_zh": sc.get("title_zh", ""),
            "query_id": sc["query_id"],
            "pool": sc.get("pool", "materials"),
            "batches": batches,
        })
        for batch in batches:
            all_batches.append(batch)
            for exc in batch["exceptions"]:
                all_exceptions.append({**exc, "scenario_id": sc["scenario_id"]})
            all_attribution.extend(batch["attribution"])

    # 末端归因清单：取每个场景最后一个批次的当前连续未覆盖层级
    final_attribution: List[dict] = []
    for scenario in scenario_results:
        if scenario["batches"]:
            final_attribution.extend(scenario["batches"][-1].get("attribution", []))

    # 5) 纯初检分基线对照（MAIN 场景）
    main_scenario = next(sc for sc in scenarios if sc["scenario_id"] == "MAIN")
    baseline = _run_baseline_main(main_scenario, material_pool,
                                  score_by_query[main_scenario["query_id"]])
    official_main_last = next(s for s in scenario_results if s["scenario_id"] == "MAIN")["batches"][-1]
    official_cover = {r["node_id"]: r for r in official_main_last["coverage"]}
    for row in baseline["node_coverage_final"]:
        off = official_cover.get(row["node_id"])
        if off:
            row["ucb_gap_covered"] = off["exposed_distinct"]
            row["ucb_gap_coverage_rate"] = off["coverage_rate"]

    # 6) SQLite 持久化 + 对账
    version: Optional[int] = None
    reconciliation_checks: List[dict] = []
    stale_rows: List[dict] = []
    if persist:
        if reset_db and os.path.exists(db_path):
            storage.reset_database(db_path)
        conn = storage.connect(db_path)
        try:
            version = storage.persist_run(
                conn, seed, _config_hash(seed, scenarios), data_dir, all_batches,
                note="fiber platform offline run")
            for batch in all_batches:
                reconciliation_checks.append(
                    storage.reconcile_batch(conn, version, batch["batch_no"]))
            stale_rows = storage.stale_snapshots(conn)
        finally:
            conn.close()

    # 7) 汇总报告结构
    by_code: Dict[str, int] = {}
    for exc in all_exceptions:
        by_code[exc["business_code"]] = by_code.get(exc["business_code"], 0) + 1
    batch_accepted = sum(1 for b in all_batches if b["status"] == "ACCEPTED")
    batch_rejected = sum(1 for b in all_batches if b["status"] == "REJECTED")

    coverage_series: List[dict] = []
    for scenario in scenario_results:
        coverage_series.extend(_build_coverage_series(scenario, scenario["batches"]))

    priors_summary = {
        family_id: {
            "family_sample_count": bucket["sample_count"],
            "canonical_node": next((f.node_id for f in GRADE_FAMILIES
                                    if f.family_id == family_id), None),
            "top_distribution": dict(sorted(bucket["distribution"].items(),
                                           key=lambda kv: -kv[1])[:5]),
        }
        for family_id, bucket in priors.items()
    }

    artifacts: Dict[str, Any] = {
        "seed": seed,
        "ledger_version": version,
        "db_path": db_path if persist else None,
        "constants": CONSTANTS,
        "extraction_report": {
            "summary": {
                "total_materials": len(materials),
                "truth_exact": truth_exact,
                "truth_match_rate": round(truth_exact / len(materials), 6),
                "pending_count": sum(1 for r in extraction_rows if r["pending_annotation"]),
                "edge_case_count": len(edge_records),
            },
            "materials": extraction_rows,
            "edge_cases": edge_extractions,
        },
        "score_report": {
            "primary_query_id": primary_query_id,
            "constants": CONSTANTS,
            "priors": priors_summary,
            "scores": primary_scores,
            "all_query_scores": score_report_scores,
        },
        "query_similarity_matrix": matrix,
        "scenarios": scenario_results,
        "batch_lists": {"seed": seed, "scenarios": scenario_results},
        "budget_ledger": {
            "summary": {
                "batch_total": len(all_batches),
                "batch_accepted": batch_accepted,
                "batch_rejected": batch_rejected,
                "budget_total_all": sum(float(b.get("budget_total") or 0)
                                        for b in all_batches if b["status"] == "ACCEPTED"),
                "budget_consumed_all": round(sum(float(b.get("budget_consumed") or 0)
                                                 for b in all_batches), 6),
            },
            "batches": [
                {
                    "batch_no": b["batch_no"], "scenario_id": b["scenario_id"],
                    "status": b["status"], "reject_code": b.get("reject_code"),
                    "budget_total": b.get("budget_total"),
                    "budget_consumed": b.get("budget_consumed"),
                    "budget_remaining": b.get("budget_remaining"),
                    "exploration_count": b.get("exploration_count"),
                    "exploitation_count": b.get("exploitation_count"),
                    "item_count": b.get("item_count"),
                }
                for b in all_batches
            ],
        },
        "coverage_curve": {"series": coverage_series},
        "exceptions": {
            "summary": {"total": len(all_exceptions), "by_code": by_code},
            "records": all_exceptions,
        },
        "attribution": {
            "all": all_attribution,
            "latest": final_attribution,
            "latest_by_node_history": latest_attribution_by_node(all_attribution),
        },
        "reconciliation": {"checks": reconciliation_checks, "stale_snapshots": stale_rows},
        "baseline_comparison": baseline,
    }

    if write_reports:
        paths = export_all(artifacts, output_dir)
        artifacts["report_paths"] = paths
    return artifacts


def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="运行纤维平台离线投放管线")
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--db", default=None)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--no-reset", action="store_true",
                        help="不删除已有 SQLite，版本号递增（用于旧快照失效演示）")
    parser.add_argument("--no-db", action="store_true")
    parser.add_argument("--no-reports", action="store_true")
    args = parser.parse_args(argv)

    artifacts = run_pipeline(
        data_dir=args.data_dir, output_dir=args.output_dir, db_path=args.db,
        reset_db=not args.no_reset, persist=not args.no_db,
        write_reports=not args.no_reports, seed=args.seed)
    print(f"管线完成：seed={artifacts['seed']} ledger_version={artifacts['ledger_version']}")
    print(f"  抽取真值完全命中：{artifacts['extraction_report']['summary']['truth_exact']}/"
          f"{artifacts['extraction_report']['summary']['total_materials']}")
    print(f"  批次：{artifacts['budget_ledger']['summary']}")
    print(f"  异常码分布：{artifacts['exceptions']['summary']['by_code']}")
    print(f"  末端归因条数：{len(artifacts['attribution']['latest'])}")
    if artifacts.get("report_paths"):
        print("  报告目录：", args.output_dir or DEFAULT_OUTPUT_DIR)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
