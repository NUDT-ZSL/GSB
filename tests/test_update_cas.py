"""业务要求 2/3：更新接口的版本参数校验、CAS 受理与原子递增。"""

from __future__ import annotations

import pytest

from rvs.seed import build_config

O1 = "TURBINE-HL-01"


def update(client, oid=O1, **overrides):
    payload = {
        "resourceVersion": 1,
        "terminalId": "terminal-A",
        "config": build_config(oid, 4.8),
    }
    payload.update(overrides)
    return client.post(f"/api/objects/{oid}/updates", json=payload)


def test_matching_version_accepts_and_increments_atomically(imported_client, store):
    config = build_config(O1, 4.83, 66.2)
    response = imported_client.post(
        f"/api/objects/{O1}/updates",
        json={"resourceVersion": 1, "terminalId": "terminal-A", "config": config},
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    body = response.get_json()
    assert body["code"] == "UPDATE_ACCEPTED"
    assert body["resourceVersion"] == 2
    assert body["previousVersion"] == 1
    assert body["submittedVersion"] == 1
    assert body["decisionId"].startswith("D-")
    assert body["summary"]["fingerprint"].startswith("sha256:")
    assert body["summary"]["headlineValues"]["vibrationThreshold"] == 4.83

    record = store.get_object(O1)
    assert record["resourceVersion"] == 2
    assert record["name"] == config["name"]
    assert record["monitoringParameters"] == config["monitoringParameters"]

    fetched = imported_client.get(f"/api/objects/{O1}").get_json()
    assert fetched["resourceVersion"] == 2
    assert fetched["monitoringParameters"] == config["monitoringParameters"]


def test_update_content_is_full_replace_not_merge(imported_client):
    # 第二次提交只带一个参数（裸参数映射形态），未携带的旧参数不应残留
    response = imported_client.post(
        f"/api/objects/{O1}/updates",
        json={
            "resourceVersion": 1,
            "terminalId": "terminal-A",
            "config": {"vibrationThreshold": {"value": 9.9, "unit": "mm/s"}},
        },
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    fetched = imported_client.get(f"/api/objects/{O1}").get_json()
    assert set(fetched["monitoringParameters"]) == {"vibrationThreshold"}
    assert fetched["monitoringParameters"]["vibrationThreshold"]["value"] == 9.9


def test_stale_version_returns_409_with_versions_and_audit_id(imported_client):
    # 终端 A 先把 v1 推进到 v2
    first = update(imported_client, resourceVersion=1, terminalId="terminal-A")
    assert first.status_code == 200
    # 终端 B 仍持 v1 覆盖
    conflict = update(
        imported_client,
        resourceVersion=1,
        terminalId="terminal-B",
        config=build_config(O1, 3.7),
    )
    assert conflict.status_code == 409
    body = conflict.get_json()
    assert body["code"] == "VERSION_CONFLICT"
    assert body["submittedVersion"] == 1
    assert body["currentVersion"] == 2
    assert body["auditId"] == body["decisionId"]
    assert body["terminalId"] == "terminal-B"
    assert body["timestamp"]
    assert body["error"]["currentVersion"] == 2
    assert body["error"]["submittedVersion"] == 1

    # 对象版本与内容未被冲突请求改动
    fetched = imported_client.get(f"/api/objects/{O1}").get_json()
    assert fetched["resourceVersion"] == 2
    assert fetched["monitoringParameters"]["vibrationThreshold"]["value"] == 4.8


@pytest.mark.parametrize("bad", [None, "1", "1.0", 1.0, True, False, 0, -2, [1], {"v": 1}])
def test_invalid_resource_version_returns_explicit_param_error(imported_client, bad):
    payload = {"terminalId": "terminal-B", "config": build_config(O1, 3.7)}
    payload["resourceVersion"] = bad
    response = imported_client.post(f"/api/objects/{O1}/updates", json=payload)
    assert response.status_code == 400
    body = response.get_json()
    assert body["error"]["code"] in ("INVALID_RESOURCE_VERSION", "MISSING_RESOURCE_VERSION")
    assert "resourceVersion" in body["error"]["message"]
    # 不得静默当作无冲突：存储版本保持 1
    assert imported_client.get(f"/api/objects/{O1}").get_json()["resourceVersion"] == 1


def test_missing_resource_version_field_explicit_error(imported_client):
    response = imported_client.post(
        f"/api/objects/{O1}/updates",
        json={"terminalId": "terminal-B", "config": build_config(O1, 3.7)},
    )
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "MISSING_RESOURCE_VERSION"


def test_missing_config_returns_400(imported_client):
    response = imported_client.post(
        f"/api/objects/{O1}/updates", json={"resourceVersion": 1, "terminalId": "t"}
    )
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "MISSING_CONFIG"


def test_unknown_object_returns_404(imported_client):
    response = imported_client.post(
        "/api/objects/NO-SUCH-OBJECT/updates",
        json={"resourceVersion": 1, "config": build_config(O1, 4.8)},
    )
    assert response.status_code == 404
    assert response.get_json()["error"]["code"] == "OBJECT_NOT_FOUND"


def test_update_alias_routes_and_body_object_id(imported_client):
    put_response = imported_client.put(
        f"/api/objects/{O1}/config",
        json={"resourceVersion": 1, "terminalId": "terminal-C", "content": build_config(O1, 5.1)},
    )
    assert put_response.status_code == 200
    assert put_response.get_json()["resourceVersion"] == 2

    post_body = imported_client.post(
        "/api/updates",
        json={
            "objectId": O1,
            "resourceVersion": 2,
            "terminalId": "terminal-A",
            "config": build_config(O1, 5.2),
        },
    )
    assert post_body.status_code == 200
    assert post_body.get_json()["resourceVersion"] == 3


def test_sequential_updates_increment_version_each_time(imported_client):
    version = 1
    for value in (4.6, 4.7, 4.9):
        response = update(imported_client, resourceVersion=version, terminalId="terminal-A",
                          config=build_config(O1, value))
        assert response.status_code == 200
        version += 1
        assert response.get_json()["resourceVersion"] == version
    assert imported_client.get(f"/api/objects/{O1}").get_json()["resourceVersion"] == 4


def test_invalid_config_does_not_change_version(imported_client):
    response = imported_client.post(
        f"/api/objects/{O1}/updates",
        json={"resourceVersion": 1, "terminalId": "t", "config": {"monitoringParameters": {"x": {"value": "bad"}}}},
    )
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "INVALID_CONFIG"
    assert imported_client.get(f"/api/objects/{O1}").get_json()["resourceVersion"] == 1
