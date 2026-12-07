from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.main as main
from app.db import Database
from app.engine import ArchiveReviewEngine
from app.service import ReviewService


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def api(tmp_path, monkeypatch):
    database = Database(tmp_path / "archive_test.db")
    database.init()
    engine = ArchiveReviewEngine()
    service = ReviewService(database, engine)
    monkeypatch.setattr(main, "database", database)
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(main, "service", service)
    with TestClient(main.app) as client:
        yield client, database


def review_sample(client):
    response = client.post("/api/samples/case_a/review")
    assert response.status_code == 200
    return response.json()


def test_health_samples_and_version_queries(api):
    client, _ = api
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["offline"] is True
    sample_list = client.get("/api/samples")
    assert sample_list.status_code == 200
    assert sample_list.json()["samples"][0]["has_annotation"] is True

    state = review_sample(client)
    case_id = state["case_id"]
    version_no = state["version_no"]
    assert state["metrics"]["boundary_recall"] == 1.0
    assert state["metrics"]["sensitive_recall"] == 1.0

    chapters = client.get(
        f"/api/cases/{case_id}/versions/{version_no}/chapters"
    ).json()
    assert len(chapters["chapters"]) == 5
    first_chapter_id = chapters["chapters"][0]["chapter_id"]
    detail = client.get(
        f"/api/cases/{case_id}/versions/{version_no}/chapters/{first_chapter_id}"
    )
    assert detail.status_code == 200
    assert detail.json()["opinion"]["opening_opinion"]

    sensitive = client.get(
        f"/api/cases/{case_id}/versions/{version_no}/sensitive-items",
        params={"confirmed_only": True},
    ).json()
    assert sensitive["count"] == 1
    all_sensitive = client.get(
        f"/api/cases/{case_id}/versions/{version_no}/sensitive-items"
    ).json()
    assert any(item["status"] == "negated" for item in all_sensitive["items"])
    assert client.get(f"/api/cases/{case_id}/chapters").json()["chapters"]
    assert client.get(f"/api/cases/{case_id}/opinions").json()["opinions"]


def test_flexible_input_and_current_aliases(api):
    client, _ = api
    payload = {
        "case_id": "MINI-001",
        "paragraphs": {
            "p1": "该馆启动机构改革。",
            "p2": "该馆完成科室撤并。",
        },
        "topic_lexicon": {"机构改革": "机构沿革", "科室": "机构沿革"},
    }
    response = client.post("/api/review", json=payload)
    assert response.status_code == 200
    state = response.json()
    assert len(state["paragraphs"]) == 2
    assert state["paragraphs"][0]["paragraph_id"] == "p1"
    current = client.get("/api/cases/MINI-001/state").json()
    assert current["version_no"] == state["version_no"]


def test_ruling_creates_new_version_and_preserves_old(api):
    client, _ = api
    v1 = review_sample(client)
    case_id = v1["case_id"]
    version_no = v1["version_no"]
    body = {
        "reviewer": "审核员甲",
        "note": "跨段承接复核",
        "rulings": [
            {
                "target_type": "boundary",
                "target_id": "boundary-p7",
                "decision": "confirm",
                "reason": "独立主题证据充分",
            }
        ],
    }
    response = client.post(
        f"/api/cases/{case_id}/versions/{version_no}/rulings", json=body
    )
    assert response.status_code == 200
    v2 = response.json()
    assert v2["version_no"] == version_no + 1
    assert v2["kind"] == "adjudicated"
    assert v2["affected_chapter_ids"]
    assert any(
        boundary["boundary_id"] == "boundary-p7"
        and boundary["status"] == "confirmed"
        for boundary in v2["boundaries"]
    )
    old = client.get(f"/api/cases/{case_id}/versions/{version_no}").json()
    assert any(
        boundary["boundary_id"] == "boundary-p7"
        and boundary["status"] == "rejected"
        for boundary in old["boundaries"]
    )
    current = client.get(f"/api/cases/{case_id}/versions/current").json()
    assert current["version_no"] == v2["version_no"]
    versions = client.get(f"/api/cases/{case_id}/versions").json()["versions"]
    assert versions[0]["kind"] == "machine"
    assert versions[-1]["kind"] == "adjudicated"
    assert versions[-1]["is_current"] is True


def test_rerun_fingerprint_matches_source(api):
    client, _ = api
    v1 = review_sample(client)
    case_id = v1["case_id"]
    response = client.post(
        f"/api/cases/{case_id}/versions/{v1['version_no']}/rerun"
    )
    assert response.status_code == 200
    rerun_state = response.json()
    assert rerun_state["parent_version_no"] == v1["version_no"]
    assert rerun_state["result_fingerprint"] == v1["result_fingerprint"]


def test_direct_boundary_ruling_resolves_low_confidence_item(api):
    client, _ = api
    v1 = review_sample(client)
    case_id = v1["case_id"]
    queue = client.get(
        f"/api/cases/{case_id}/versions/{v1['version_no']}/review-queue"
    ).json()["items"]
    near = next(
        item
        for item in queue
        if item["type"] == "boundary" and item["reason"] == "主题渐变"
    )
    response = client.post(
        f"/api/cases/{case_id}/versions/{v1['version_no']}/rulings",
        json={
            "reviewer": "审核员乙",
            "rulings": [
                {
                    "target_type": "boundary",
                    "target_id": near["target_id"],
                    "decision": "confirm",
                    "reason": "人工确认边界",
                }
            ],
        },
    )
    assert response.status_code == 200
    v2 = response.json()
    resolved = [
        item
        for item in v2["review_queue"]
        if item["target_type"] == "boundary"
        and item["target_id"] == near["target_id"]
    ]
    assert resolved
    assert all(item["status"] == "resolved" for item in resolved)


def test_trace_explains_boundary_and_sensitive_evidence(api):
    client, _ = api
    v1 = review_sample(client)
    case_id = v1["case_id"]
    response = client.get(
        f"/api/cases/{case_id}/versions/{v1['version_no']}/trace",
        params={"sentence_id": "p4-s1"},
    )
    assert response.status_code == 200
    trace = response.json()
    assert trace["sensitive_items"]
    assert trace["explanation"]["sensitive_evidence"][0]["role_check"]["complete"] is True
    assert any(
        item["boundary_id"] == "boundary-p4"
        for item in trace["explanation"]["chapter_boundary"]
    )
