"""End-to-end offline audit pipeline."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

from .candidates import (
    Candidate,
    ScoringWeights,
    load_candidates,
    merge_evidence_sources,
    score_candidate,
)
from .constraints import evaluate_constraints
from .errors import AuditInputError, ErrorCollector
from .graph import (
    ConflictGroup,
    EdgeKey,
    MergedEdge,
    add_edges,
    load_graph,
)
from .io_utils import (
    ensure_path_list,
    load_json_file,
    write_json,
    write_jsonl,
)
from .model import EmbeddingModel, TrainingConfig, train_model
from .negatives import NegativeSample, build_training_negatives
from .ontology import EntityDef, Ontology


@dataclass
class PipelineConfig:
    ontology_file: str
    triple_files: list[str]
    candidate_files: list[str]
    incremental_triple_files: list[str]
    output_dir: str
    seed: int = 20261201
    dimension: int = 16
    epochs: int = 240
    learning_rate: float = 0.08
    margin: float = 1.0
    regularization: float = 0.0001
    negatives_per_positive: int = 3
    top_k: int = 10
    max_candidates: int = 100
    scoring_weights: ScoringWeights = field(
        default_factory=lambda: ScoringWeights(
            embedding=1.0,
            confidence=0.35,
            source_coverage=0.03,
            negative_penalty=0.08,
        )
    )

    def training_config(self) -> TrainingConfig:
        return TrainingConfig(
            dimension=self.dimension,
            epochs=self.epochs,
            learning_rate=self.learning_rate,
            margin=self.margin,
            regularization=self.regularization,
            seed=self.seed,
            negatives_per_positive=self.negatives_per_positive,
        )

    @classmethod
    def from_file(
        cls,
        path: str | Path,
        *,
        cwd: str | Path | None = None,
        overrides: Mapping[str, Any] | None = None,
    ) -> "PipelineConfig":
        config_path = Path(path).resolve()
        payload = load_json_file(config_path)
        if not isinstance(payload, dict):
            raise AuditInputError("E1013", "配置文件根节点必须是 JSON 对象")
        base = config_path.parent
        working = Path(cwd).resolve() if cwd is not None else Path.cwd().resolve()

        def input_path(value: str) -> str:
            candidate = Path(value)
            if candidate.is_absolute():
                return str(candidate)
            from_config = (base / candidate).resolve()
            if from_config.exists():
                return str(from_config)
            return str((working / candidate).resolve())

        def output_path(value: str) -> str:
            candidate = Path(value)
            if candidate.is_absolute():
                return str(candidate)
            return str((working / candidate).resolve())

        override_values = dict(overrides or {})
        ontology_value = override_values.get("ontology_file", payload.get("ontology_file"))
        if not isinstance(ontology_value, str):
            raise AuditInputError("E1013", "配置缺少 ontology_file")

        triple_files = override_values.get(
            "triple_files", ensure_path_list(payload.get("triple_files"))
        )
        candidate_files = override_values.get(
            "candidate_files", ensure_path_list(payload.get("candidate_files"))
        )
        incremental_files = override_values.get(
            "incremental_triple_files",
            ensure_path_list(payload.get("incremental_triple_files")),
        )
        output_value = override_values.get(
            "output_dir", payload.get("output_dir", "artifacts")
        )

        weights_payload = payload.get("scoring_weights", {})
        if not isinstance(weights_payload, dict):
            raise AuditInputError("E1013", "scoring_weights 必须是对象")
        weights = ScoringWeights(
            embedding=float(weights_payload.get("embedding", 1.0)),
            confidence=float(weights_payload.get("confidence", 0.35)),
            source_coverage=float(weights_payload.get("source_coverage", 0.03)),
            negative_penalty=float(weights_payload.get("negative_penalty", 0.08)),
        )

        def integer(name: str, default: int) -> int:
            value = override_values.get(name, payload.get(name, default))
            if not isinstance(value, int) or isinstance(value, bool):
                raise AuditInputError("E1013", f"配置项 {name} 必须是整数")
            return value

        def number(name: str, default: float) -> float:
            value = override_values.get(name, payload.get(name, default))
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                raise AuditInputError("E1013", f"配置项 {name} 必须是数值")
            return float(value)

        dimension = integer("dimension", 16)
        epochs = integer("epochs", 240)
        negatives = integer("negatives_per_positive", 3)
        top_k = integer("top_k", 10)
        max_candidates = integer("max_candidates", 100)
        seed = integer("seed", 20261201)
        if dimension <= 0 or epochs <= 0 or negatives <= 0:
            raise AuditInputError("E1013", "dimension/epochs/negatives_per_positive 必须为正")
        if top_k <= 0 or max_candidates < 0:
            raise AuditInputError("E1013", "top_k 必须为正，max_candidates 不得为负")

        return cls(
            ontology_file=input_path(ontology_value),
            triple_files=[input_path(item) for item in triple_files],
            candidate_files=[input_path(item) for item in candidate_files],
            incremental_triple_files=[
                input_path(item) for item in incremental_files
            ],
            output_dir=output_path(str(output_value)),
            seed=seed,
            dimension=dimension,
            epochs=epochs,
            learning_rate=number("learning_rate", 0.08),
            margin=number("margin", 1.0),
            regularization=number("regularization", 0.0001),
            negatives_per_positive=negatives,
            top_k=top_k,
            max_candidates=max_candidates,
            scoring_weights=weights,
        )


def _negative_digest(
    negatives: Mapping[EdgeKey, list[NegativeSample]]
) -> str:
    digest = hashlib.sha256()
    for positive in sorted(negatives):
        for sample in negatives[positive]:
            digest.update(
                (
                    f"{sample.positive.display()}|{sample.side}|"
                    f"{sample.key.display()}\n"
                ).encode("utf-8")
            )
    return digest.hexdigest()


def _training_payload(
    *,
    model: EmbeddingModel,
    negatives: Mapping[EdgeKey, list[NegativeSample]],
    snapshot_path: Path,
) -> dict[str, Any]:
    return {
        "positive_count": model.training_stats.get("positive_count", 0),
        "negative_count": model.training_stats.get("negative_count", 0),
        "negative_sample_digest": _negative_digest(negatives),
        "snapshot": str(snapshot_path),
        "model": model.snapshot_summary(),
        "reproducibility": {
            "seed": model.hyperparameters.get("seed"),
            "negative_order": "positive key sorted, per-edge SHA-256 seeded sampling",
            "training_order": "positive key sorted; negative list fixed per positive",
        },
    }


def _relation_ids(ontology: Ontology) -> list[str]:
    return sorted(ontology.relations)


def _entity_ids(entities: Mapping[str, EntityDef]) -> list[str]:
    return sorted(entities)


def _score_all_candidates(
    candidates: Mapping[EdgeKey, Candidate],
    *,
    model: EmbeddingModel,
    edges: Mapping[EdgeKey, MergedEdge],
    entities: Mapping[str, EntityDef],
    ontology: Ontology,
    config: PipelineConfig,
) -> list[tuple[EdgeKey, Candidate, dict[str, Any]]]:
    scored: list[tuple[EdgeKey, Candidate, dict[str, Any]]] = []
    for key in sorted(candidates):
        evaluation = score_candidate(
            candidates[key],
            model=model,
            graph_edges=edges,
            entities=entities,
            ontology=ontology,
            seed=config.seed,
            negative_count=config.negatives_per_positive,
            margin=config.margin,
            weights=config.scoring_weights,
        )
        scored.append((key, candidates[key], evaluation))
    return sorted(
        scored,
        key=lambda item: (
            -float(item[2]["score"]),
            item[0].head,
            item[0].relation,
            item[0].tail,
        ),
    )


def _build_candidate_records(
    ranked: Iterable[tuple[EdgeKey, Candidate, dict[str, Any]]],
    *,
    edges: Mapping[EdgeKey, MergedEdge],
    conflict_groups: list[ConflictGroup],
    ontology: Ontology,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for rank, (key, candidate, evaluation) in enumerate(ranked, start=1):
        violations = evaluate_constraints(
            key,
            edges=edges,
            conflict_groups=conflict_groups,
            ontology=ontology,
        )
        sources = merge_evidence_sources(candidate, edges.get(key))
        decomposition = evaluation["decomposition"]
        positive_total = decomposition["positive_term"]["total"]
        negative_penalty = decomposition["negative_penalty"]
        records.append(
            {
                "rank": rank,
                "final_rank": rank,
                "candidate": key.as_dict(),
                "final_score": evaluation["score"],
                "passed_constraints": not violations,
                "constraint_status": "passed" if not violations else "blocked",
                "violations": violations,
                "violation_constraint_ids": [
                    violation["constraint_id"] for violation in violations
                ],
                "blocking_reasons": [
                    f"{violation['constraint_id']} ({violation['kind']}): "
                    f"头实体={violation['entities']['head']}, "
                    f"关系={violation['entities']['relation']}, "
                    f"尾实体={violation['entities']['tail']}"
                    for violation in violations
                ],
                "constraint_summary": (
                    "通过全部已配置本体约束"
                    if not violations
                    else "; ".join(
                        violation["constraint_id"] for violation in violations
                    )
                ),
                "already_present": key in edges,
                "evidence_complete": bool(sources),
                "source_doc_ids": [source.doc_id for source in sources],
                "sources": [source.to_dict() for source in sources],
                "confidence": max(
                    (source.confidence for source in sources), default=0.0
                ),
                "score_summary": {
                    "positive_term": positive_total,
                    "negative_term_count": len(
                        decomposition["negative_terms"]
                    ),
                    "negative_penalty": negative_penalty,
                    "final_score": evaluation["score"],
                },
                "score_decomposition": decomposition,
            }
        )
    return records


def _candidate_stats(records: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(records)
    passed = sum(1 for record in records if record["passed_constraints"])
    by_kind: dict[str, int] = {}
    for record in records:
        for violation in record["violations"]:
            by_kind[violation["kind"]] = by_kind.get(violation["kind"], 0) + 1
    return {
        "ranked_count": total,
        "passed_count": passed,
        "blocked_count": total - passed,
        "evidence_complete_count": sum(
            1 for record in records if record["evidence_complete"]
        ),
        "evidence_pending_count": sum(
            1 for record in records if not record["evidence_complete"]
        ),
        "violations_by_kind": dict(sorted(by_kind.items())),
    }


def _graph_payload(
    edges: Mapping[EdgeKey, MergedEdge],
    entities: Mapping[str, EntityDef],
    conflict_groups: list[ConflictGroup],
) -> dict[str, Any]:
    source_docs = sorted(
        {
            doc_id
            for edge in edges.values()
            for doc_id in edge.sources
        }
    )
    return {
        "entity_count": len(entities),
        "edge_count": len(edges),
        "source_doc_count": len(source_docs),
        "source_doc_ids": source_docs,
        "edges": [edges[key].to_dict() for key in sorted(edges)],
        "conflict_groups": [group.to_dict() for group in conflict_groups],
    }


def _constraint_ids(record: Mapping[str, Any]) -> list[str]:
    return list(record["violation_constraint_ids"])


def _compare_incremental(
    incremental_records: list[dict[str, Any]],
    full_records_projected: list[dict[str, Any]],
) -> dict[str, Any]:
    incremental_by_key = {
        tuple(sorted(record["candidate"].items())): record
        for record in incremental_records
    }
    full_by_key = {
        tuple(sorted(record["candidate"].items())): record
        for record in full_records_projected
    }
    all_keys = sorted(set(incremental_by_key).union(full_by_key))
    differences: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []

    for key in all_keys:
        incremental = incremental_by_key.get(key)
        full = full_by_key.get(key)
        candidate = dict(key)
        if incremental is None:
            differences.append(
                {
                    "candidate": candidate,
                    "reason": "missing_in_incremental",
                    "detail": "全量重建中存在，增量邻域结果缺失",
                }
            )
            continue
        if full is None:
            differences.append(
                {
                    "candidate": candidate,
                    "reason": "missing_in_full_rebuild",
                    "detail": "增量邻域中存在，全量重建结果缺失",
                }
            )
            continue

        same_order = incremental["rank"] == full["rank"]
        same_score = abs(
            float(incremental["final_score"]) - float(full["final_score"])
        ) <= 1e-12
        same_constraints = (
            incremental["passed_constraints"] == full["passed_constraints"]
            and _constraint_ids(incremental) == _constraint_ids(full)
        )
        same_evidence = incremental["source_doc_ids"] == full["source_doc_ids"]
        if not same_order:
            differences.append(
                {
                    "candidate": candidate,
                    "reason": "order_mismatch",
                    "detail": {
                        "incremental_rank": incremental["rank"],
                        "full_rebuild_rank": full["rank"],
                    },
                }
            )
        if not same_score:
            differences.append(
                {
                    "candidate": candidate,
                    "reason": "score_mismatch",
                    "detail": {
                        "incremental_score": incremental["final_score"],
                        "full_rebuild_score": full["final_score"],
                    },
                }
            )
        if not same_constraints:
            differences.append(
                {
                    "candidate": candidate,
                    "reason": "constraint_conclusion_mismatch",
                    "detail": {
                        "incremental_passed": incremental["passed_constraints"],
                        "full_rebuild_passed": full["passed_constraints"],
                        "incremental_constraints": _constraint_ids(incremental),
                        "full_rebuild_constraints": _constraint_ids(full),
                    },
                }
            )
        if not same_evidence:
            differences.append(
                {
                    "candidate": candidate,
                    "reason": "evidence_mismatch",
                    "detail": {
                        "incremental_sources": incremental["source_doc_ids"],
                        "full_rebuild_sources": full["source_doc_ids"],
                    },
                }
            )
        rows.append(
            {
                "candidate": candidate,
                "incremental_rank": incremental["rank"],
                "full_rebuild_rank": full["rank"],
                "same_order": same_order,
                "same_score": same_score,
                "same_constraint_conclusion": same_constraints,
                "same_evidence": same_evidence,
            }
        )

    missing_any = any(
        difference["reason"]
        in {"missing_in_incremental", "missing_in_full_rebuild"}
        for difference in differences
    )
    return {
        "consistent": not differences,
        "order_consistent": not missing_any
        and all(row["same_order"] for row in rows),
        "score_consistent": not missing_any
        and all(row["same_score"] for row in rows),
        "constraint_consistent": not missing_any
        and all(row["same_constraint_conclusion"] for row in rows),
        "evidence_consistent": not missing_any
        and all(row["same_evidence"] for row in rows),
        "difference_count": len(differences),
        "differences": differences,
        "reason_catalog": {
            "order_mismatch": "邻域排序位次不一致",
            "score_mismatch": "候选最终分数不一致",
            "constraint_conclusion_mismatch": "约束通过结论或违反标识不一致",
            "evidence_mismatch": "回溯来源文档集合不一致",
            "missing_in_incremental": "增量结果缺少全量重建中的候选",
            "missing_in_full_rebuild": "全量重建投影缺少增量结果中的候选",
        },
        "rows": rows,
    }


class AuditPipeline:
    def __init__(self, config: PipelineConfig) -> None:
        self.config = config

    def run(self) -> dict[str, Any]:
        ontology_path = Path(self.config.ontology_file)
        try:
            ontology_payload = load_json_file(ontology_path)
        except (OSError, json.JSONDecodeError, UnicodeError) as exc:
            raise AuditInputError(
                "E1011", f"无法读取本体文件 {ontology_path}: {exc}"
            ) from exc
        ontology = Ontology.from_dict(ontology_payload)

        output_dir = Path(self.config.output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        errors = ErrorCollector()

        edges, entities, conflict_groups = load_graph(
            self.config.triple_files, ontology, errors
        )
        candidates = load_candidates(
            self.config.candidate_files,
            ontology=ontology,
            entities=entities,
            errors=errors,
        )

        base_model, base_negatives, base_training = self._train_snapshot(
            edges=edges,
            entities=entities,
            ontology=ontology,
            snapshot_path=output_dir / "embedding_snapshot.npz",
        )
        write_jsonl(
            output_dir / "negative_samples.jsonl",
            (
                sample.to_dict()
                for positive in sorted(base_negatives)
                for sample in base_negatives[positive]
            ),
        )

        all_scored = _score_all_candidates(
            candidates,
            model=base_model,
            edges=edges,
            entities=entities,
            ontology=ontology,
            config=self.config,
        )
        capped_scored = (
            all_scored[: self.config.max_candidates]
            if self.config.max_candidates >= 0
            else all_scored
        )
        all_records = _build_candidate_records(
            capped_scored,
            edges=edges,
            conflict_groups=conflict_groups,
            ontology=ontology,
        )
        top_records = all_records[: self.config.top_k]

        review_list = [
            record for record in all_records if record["evidence_complete"]
        ]
        evidence_pending = [
            record for record in all_records if not record["evidence_complete"]
        ]

        incremental_payload = self._run_incremental(
            base_edges=edges,
            base_entities=entities,
            ontology=ontology,
            errors=errors,
        )

        report: dict[str, Any] = {
            "schema_version": "1.0",
            "ontology": {
                "name": ontology.name,
                "version": ontology.version,
                "entity_types": sorted(ontology.entity_types),
                "relation_count": len(ontology.relations),
                "file": str(ontology_path),
            },
            "input": {
                "triple_files": self.config.triple_files,
                "candidate_files": self.config.candidate_files,
                "incremental_triple_files": self.config.incremental_triple_files,
            },
            "configuration": {
                "seed": self.config.seed,
                "dimension": self.config.dimension,
                "epochs": self.config.epochs,
                "learning_rate": self.config.learning_rate,
                "margin": self.config.margin,
                "regularization": self.config.regularization,
                "negatives_per_positive": self.config.negatives_per_positive,
                "top_k": self.config.top_k,
                "max_candidates": self.config.max_candidates,
                "scoring_weights": {
                    "embedding": self.config.scoring_weights.embedding,
                    "confidence": self.config.scoring_weights.confidence,
                    "source_coverage": self.config.scoring_weights.source_coverage,
                    "negative_penalty": self.config.scoring_weights.negative_penalty,
                },
            },
            "graph": _graph_payload(edges, entities, conflict_groups),
            "training": base_training,
            "candidates": {
                "valid_unique_count": len(candidates),
                "ranked_count": len(all_records),
                "max_candidates_applied": len(all_scored) > len(all_records),
                "ranking_rule": "score desc, then head/relation/tail lexicographic asc",
                "stats": _candidate_stats(all_records),
                "top_k": top_records,
                "review_list": review_list,
                "evidence_pending": evidence_pending,
            },
            "errors": errors.to_dict(),
            "incremental": incremental_payload,
        }

        artifacts = {
            "run_report": output_dir / "run_report.json",
            "review_list": output_dir / "review_list.json",
            "top_candidates": output_dir / "top_candidates.json",
            "evidence_pending": output_dir / "evidence_pending.json",
            "error_summary": output_dir / "error_summary.json",
            "graph_summary": output_dir / "graph_summary.json",
            "embedding_snapshot": output_dir / "embedding_snapshot.npz",
            "negative_samples": output_dir / "negative_samples.jsonl",
        }
        if incremental_payload.get("enabled"):
            artifacts["incremental_report"] = output_dir / "incremental_report.json"
            artifacts["incremental_embedding_snapshot"] = (
                output_dir / "embedding_snapshot_incremental.npz"
            )
        report["artifacts"] = {
            name: str(path) for name, path in sorted(artifacts.items())
        }

        write_json(artifacts["run_report"], report)
        write_json(
            artifacts["review_list"],
            {
                "review_list": review_list,
                "evidence_pending": evidence_pending,
            },
        )
        write_json(artifacts["top_candidates"], top_records)
        write_json(artifacts["evidence_pending"], evidence_pending)
        write_json(artifacts["error_summary"], report["errors"])
        write_json(
            artifacts["graph_summary"],
            {
                "graph": report["graph"],
                "training": report["training"],
            },
        )
        if incremental_payload.get("enabled"):
            write_json(artifacts["incremental_report"], incremental_payload)
        return report

    def _train_snapshot(
        self,
        *,
        edges: Mapping[EdgeKey, MergedEdge],
        entities: Mapping[str, EntityDef],
        ontology: Ontology,
        snapshot_path: Path,
    ) -> tuple[EmbeddingModel, dict[EdgeKey, list[NegativeSample]], dict[str, Any]]:
        positives = sorted(edges)
        negatives = build_training_negatives(
            positives,
            edges=edges,
            entities=entities,
            ontology=ontology,
            count=self.config.negatives_per_positive,
            seed=self.config.seed,
        )
        model = train_model(
            positives,
            negatives,
            entity_ids=_entity_ids(entities),
            relation_ids=_relation_ids(ontology),
            config=self.config.training_config(),
        )
        model.save(snapshot_path)
        return model, negatives, _training_payload(
            model=model,
            negatives=negatives,
            snapshot_path=snapshot_path,
        )

    def _run_incremental(
        self,
        *,
        base_edges: Mapping[EdgeKey, MergedEdge],
        base_entities: Mapping[str, EntityDef],
        ontology: Ontology,
        errors: ErrorCollector,
    ) -> dict[str, Any]:
        if not self.config.incremental_triple_files:
            return {"enabled": False, "reason": "未配置增量三元组文件"}

        incremental_errors = ErrorCollector()
        merged_edges, merged_entities, merged_conflicts, affected, new_edge_count = add_edges(
            dict(base_edges),
            base_entities,
            self.config.incremental_triple_files,
            ontology,
            incremental_errors,
        )
        merged_candidates = load_candidates(
            self.config.candidate_files,
            ontology=ontology,
            entities=merged_entities,
            errors=incremental_errors,
        )
        errors.extend(incremental_errors.items)

        output_dir = Path(self.config.output_dir)
        merged_model, merged_negatives, merged_training = self._train_snapshot(
            edges=merged_edges,
            entities=merged_entities,
            ontology=ontology,
            snapshot_path=output_dir / "embedding_snapshot_incremental.npz",
        )

        full_scored = _score_all_candidates(
            merged_candidates,
            model=merged_model,
            edges=merged_edges,
            entities=merged_entities,
            ontology=ontology,
            config=self.config,
        )
        full_records = _build_candidate_records(
            full_scored,
            edges=merged_edges,
            conflict_groups=merged_conflicts,
            ontology=ontology,
        )

        affected_candidates = {
            key: candidate
            for key, candidate in merged_candidates.items()
            if key.head in affected or key.tail in affected
        }
        incremental_scored = _score_all_candidates(
            affected_candidates,
            model=merged_model,
            edges=merged_edges,
            entities=merged_entities,
            ontology=ontology,
            config=self.config,
        )
        incremental_records = _build_candidate_records(
            incremental_scored,
            edges=merged_edges,
            conflict_groups=merged_conflicts,
            ontology=ontology,
        )

        affected_keys = {
            tuple(sorted(record["candidate"].items())) for record in incremental_records
        }
        full_projection = [
            record
            for record in full_records
            if tuple(sorted(record["candidate"].items())) in affected_keys
        ]
        for rank, record in enumerate(full_projection, start=1):
            record = dict(record)
            record["global_rank"] = record["rank"]
            record["rank"] = rank
            record["final_rank"] = rank
            full_projection[rank - 1] = record

        comparison = _compare_incremental(incremental_records, full_projection)
        return {
            "enabled": True,
            "new_triple_count": new_edge_count,
            "affected_entities": sorted(affected),
            "affected_entities_rule": "new triple head/tail endpoints (direct neighborhood)",
            "affected_candidate_count": len(incremental_records),
            "incremental_ranking_scope": "affected neighborhood only",
            "full_rebuild_ranking_scope": "all unique candidates on merged graph",
            "training": merged_training,
            "negative_sample_digest": _negative_digest(merged_negatives),
            "incremental_results": incremental_records,
            "full_rebuild_all": full_records,
            "full_rebuild_affected": full_projection,
            "full_rebuild_total_candidate_count": len(full_records),
            "comparison": comparison,
            "errors": incremental_errors.to_dict(),
        }
