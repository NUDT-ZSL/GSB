"""业务要求 1：清单导入校验、整批拒绝与可定位错误。"""

from __future__ import annotations

import io
import json

import pytest

from rvs.catalog import CATALOG, MANIFEST_DOCUMENT

O1 = "TURBINE-HL-01"


def test_import_bare_list_returns_ids_and_initial_versions(client):
    response = client.post("/api/import", json=CATALOG)
    assert response.status_code == 201
    body = response.get_json()
    assert body["importedCount"] == 3
    assert [item["objectId"] for item in body["imported"]] == [
        "TURBINE-HL-01",
        "TURBINE-HL-02",
        "TURBINE-ZZ-03",
    ]
    assert all(item["resourceVersion"] == 1 for item in body["imported"])
    assert all(item["summary"]["fingerprint"].startswith("sha256:") for item in body["imported"])


def test_import_wrapped_document(imported_client):
    response = imported_client.get("/api/objects")
    assert response.status_code == 200
    objects = response.get_json()["objects"]
    assert {item["objectId"] for item in objects} == {item["objectId"] for item in CATALOG}


def test_import_multipart_file_upload(client):
    payload = json.dumps(MANIFEST_DOCUMENT, ensure_ascii=False).encode("utf-8")
    response = client.post(
        "/api/import",
        data={"file": (io.BytesIO(payload), "manifest.json")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 201, response.get_data(as_text=True)
    assert response.get_json()["importedCount"] == 3


def test_duplicate_object_in_batch_rejects_whole_batch(client, store):
    manifest = {
        "objects": [
            {
                "objectId": "DUP-1",
                "name": "重复对象甲",
                "monitoringParameters": {"vibrationThreshold": {"value": 4.5, "unit": "mm/s"}},
                "resourceVersion": 1,
            },
            {
                "objectId": "DUP-1",
                "name": "重复对象乙",
                "monitoringParameters": {"vibrationThreshold": {"value": 5.0, "unit": "mm/s"}},
                "resourceVersion": 2,
            },
        ]
    }
    response = client.post("/api/import", json=manifest)
    assert response.status_code == 400
    body = response.get_json()
    assert body["error"]["code"] == "MANIFEST_VALIDATION_FAILED"
    errors = body["error"]["errors"]
    duplicate_errors = [e for e in errors if e["field"] == "objectId" and "重复" in e["reason"]]
    assert duplicate_errors, errors
    located = duplicate_errors[0]
    assert located["index"] == 1
    assert located["objectId"] == "DUP-1"
    # 整批拒绝：存储中不得建立任何基线
    assert store.list_objects() == []


@pytest.mark.parametrize("bad_version", [0, -1, -100, "1", "1.5", 1.0, True, False, None])
def test_non_positive_or_non_integer_initial_version_rejected(client, store, bad_version):
    manifest = {
        "objects": [
            {
                "objectId": "BAD-VER",
                "name": "版本号非法对象",
                "monitoringParameters": {"vibrationThreshold": {"value": 4.5}},
                "resourceVersion": bad_version,
            }
        ]
    }
    response = client.post("/api/import", json=manifest)
    assert response.status_code == 400
    errors = response.get_json()["error"]["errors"]
    version_errors = [e for e in errors if e["field"] == "resourceVersion"]
    assert version_errors, errors
    assert version_errors[0]["index"] == 0
    assert version_errors[0]["objectId"] == "BAD-VER"
    assert store.list_objects() == []


@pytest.mark.parametrize(
    "item,bad_field",
    [
        ({"objectId": "", "name": "无名标识", "monitoringParameters": {"a": {"value": 1}}, "resourceVersion": 1}, "objectId"),
        ({"objectId": "O-X", "name": "", "monitoringParameters": {"a": {"value": 1}}, "resourceVersion": 1}, "name"),
        ({"objectId": "O-X", "name": "无参数", "resourceVersion": 1}, "monitoringParameters"),
        ({"objectId": "O-X", "name": "参数空", "monitoringParameters": {}, "resourceVersion": 1}, "monitoringParameters"),
        ({"objectId": "O-X", "name": "参数坏", "monitoringParameters": {"a": {"value": "high"}}, "resourceVersion": 1}, "monitoringParameters"),
        ({"objectId": "O-X", "name": "参数非对象", "monitoringParameters": [1, 2], "resourceVersion": 1}, "monitoringParameters"),
    ],
)
def test_missing_or_invalid_fields_rejected_with_location(client, store, item, bad_field):
    response = client.post("/api/import", json={"objects": [item]})
    assert response.status_code == 400
    errors = response.get_json()["error"]["errors"]
    assert any(e["field"] == bad_field and e["index"] == 0 for e in errors), errors
    assert store.list_objects() == []


def test_invalid_json_body_returns_400(client):
    response = client.post(
        "/api/import",
        data="{not json",
        content_type="application/json",
    )
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "INVALID_MANIFEST_JSON"


def test_reimport_same_object_rejected_without_overwrite(imported_client, store):
    again = imported_client.post("/api/import", json={"objects": [CATALOG[0]]})
    assert again.status_code == 409
    assert again.get_json()["error"]["code"] == "OBJECT_ALREADY_EXISTS"
    record = store.get_object(O1)
    assert record["resourceVersion"] == 1
    assert record["monitoringParameters"]["vibrationThreshold"]["value"] == 4.5


