from __future__ import annotations

from collections import defaultdict
from typing import Any

import numpy as np

from .errors import BusinessError
from .vectorstore import VectorStore


class AssociationQueryService:
    """Query fragment-to-defect associations and reverse category retrieval."""

    def __init__(self, store: VectorStore) -> None:
        self.store = store
        self.category_info: dict[str, dict[str, str]] = {}
        for record in store.defect_records:
            self.category_info[record["defect_code"]] = {
                "code": record["defect_code"],
                "name": record["defect_category"],
            }
        for segment in store.train_segments + store.validation_segments:
            self.category_info.setdefault(
                segment["category_code"],
                {"code": segment["category_code"], "name": segment["defect_category"]},
            )
        self.record_by_id = {record["defect_record_id"]: record for record in store.defect_records}

    def _resolve_segment(self, segment_id: str) -> tuple[np.ndarray, str, int, dict[str, Any]]:
        if segment_id in self.store.train_id_to_row:
            row = self.store.train_id_to_row[segment_id]
            return self.store.embedding_train[row], "train_reference", row, self.store.train_segments[row]
        if segment_id in self.store.validation_id_to_row:
            row = self.store.validation_id_to_row[segment_id]
            return self.store.embedding_validation[row], "validation_query", row, self.store.validation_segments[row]
        raise BusinessError(
            "E_QUERY_SEGMENT_NOT_FOUND",
            f"向量库中找不到片段编号: {segment_id}",
            6,
        )

    def query_segment(self, segment_id: str, top_k: int | None = None) -> dict[str, Any]:
        query_embedding, role, row, query_segment = self._resolve_segment(segment_id)
        parameters = self.store.query_parameters
        k = int(top_k or parameters.get("support_top_k", 10))
        vote_power = float(parameters.get("vote_power", 4.0))

        similarities = self.store.embedding_train @ query_embedding
        ranking_similarities = similarities.copy()
        excluded_self = False
        if role == "train_reference":
            ranking_similarities[row] = -np.inf
            excluded_self = True

        k = min(k, len(self.store.train_segments))
        top_rows = np.argsort(-ranking_similarities, kind="stable")[:k]

        category_scores: dict[str, float] = defaultdict(float)
        record_scores: dict[str, float] = {
            record_id: 0.0 for record_id in self.record_by_id
        }
        supports: list[dict[str, Any]] = []
        support_ids: list[str] = []

        for neighbor_rank, neighbor_row in enumerate(top_rows, start=1):
            neighbor = self.store.train_segments[int(neighbor_row)]
            similarity = float(similarities[int(neighbor_row)])
            vote_weight = float(max(similarity, 0.0) ** vote_power)
            category_code = neighbor["category_code"]
            category_scores[category_code] += vote_weight
            linked_record = neighbor.get("defect_record_id")
            if linked_record and linked_record in record_scores:
                record_scores[linked_record] += vote_weight

            supports.append(
                {
                    "rank": neighbor_rank,
                    "segment_id": neighbor["segment_id"],
                    "kiln_id": neighbor["kiln_id"],
                    "window_index": neighbor["window_index"],
                    "start_minute": neighbor["start_minute"],
                    "similarity": round(similarity, 6),
                    "vote_weight": round(vote_weight, 6),
                    "category_code": category_code,
                    "defect_category": neighbor["defect_category"],
                    "anomaly_type": neighbor["anomaly_type"],
                    "event_id": neighbor["event_id"],
                    "defect_record_id": linked_record,
                }
            )
            support_ids.append(neighbor["segment_id"])

        total_category_score = float(sum(category_scores.values()))
        category_confidence = (
            float(
                max(category_scores.values()) / total_category_score
                if total_category_score > 0
                else 0.0
            )
            if total_category_score > 0
            else 0.0
        )

        prototype_similarities: np.ndarray | None = None
        record_probabilities: dict[str, float] = {}
        prototype_temperature = float(parameters.get("prototype_temperature", 0.1))
        has_prototypes = (
            self.store.defect_record_embeddings is not None
            and self.store.defect_record_embeddings.shape[0] == len(self.store.defect_records)
        )
        if has_prototypes:
            prototype_similarities = self.store.defect_record_embeddings @ query_embedding
            logits = prototype_similarities / max(prototype_temperature, 1e-6)
            exp_logits = np.exp(logits - np.max(logits))
            probabilities = exp_logits / float(exp_logits.sum())
            record_probabilities = {
                record["defect_record_id"]: float(probability)
                for record, probability in zip(self.store.defect_records, probabilities)
            }

        ranked_record_details = []
        for record_index, record in enumerate(self.store.defect_records):
            record_id = record["defect_record_id"]
            prototype_similarity = (
                float(prototype_similarities[record_index])
                if prototype_similarities is not None
                else None
            )
            ranked_record_details.append(
                {
                    "defect_record_id": record_id,
                    "defect_code": record.get("defect_code"),
                    "defect_category": record.get("defect_category"),
                    "record_type": record.get("record_type", "defect_record"),
                    "batch_report_count": record.get("batch_report_count"),
                    "prototype_similarity": (
                        round(prototype_similarity, 6) if prototype_similarity is not None else None
                    ),
                    "neighbor_vote_score": round(float(record_scores.get(record_id, 0.0)), 8),
                    "record_confidence": round(record_probabilities.get(record_id, 0.0), 6),
                }
            )

        if prototype_similarities is not None:
            ranked_record_details.sort(
                key=lambda item: (
                    -float(item["prototype_similarity"]),
                    item["defect_record_id"],
                )
            )
            ranking_basis = "defect_category_prototype_cosine"
            top_record = ranked_record_details[0]
            predicted_code = top_record["defect_code"]
            record_confidence = float(top_record["record_confidence"])
        else:
            ranked_record_details.sort(
                key=lambda item: (-item["neighbor_vote_score"], item["defect_record_id"])
            )
            ranking_basis = "support_fragment_weighted_vote"
            top_record = ranked_record_details[0] if ranked_record_details else None
            predicted_code = max(category_scores, key=lambda code: (category_scores[code], code))
            record_total = float(sum(record_scores.values()))
            record_confidence = (
                float(top_record["neighbor_vote_score"] / record_total)
                if top_record is not None and record_total > 0
                else 0.0
            )

        for rank, item in enumerate(ranked_record_details, start=1):
            item["rank"] = rank

        return {
            "query_segment_id": segment_id,
            "query_role": role,
            "query_kiln_id": query_segment.get("kiln_id"),
            "query_start_minute": query_segment.get("start_minute"),
            "excluded_self_for_train_query": excluded_self,
            "associated_category_code": predicted_code,
            "associated_defect_category": self.category_info.get(
                predicted_code, {"name": predicted_code}
            )["name"],
            "category_confidence": round(category_confidence, 6),
            "associated_defect_record_id": top_record["defect_record_id"] if top_record else None,
            "record_association_confidence": round(record_confidence, 6),
            "record_ranking_basis": ranking_basis,
            "prototype_temperature": prototype_temperature if prototype_similarities is not None else None,
            "support_top_k": k,
            "support_segment_ids": support_ids,
            "supports": supports,
            "ranked_defect_records": ranked_record_details,
            "association_rule": (
                "cosine nearest reference fragments; "
                f"support votes use power {vote_power}; defect records are ranked by "
                "persisted category prototype cosine and audited by support-link votes"
            ),
        }

    def resolve_category(self, category: str) -> str:
        if category in self.category_info:
            return category
        for code, info in self.category_info.items():
            if category == info["name"] or category == code:
                return code
        available = sorted({info["name"] for info in self.category_info.values()})
        raise BusinessError(
            "E_QUERY_CATEGORY_UNKNOWN",
            f"未知缺陷类别: {category}；可用类别: {', '.join(available)}",
            6,
        )

    def reverse_search_category(self, category: str, top_k: int = 10) -> dict[str, Any]:
        code = self.resolve_category(category)
        matched_rows = [
            row
            for row, segment in enumerate(self.store.train_segments)
            if segment["category_code"] == code and segment.get("is_anomaly", True)
        ]
        if not matched_rows:
            return {
                "query_category": category,
                "category_code": code,
                "count": 0,
                "matched_anomaly_segments": [],
            }

        embeddings = self.store.embedding_train[matched_rows]
        centroid = embeddings.mean(axis=0)
        centroid /= max(float(np.linalg.norm(centroid)), 1e-12)
        centroid_similarity = embeddings @ centroid
        ordered = np.argsort(-centroid_similarity, kind="stable")[: min(top_k, len(matched_rows))]
        matches = []
        for rank, local_position in enumerate(ordered, start=1):
            row = matched_rows[int(local_position)]
            segment = self.store.train_segments[row]
            matches.append(
                {
                    "rank": rank,
                    "segment_id": segment["segment_id"],
                    "kiln_id": segment["kiln_id"],
                    "window_index": segment["window_index"],
                    "start_minute": segment["start_minute"],
                    "defect_category": segment["defect_category"],
                    "anomaly_type": segment["anomaly_type"],
                    "event_id": segment["event_id"],
                    "defect_record_id": segment["defect_record_id"],
                    "representative_similarity": round(
                        float(centroid_similarity[int(local_position)]), 6
                    ),
                }
            )
        return {
            "query_category": category,
            "category_code": code,
            "category_name": self.category_info[code]["name"],
            "total_matching_anomaly_segments": len(matched_rows),
            "returned_count": len(matches),
            "matched_anomaly_segments": matches,
        }
