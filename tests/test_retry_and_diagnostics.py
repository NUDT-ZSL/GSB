"""业务要求 4/5/8：冲突审计序列、重试语义、交错提交与诊断视图。"""

from __future__ import annotations

from rvs.seed import build_config

O1 = "TURBINE-HL-01"
O2 = "TURBINE-HL-02"


def post_update(client, oid, version, terminal, value):
    return client.post(
        f"/api/objects/{oid}/updates",
        json={"resourceVersion": version, "terminalId": terminal, "config": build_config(oid, value)},
    )


def test_conflict_then_refetch_retry_succeeds_and_content_is_retry_payload(imported_client):
    # 终端 A 先保存新阈值 4.8（v1 -> v2）
    ok_a = post_update(imported_client, O1, 1, "terminal-A", 4.8)
    assert ok_a.status_code == 200
    assert ok_a.get_json()["resourceVersion"] == 2

    # 终端 B 用半小时前的 v1 整体覆盖 -> 409
    stale_b = post_update(imported_client, O1, 1, "terminal-B", 3.7)
    assert stale_b.status_code == 409
    conflict_body = stale_b.get_json()
    assert conflict_body["currentVersion"] == 2
    audit_id = conflict_body["auditId"]

    # B 重新拉取最新版本
    latest = imported_client.get(f"/api/objects/{O1}").get_json()
    assert latest["resourceVersion"] == 2

    # B 用 v2 重新提交同一内容 -> 成功 v3，内容等于 B 本次提交（非合并）
    retry = post_update(imported_client, O1, latest["resourceVersion"], "terminal-B", 3.7)
    assert retry.status_code == 200, retry.get_data(as_text=True)
    retry_body = retry.get_json()
    assert retry_body["resourceVersion"] == 3

    final = imported_client.get(f"/api/objects/{O1}").get_json()
    assert final["resourceVersion"] == 3
    assert final["monitoringParameters"]["vibrationThreshold"]["value"] == 3.7
    assert final["name"] == build_config(O1, 3.7)["name"]

    # 审计条目与 409 响应一一对应，可按对象查询
    audits = imported_client.get(f"/api/objects/{O1}/audits").get_json()
    assert audits["count"] == 1
    audit = audits["audits"][0]
    assert audit["auditId"] == audit_id == "D-000002"  # D-000001 是 A 的受理
    assert audit["submittedVersion"] == 1
    assert audit["currentVersionAtDecision"] == 2
    assert audit["terminalId"] == "terminal-B"
    assert audit["timestamp"]

    all_audits = imported_client.get("/api/audits?objectId=TURBINE-HL-01").get_json()
    assert [a["auditId"] for a in all_audits["audits"]] == [audit_id]


def test_consecutive_conflicts_keep_full_ordered_sequence(imported_client):
    # 先把 O1 推进到 v2
    assert post_update(imported_client, O1, 1, "terminal-A", 4.9).status_code == 200
    # D 连续两次用 v1 覆盖且不刷新
    r1 = post_update(imported_client, O1, 1, "terminal-D", 4.1)
    r2 = post_update(imported_client, O1, 1, "terminal-D", 4.0)
    assert r1.status_code == r2.status_code == 409

    audits = imported_client.get(f"/api/objects/{O1}/audits").get_json()["audits"]
    assert [a["submittedVersion"] for a in audits] == [1, 1]
    assert [a["currentVersionAtDecision"] for a in audits] == [2, 2]
    assert [a["terminalId"] for a in audits] == ["terminal-D", "terminal-D"]
    assert [a["decisionId"] for a in audits] == [r1.get_json()["auditId"], r2.get_json()["auditId"]]
    # 时间戳单调不减
    assert audits[0]["timestamp"] <= audits[1]["timestamp"]


def test_interleaved_terminals_adjudicated_on_current_version(imported_client):
    """多终端交错提交：每次裁决只看提交时刻当前版本，最后写入即最终内容。"""
    # (终端, 提交版本, 阈值, 预期状态, 裁决时当前版本)
    script = [
        ("terminal-A", 1, 4.6, 200, 1),  # v1 -> v2
        ("terminal-B", 1, 3.9, 409, 2),  # 过期
        ("terminal-C", 2, 5.1, 200, 2),  # 基于最新 v2 -> v3
        ("terminal-A", 2, 4.7, 409, 3),  # A 手中是 v2，但当前已是 v3
        ("terminal-B", 2, 4.0, 409, 3),  # B 用 v2 也已过期（C 刚写 v3）
        ("terminal-C", 3, 5.3, 200, 3),  # C 基于 v3 -> v4（最后一次成功写入）
    ]
    last_success_value = None
    for terminal, version, value, expected_status, expected_current in script:
        response = post_update(imported_client, O2, version, terminal, value)
        assert response.status_code == expected_status, (terminal, version, response.get_json())
        if expected_status == 200:
            last_success_value = value
            assert response.get_json()["resourceVersion"] == version + 1
        else:
            body = response.get_json()
            assert body["currentVersion"] == expected_current
            assert body["submittedVersion"] == version
            assert body["auditId"]

    final = imported_client.get(f"/api/objects/{O2}").get_json()
    assert final["resourceVersion"] == 4
    assert final["monitoringParameters"]["vibrationThreshold"]["value"] == last_success_value

    diag = imported_client.get(f"/api/diagnostics/{O2}").get_json()["objects"][0]
    assert diag["contentMatchesLastSuccess"] is True
    assert diag["lastAcceptedDecisionId"] == diag["decisions"][-1]["decisionId"]
    verdicts = [(d["terminalId"], d["submittedVersion"], d["currentVersionAtDecision"],
                 d["verdict"], d["effectiveVersion"]) for d in diag["decisions"]]
    assert ("terminal-A", 1, 1, "accepted", 2) in verdicts
    assert ("terminal-B", 1, 2, "conflict", 2) in verdicts
    assert ("terminal-C", 2, 2, "accepted", 3) in verdicts
    assert ("terminal-A", 2, 3, "conflict", 3) in verdicts
    assert ("terminal-B", 2, 3, "conflict", 3) in verdicts
    assert ("terminal-C", 3, 3, "accepted", 4) in verdicts


def test_diagnostics_overview_and_dashboard_html(imported_client):
    post_update(imported_client, O1, 1, "terminal-A", 4.8)
    post_update(imported_client, O1, 1, "terminal-B", 3.7)

    overview = imported_client.get("/api/diagnostics").get_json()
    assert overview["schemaVersion"] == 1
    by_id = {item["object"]["objectId"]: item for item in overview["objects"]}
    assert set(by_id) == {"TURBINE-HL-01", "TURBINE-HL-02", "TURBINE-ZZ-03"}
    o1_view = by_id[O1]
    assert o1_view["contentMatchesLastSuccess"] is True
    assert len(o1_view["decisions"]) == 2
    assert o1_view["conflictAudits"][0]["auditId"] == o1_view["decisions"][1]["auditId"]

    page = imported_client.get("/")
    assert page.status_code == 200
    assert page.mimetype == "text/html"
    html = page.get_data(as_text=True)
    assert "资源版本裁决诊断台" in html
    assert "/api/diagnostics" in html and "/api/audits" in html


def test_diagnostics_marks_inconsistency_when_last_write_differs(imported_client, monkeypatch):
    """构造“最终内容与最后成功写入不符”的异常视图数据（模拟未拦截覆盖的审计定位能力）。

    正常 CAS 服务不可能产生该状态；这里直接篡改存储内存状态验证诊断视图的
    核对标记与定位字段，确保工程师能从视图发现问题。
    """
    post_update(imported_client, O1, 1, "terminal-A", 4.8)
    store = imported_client.application.extensions["rvs_store"]
    with store._lock:
        store._state["objects"][O1]["monitoringParameters"]["vibrationThreshold"]["value"] = 9.99

    diag = imported_client.get(f"/api/diagnostics/{O1}").get_json()["objects"][0]
    assert diag["contentMatchesLastSuccess"] is False
    assert diag["lastAcceptedDecisionId"] is not None
    assert diag["currentSummary"]["fingerprint"] != diag["lastAcceptedFingerprint"]
