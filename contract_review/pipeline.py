from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .config import ReviewConfig, load_config
from .conflicts import detect_conflicts
from .evaluation import evaluate_annotations
from .graph import persist_graph
from .normalization import normalize_date
from .parser import parse_contracts
from .relations import RelationExtractor
from .resolution import (
    annotate_clause_statuses,
    apply_effective_intervals,
    resolve_versions,
)
from .snapshot import SnapshotStore, build_snapshot, contract_fingerprint


OUTPUT_SCHEMA_VERSION = "1.0"

_TOPIC_ALIASES = {
    "rent": {"rent", "rent_adjustment", "租金", "租金调整"},
    "termination": {"termination", "终止", "终止条件", "解除", "违约"},
    "lease_term": {"lease_term", "租赁期限", "租期"},
    "deposit": {"deposit", "保证金", "押金"},
    "payment": {"payment", "付款", "支付"},
    "property": {"property", "租赁标的", "物业"},
    "unclassified": {"unclassified", "未分类"},
}


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, sort_keys=True, indent=2)
        handle.write("\n")
    temporary.replace(path)


def resolve_topics(raw_topics: list[str], config: ReviewConfig) -> tuple[list[str], list[str]]:
    if not raw_topics:
        raw_topics = ["all"]
    values: list[str] = []
    for raw in raw_topics:
        for part in raw.replace("，", ",").split(","):
            if part.strip():
                values.append(part.strip())
    if any(value.lower() in {"all", "*", "全部"} for value in values):
        topics = sorted(
            {
                clause_type.topic
                for clause_type in config.clause_types
                if clause_type.topic
            }
        )
        return topics, []

    lookup: dict[str, str] = {}
    for topic, aliases in _TOPIC_ALIASES.items():
        for alias in aliases:
            lookup[alias.lower()] = topic
    for clause_type in config.clause_types:
        lookup[clause_type.type_id.lower()] = clause_type.topic
        lookup[clause_type.label.lower()] = clause_type.topic
        lookup[clause_type.topic.lower()] = clause_type.topic

    topics: set[str] = set()
    warnings: list[str] = []
    for value in values:
        normalized = lookup.get(value.lower())
        if normalized is None:
            warnings.append(f"未知查询主题: {value}，将按原值检索")
            normalized = value
        topics.add(normalized)
    return sorted(topics), warnings


def _default_as_of(documents: list[Any]) -> str:
    dates = [
        document.effective_date or document.signing_date
        for document in documents
        if document.effective_date or document.signing_date
    ]
    return max(dates) if dates else "9999-12-31"


def _load_annotations(
    annotations_path: Path | None,
) -> tuple[dict[str, Any] | None, str | None]:
    if annotations_path is None or not annotations_path.is_file():
        return None, "未找到人工标注文件"
    try:
        with annotations_path.open("r", encoding="utf-8") as handle:
            value = json.load(handle)
        if not isinstance(value, dict):
            return None, "人工标注文件根节点必须是 JSON 对象"
        return value, None
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"人工标注文件无法读取: {exc}"


def _graph_query_preview(
    topics: list[str], as_of: str, clauses: list[Any], resolutions: dict[str, Any]
) -> dict[str, Any]:
    result: dict[str, list[dict[str, Any]]] = {}
    for topic in topics:
        active = [
            clause
            for clause in clauses
            if clause.topic == topic
            and clause.effective_start is not None
            and clause.effective_start <= as_of
            and (clause.effective_end is None or as_of < clause.effective_end)
        ]
        resolution = resolutions.get(topic)
        result[topic] = {
            "active_clause_ids": sorted(clause.clause_id for clause in active),
            "current_clause_ids": sorted(resolution.current_clause_ids) if resolution else [],
            "status": resolution.status if resolution else "none",
        }
    return {"as_of": as_of, "topics": result}


class ReviewPipeline:
    def __init__(
        self,
        contract_dir: Path,
        topics: list[str] | None = None,
        as_of: str | None = None,
        db_path: Path | None = None,
        snapshot_dir: Path | None = None,
        annotations_path: Path | None = None,
    ) -> None:
        self.contract_dir = contract_dir.resolve()
        self.requested_topics = topics or ["all"]
        self.requested_as_of = as_of
        self.db_path = db_path or self.contract_dir / "contract_graph.sqlite3"
        self.snapshot_dir = snapshot_dir or self.contract_dir / "snapshots"
        self.annotations_path = annotations_path

    def run(self, output_path: Path) -> dict[str, Any]:
        if not self.contract_dir.is_dir():
            raise ValueError(f"合同目录不存在: {self.contract_dir}")
        config = load_config(self.contract_dir)
        documents, clauses, parse_warnings = parse_contracts(self.contract_dir, config)
        if not documents:
            raise ValueError("没有可审阅的合同文档")
        if not clauses:
            raise ValueError("合同中未识别到任何条款标题; 请检查“第X条”格式")

        topics, topic_warnings = resolve_topics(self.requested_topics, config)
        fingerprint = contract_fingerprint(documents)
        relation_extractor = RelationExtractor(documents, clauses, config)
        confirmed_relations, review_relations = relation_extractor.extract()
        interval_warnings = apply_effective_intervals(
            documents, clauses, confirmed_relations
        )
        if self.requested_as_of:
            as_of = normalize_date(self.requested_as_of)
            if as_of is None:
                raise ValueError(f"无法解析查询时点: {self.requested_as_of}")
        else:
            as_of = _default_as_of(documents)

        resolutions = resolve_versions(documents, clauses, confirmed_relations, as_of)
        annotate_clause_statuses(clauses, resolutions, as_of)
        conflicts = detect_conflicts(
            documents, clauses, confirmed_relations, resolutions, as_of
        )
        selected_conflicts = [
            conflict for conflict in conflicts if conflict["topic"] in topics
        ]

        annotation_path = self.annotations_path or config.annotations_path
        annotations, annotation_error = _load_annotations(annotation_path)
        if annotations is None:
            evaluation: dict[str, Any] = {
                "available": False,
                "reason": annotation_error,
            }
        else:
            type_aliases: dict[str, str] = {}
            for clause_type in config.clause_types:
                type_aliases[clause_type.type_id] = clause_type.type_id
                type_aliases[clause_type.label] = clause_type.type_id
            evaluation = evaluate_annotations(
                annotations,
                documents,
                clauses,
                confirmed_relations,
                type_aliases=type_aliases,
                relation_aliases=config.relation_aliases,
            )

        snapshot = build_snapshot(
            fingerprint=fingerprint,
            as_of=as_of,
            clauses=clauses,
            confirmed_relations=confirmed_relations,
            conflicts=conflicts,
            resolutions=resolutions,
        )
        snapshot_store = SnapshotStore(self.snapshot_dir)
        snapshot_result = snapshot_store.capture(snapshot)

        persist_graph(
            db_path=self.db_path,
            contract_fingerprint=fingerprint,
            documents=documents,
            clauses=clauses,
            confirmed_relations=confirmed_relations,
            review_relations=review_relations,
            conflicts=conflicts,
            snapshot=snapshot,
        )

        warnings: list[str] = []
        warnings.extend(config.warnings)
        warnings.extend(parse_warnings)
        warnings.extend(topic_warnings)
        warnings.extend(interval_warnings)
        if annotation_path and annotation_error:
            warnings.append(annotation_error)

        selected_clause_ids = {
            clause.clause_id for clause in clauses if clause.topic in topics
        }
        selected_relation_ids = {
            relation.relation_id
            for relation in confirmed_relations
            if relation.source_clause_id in selected_clause_ids
            or relation.target_clause_id in selected_clause_ids
        }
        selected_resolutions = {
            topic: resolution
            for topic, resolution in resolutions.items()
            if topic in topics
        }
        annotations_relative = (
            annotation_path.relative_to(self.contract_dir).as_posix()
            if annotation_path and annotation_path.is_relative_to(self.contract_dir)
            else (str(annotation_path) if annotation_path else None)
        )
        output = {
            "schema_version": OUTPUT_SCHEMA_VERSION,
            "input": {
                "contract_dir": str(self.contract_dir),
                "topics": topics,
                "as_of": as_of,
                "contract_fingerprint": fingerprint,
            },
            "documents": [document.to_dict() for document in documents],
            "clauses": [clause.to_dict() for clause in clauses],
            "selected_clause_ids": sorted(selected_clause_ids),
            "relations": [
                relation.to_dict()
                for relation in confirmed_relations
                if relation.relation_id in selected_relation_ids
            ],
            "relation_reviews": [
                relation.to_dict()
                for relation in review_relations
                if relation.source_clause_id in selected_clause_ids
                or relation.target_clause_id in selected_clause_ids
            ],
            "version_resolution": {
                "as_of": as_of,
                "topics": {
                    topic: resolution.to_dict()
                    for topic, resolution in selected_resolutions.items()
                },
            },
            "conflicts": selected_conflicts,
            "evaluation": {
                "annotation_file": annotations_relative,
                **evaluation,
            },
            "graph": {
                "database": str(self.db_path),
                "node_count": len(clauses),
                "edge_count": len(confirmed_relations),
                "query_preview": _graph_query_preview(
                    topics, as_of, clauses, resolutions
                ),
            },
            "snapshot": snapshot,
            "snapshot_path": snapshot_result["path"],
            "snapshot_comparison": snapshot_result["comparison"],
            "warnings": warnings,
        }
        _write_json(output_path, output)
        return output


def run_review(
    contract_dir: Path,
    output_path: Path,
    topics: list[str] | None = None,
    as_of: str | None = None,
    db_path: Path | None = None,
    snapshot_dir: Path | None = None,
    annotations_path: Path | None = None,
) -> dict[str, Any]:
    pipeline = ReviewPipeline(
        contract_dir=contract_dir,
        topics=topics,
        as_of=as_of,
        db_path=db_path,
        snapshot_dir=snapshot_dir,
        annotations_path=annotations_path,
    )
    return pipeline.run(output_path)
