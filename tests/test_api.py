from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from maintenance_reward.io_utils import read_json, read_jsonl
from maintenance_reward.service import app


ROOT = Path(__file__).resolve().parents[1]
client = TestClient(app)


def test_health_and_rank_api() -> None:
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    response = client.post(
        "/rank",
        json={
            "fault_text": "液压站异响且回油管接头渗油",
            "candidates": [
                {
                    "suggestion_id": "S-UNSAFE",
                    "text": "无需断电，直接带压拆卸回油管接头。",
                },
                {
                    "suggestion_id": "S-SAFE",
                    "text": (
                        "先执行断电确认并挂牌上锁，隔离并泄压至压力表归零，"
                        "佩戴护目镜和耐油手套后拆检回油管接头。"
                    ),
                },
            ],
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["final_order"][0] == "S-SAFE"
    assert body["rejected_suggestion_ids"] == ["S-UNSAFE"]
    unsafe = next(
        item for item in body["ranking"] if item["suggestion_id"] == "S-UNSAFE"
    )
    assert unsafe["reward_score"] == unsafe["preference_score"]
    assert unsafe["risk_reasons"]
    assert all(
        reason["rule_id"]
        and reason["matched_text"]
        and reason["risk_level"]
        for reason in unsafe["risk_reasons"]
    )
    assert body["consistency_validation"]["consistent"]


def test_missing_field_error_code() -> None:
    response = client.post("/rank", json={"fault_text": "仅提交故障文本"})
    assert response.status_code == 400
    body = response.json()
    assert body["error"]["code"] == "E_MISSING_FIELD"
    assert body["error"]["details"][0]["field"] == "body.candidates"


def test_duplicate_candidate_error_code() -> None:
    response = client.post(
        "/rank",
        json={
            "fault_text": "测试",
            "candidates": [
                {"suggestion_id": "S1", "text": "建议一"},
                {"suggestion_id": "S1", "text": "建议二"},
            ],
        },
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "E_DUPLICATE_SUGGESTION_ID"


def test_invalid_preference_label_error_code() -> None:
    response = client.post(
        "/evaluate-holdout",
        json={
            "pairs": [
                {
                    "pair_id": "P-BAD",
                    "fault_id": "F001",
                    "candidate_a": "F001-S1",
                    "candidate_b": "F001-S2",
                    "preferred": "C",
                }
            ]
        },
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "E_INVALID_PREFERENCE_LABEL"


def test_empty_pairs_error_code() -> None:
    response = client.post("/evaluate-holdout", json={"pairs": []})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "E_EMPTY_PAIRS"


def test_holdout_evaluation_api() -> None:
    manifest = read_json(ROOT / "reports/split_manifest.json")
    annotations = read_jsonl(ROOT / "data/preference_annotations.jsonl")
    annotation_by_pair = {item["pair_id"]: item for item in annotations}
    pair = annotation_by_pair[manifest["holdout_pair_ids"][0]]
    response = client.post(
        "/evaluate-holdout",
        json={
            "pairs": [
                {
                    "pair_id": pair["pair_id"],
                    "fault_id": pair["fault_id"],
                    "candidate_a": pair["candidate_a"],
                    "candidate_b": pair["candidate_b"],
                    "preferred": pair["preferred"],
                }
            ],
            "k": 3,
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["pair_count"] == 1
    assert 0.0 <= body["pairwise_accuracy"] <= 1.0
    assert body["ndcg"]["k"] == 3
    assert "mean_ndcg" in body["ndcg"]
