"""端到端编排：装载 → 预检 → 兴趣 → 召回 → 约束重排 → 持久化 → 报告。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import AppConfig
from .constraints import RerankResult, rerank_candidates
from .interests import SessionInterest, compute_session_interest
from .loader import build_category_topic_map, load_dataset, preflight_diagnostics
from .models import Dataset
from .recall import RecallResult, recall_session
from . import storage
from .codes import BusinessDiagnostic


@dataclass
class SessionSolve:
    session_id: str
    interest: SessionInterest
    recall: RecallResult
    rerank: RerankResult
    save: storage.SnapshotSaveResult | None = None


@dataclass
class PipelineResult:
    cfg: AppConfig
    dataset: Dataset
    solves: list[SessionSolve]
    report_path: Path

    def session(self, session_id: str) -> SessionSolve | None:
        for solve in self.solves:
            if solve.session_id == session_id:
                return solve
        return None


def solve_session(session_id: str, dataset: Dataset, cfg: AppConfig) -> SessionSolve:
    events = dataset.events_by_session.get(session_id, [])
    interest = compute_session_interest(events, dataset.products, cfg.solver)
    recall = recall_session(interest, dataset, cfg.solver)
    category_topic = build_category_topic_map(dataset)
    rerank = rerank_candidates(recall, dataset, cfg.solver, category_topic)
    return SessionSolve(session_id=session_id, interest=interest, recall=recall, rerank=rerank)


def build_report(cfg: AppConfig, dataset: Dataset, solves: list[SessionSolve]) -> dict[str, Any]:
    topic_names = {
        t["topic_id"]: t.get("name", t["topic_id"])
        for t in cfg.generator.get("topic_layout", [])
    }
    total_events = sum(len(events) for events in dataset.events_by_session.values())
    sessions_report: list[dict[str, Any]] = []
    for solve in solves:
        interest = solve.interest
        recall = solve.recall
        rerank = solve.rerank
        violation_counts: dict[str, int] = {}
        for check in rerank.checks:
            for rule in check.violation_rules:
                violation_counts[rule] = violation_counts.get(rule, 0) + 1
        meta = dataset.session_meta.get(solve.session_id)
        sessions_report.append(
            {
                "session_id": solve.session_id,
                "designer": meta.designer if meta else "",
                "start_time": meta.start_time if meta else "",
                "snapshot": (
                    {
                        "snapshot_id": solve.save.snapshot_id,
                        "version": solve.save.version,
                        "status": solve.save.status,
                        "fingerprint": solve.save.fingerprint,
                    }
                    if solve.save
                    else None
                ),
                "topic_names": topic_names,
                "interest": interest.to_summary(),
                "edges": [edge.to_dict() for edge in recall.edges],
                "top_topics": recall.top_topics,
                "candidates": [candidate.to_record() for candidate in recall.candidates],
                "recommendations": [rec.to_record() for rec in rerank.recommendations],
                "excluded": [item.to_record() for item in rerank.excluded],
                "constraint_violation_counts": violation_counts,
                "slot_usage": rerank.slot_usage,
            }
        )

    return {
        "schema": "store-interest-report/v1",
        "store_id": cfg.store_id,
        "batch_id": cfg.batch_id,
        "seed": cfg.seed,
        "config_hash": cfg.config_hash,
        "data_dir": str(cfg.data_dir),
        "db_path": str(cfg.db_path),
        "solver_params": {
            "click_multiplier": cfg.solver.click_multiplier,
            "top_topics_k": cfg.solver.top_topics_k,
            "recall_top_n": cfg.solver.recall_top_n,
            "eye_level_cm": cfg.solver.eye_level_cm,
            "eye_band_cm": cfg.solver.eye_band_cm,
            "interest_weight": cfg.solver.interest_weight,
            "feasibility_weight": cfg.solver.feasibility_weight,
            "conflict_pairs": cfg.solver.conflict_pairs,
        },
        "load": {
            "products_active": len(dataset.products),
            "positions": len(dataset.positions),
            "events_total": total_events,
            "load_errors": [
                {
                    "code": error.code,
                    "record_type": error.record_type,
                    "record_id": error.record_id,
                    "message": error.message,
                }
                for error in dataset.errors
            ],
        },
        "ground_truth_sessions": list(dataset.ground_truth.get("sessions", {}).keys()),
        "sessions": sessions_report,
    }


def write_report(report: dict[str, Any], cfg: AppConfig) -> Path:
    cfg.report_dir.mkdir(parents=True, exist_ok=True)
    path = cfg.report_dir / f"report_{cfg.batch_id}_{cfg.store_id}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def run_pipeline(cfg: AppConfig, *, persist: bool = True, write_report_file: bool = True) -> PipelineResult:
    dataset = load_dataset(cfg.data_dir, expected_dim=cfg.solver.feature_dim)
    diagnostics = preflight_diagnostics(dataset)
    if diagnostics:
        raise BusinessDiagnostic(diagnostics)

    solves: list[SessionSolve] = []
    if persist:
        conn = storage.connect(cfg.db_path)
        try:
            storage.init_schema(conn)
            storage.save_batch_registry(conn, cfg)
            storage.save_load_errors(conn, cfg, dataset.errors)
            storage.save_ground_truth(conn, cfg, dataset.ground_truth)
            storage.save_catalog(conn, cfg, dataset)
            for sid in dataset.session_ids:
                if not dataset.events_by_session.get(sid):
                    continue
                solve = solve_session(sid, dataset, cfg)
                solve.save = storage.save_snapshot(
                    conn, cfg, solve.interest, solve.recall, solve.rerank
                )
                solves.append(solve)
        finally:
            conn.close()
    else:
        for sid in dataset.session_ids:
            if not dataset.events_by_session.get(sid):
                continue
            solves.append(solve_session(sid, dataset, cfg))

    report = build_report(cfg, dataset, solves)
    report_path = write_report(report, cfg) if write_report_file else cfg.report_dir / "in-memory.json"
    return PipelineResult(cfg=cfg, dataset=dataset, solves=solves, report_path=report_path)
