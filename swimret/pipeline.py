"""端到端编排：生成/装载 -> 解析 -> 分量 -> 权重 -> 排序 -> 指标 -> 落盘。"""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
from typing import Any, Optional

from . import BOOTSTRAP_REPEATS, DEFAULT_SEED, DEFAULT_TOP_K
from .components import compute_components
from .generator import load_dataset, write_dataset
from .metrics import build_low_confidence_entry, compute_query_metrics, summarize_metrics
from .normalize import FieldLoadError, normalize_document
from .queryparse import parse_queries_document
from .ranking import build_ranking_account
from .storage import persist_accounts
from .weights import WeightError, compute_weights

ARTIFACT_NAMES = [
    "normalization_report.json",
    "query_parses.json",
    "components.json",
    "weights.json",
    "rankings.json",
    "metrics.json",
]


def write_json(path: str | Path, obj: Any) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
                    encoding="utf-8")
    return path


def sha256_file(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def compute_run_id(data_dir: Path, params: dict[str, Any]) -> str:
    digest = hashlib.sha256()
    for name in ("swim_clips.json", "swim_queries.json", "ground_truth.json"):
        digest.update((data_dir / name).read_bytes())
    digest.update(json.dumps(params, sort_keys=True, ensure_ascii=False).encode("utf-8"))
    return digest.hexdigest()[:16]


def run_pipeline(
    data_dir: str | Path = "data",
    out_dir: str | Path = "output",
    seed: int = DEFAULT_SEED,
    top_k: Any = DEFAULT_TOP_K,
    bootstrap_repeats: int = BOOTSTRAP_REPEATS,
    force_generate: bool = False,
    db_name: str = "swim_retrieval.sqlite3",
) -> dict[str, Any]:
    data_path = Path(data_dir)
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    by_query_dir = out_path / "by_query"
    by_query_dir.mkdir(parents=True, exist_ok=True)

    data_files_present = all((data_path / name).exists() for name in
                             ("swim_clips.json", "swim_queries.json", "ground_truth.json"))
    if force_generate or not data_files_present:
        write_dataset(data_path, seed=seed, force=force_generate)

    clips_doc, queries_doc, _truth_doc = load_dataset(data_path)
    params = {"seed": seed, "top_k_requested": top_k, "bootstrap_repeats": bootstrap_repeats,
              "generator_version": clips_doc.get("generator_version")}
    run_id = compute_run_id(data_path, params)
    input_hashes = {name: sha256_file(data_path / name) for name in
                    ("swim_clips.json", "swim_queries.json", "ground_truth.json")}

    # 1) 装载与归一
    report = normalize_document(clips_doc, source_name="swim_clips.json")
    write_json(out_path / "normalization_report.json", report)
    if report["errors"]:
        raise FieldLoadError(report)
    records = report["records"]

    # 2) 查询解析
    parses = parse_queries_document(queries_doc)
    write_json(out_path / "query_parses.json",
               {"run_id": run_id, "query_count": len(parses), "queries": parses})

    components_doc: dict[str, Any] = {"run_id": run_id, "seed": seed, "queries": {}}
    weights_doc: dict[str, Any] = {"run_id": run_id, "queries": {}}
    rankings_doc: dict[str, Any] = {"run_id": run_id, "top_k_requested": top_k, "queries": {}}
    per_query_metrics: list[dict[str, Any]] = []
    low_confidence_list: list[dict[str, Any]] = []
    query_accounts: list[dict[str, Any]] = []

    for entry, parsed in zip(queries_doc["queries"], parses):
        qid = entry["query_id"]
        base_account = {
            "run_id": run_id,
            "query_id": qid,
            "raw_text": entry.get("raw_text", ""),
            "kind": entry.get("kind", "labeled"),
            "query_entry": entry,
            "parse": parsed,
        }

        if parsed["status"] == "E_QUERY":
            account = {**base_account, "status": "E_QUERY", "components": None,
                       "weights": None, "ranking": None, "metrics": None,
                       "low_confidence": None, "error": parsed.get("error")}
            query_accounts.append(account)
            per_query_metrics.append({
                "query_id": qid, "raw_text": account["raw_text"], "kind": account["kind"],
                "evaluated": False, "status": "E_QUERY", "metrics": None,
                "low_confidence": False, "low_confidence_detail": None,
                "error": parsed.get("error"),
            })
            write_json(by_query_dir / f"{qid}.json", account)
            continue

        # 3) 逐字段分量
        bundle = compute_components(records, parsed, seed=seed,
                                    bootstrap_repeats=bootstrap_repeats)
        components_doc["queries"][qid] = bundle

        # 4) 覆盖度 + 稳定性权重
        try:
            weight_account = compute_weights(bundle)
        except WeightError as weight_error:
            account = {**base_account, "status": "E_WEIGHT", "components": bundle,
                       "weights": None, "ranking": None, "metrics": None,
                       "low_confidence": None, "error": weight_error.envelope()["error"]}
            query_accounts.append(account)
            weights_doc["queries"][qid] = {"status": "E_WEIGHT", "error": account["error"]}
            per_query_metrics.append({
                "query_id": qid, "raw_text": account["raw_text"], "kind": account["kind"],
                "evaluated": False, "status": "E_WEIGHT", "metrics": None,
                "low_confidence": False, "low_confidence_detail": None,
                "error": account["error"],
            })
            write_json(by_query_dir / f"{qid}.json", account)
            continue
        weights_doc["queries"][qid] = weight_account

        # 5) 融合排序 + Top-k + 驱动归因
        ranking_account = build_ranking_account(parsed, bundle, weight_account, top_k)
        rankings_doc["queries"][qid] = ranking_account

        # 6) 指标与低置信清单（仅有标注的查询）
        labels = entry.get("labels")
        metrics = None
        low_conf = None
        if labels:
            order = [row["clip_id"] for row in ranking_account["ranking"]]
            k_eff = ranking_account["top_k_policy"]["effective"]
            metrics = compute_query_metrics(labels, order, k_eff)
            clip_by_id = {item["clip_id"]: item for item in bundle["clip_components"]}
            low_conf = build_low_confidence_entry(
                qid, account_raw_text(parsed), labels, order, clip_by_id,
                weight_account["weights"], k_eff)
            if low_conf:
                low_confidence_list.append(low_conf)

        metric_row = {
            "query_id": qid,
            "raw_text": parsed.get("raw_text", ""),
            "kind": entry.get("kind", "labeled"),
            "evaluated": bool(labels),
            "status": "ok",
            "top_k_effective": ranking_account["top_k_policy"]["effective"],
            "metrics": metrics,
            "low_confidence": bool(low_conf),
            "low_confidence_detail": low_conf,
        }
        per_query_metrics.append(metric_row)

        account = {
            **base_account,
            "status": "ok",
            "components": bundle,
            "weights": weight_account,
            "ranking": ranking_account,
            "metrics": metrics,
            "low_confidence": low_conf,
        }
        query_accounts.append(account)
        write_json(by_query_dir / f"{qid}.json", account)

    metrics_doc = {
        "run_id": run_id,
        "metric_definitions": {
            "relevance_threshold": 1,
            "grade_scale": "0 不相关 / 1 弱相关 / 2 部分相关 / 3 完全命中",
            "metrics": ["precision_at_k", "recall_at_k", "hit_at_k", "mrr", "ndcg_at_k", "ap_at_k"],
            "low_confidence_rule": ("Top1 人工等级较全候选最佳等级低 >=2 级，或 Top-k 无 grade>=1 命中"),
            "low_confidence_grade_gap": 2,
        },
        "per_query": per_query_metrics,
        "summary": summarize_metrics(per_query_metrics),
        "low_confidence_queries": low_confidence_list,
    }

    write_json(out_path / "components.json", components_doc)
    write_json(out_path / "weights.json", weights_doc)
    write_json(out_path / "rankings.json", rankings_doc)
    write_json(out_path / "metrics.json", metrics_doc)

    artifact_hashes = {name: sha256_file(out_path / name) for name in ARTIFACT_NAMES}
    run_account = {
        "run_id": run_id,
        "seed": seed,
        "params": params,
        "input_hashes": input_hashes,
        "artifact_hashes": artifact_hashes,
        "counts": {
            "clips": report["clip_count"],
            "accepted_clips": report["accepted_count"],
            "field_errors": report["error_count"],
            "queries": len(queries_doc["queries"]),
            "scored_queries": sum(1 for a in query_accounts if a["status"] == "ok"),
            "e_query": sum(1 for a in query_accounts if a["status"] == "E_QUERY"),
            "e_weight": sum(1 for a in query_accounts if a["status"] == "E_WEIGHT"),
            "labeled_queries": sum(1 for e in queries_doc["queries"] if e.get("labels")),
            "low_confidence_queries": len(low_confidence_list),
        },
        "artifacts": ARTIFACT_NAMES + [f"by_query/{qid}.json" for qid in
                                       [e["query_id"] for e in queries_doc["queries"]]],
        "database": db_name,
    }
    write_json(out_path / "run_account.json", run_account)
    run_account["artifact_hashes"] = {**artifact_hashes,
                                       "run_account.json": sha256_file(out_path / "run_account.json")}

    account_for_db = {
        "run_id": run_id,
        "seed": seed,
        "params": params,
        "input_hashes": input_hashes,
        "artifact_hashes": run_account["artifact_hashes"],
        "normalization": report,
        "raw_clips": clips_doc.get("clips", []),
        "query_accounts": query_accounts,
        "metrics_doc": metrics_doc,
        "run_account": run_account,
    }
    db_path = out_path / db_name
    persist_accounts(db_path, account_for_db)
    return account_for_db


def account_raw_text(parsed: dict[str, Any]) -> str:
    return parsed.get("raw_text", "")
