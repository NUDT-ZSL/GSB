from dns_cutover.engine import run_project

from .factories import add_request, add_terminal, make_project, old_connection


def test_drain_plan_steps_carry_weights_and_counts():
    project = make_project()
    add_terminal(project, "t-1", last_resolve=90, ttl=300,
                 pool=[old_connection("t-1-c1", "t-1", last_used=180, idle_timeout=200)])
    add_request(project, "r1", "t-1", arrival=190, protocol="TCP", duration=80)
    result = run_project(project)
    plan = result["drain_plan"]["plans"]["ob-1"]
    assert [step["retained_weight"] for step in plan] == [100, 50, 10, 0]
    assert plan[0]["time"] == 200
    assert all("count_source" in step for step in plan)


def test_active_stranded_connection_identifies_unfinished_request_and_cost():
    project = make_project()
    # 排空超时点 = 260；长请求 190 开始、持续 100 -> 290 才结束。
    add_terminal(project, "t-1", last_resolve=90, ttl=300,
                 pool=[old_connection("t-1-c1", "t-1", last_used=185, idle_timeout=200)])
    add_request(project, "r1", "t-1", arrival=190, protocol="TCP", duration=100)
    result = run_project(project)
    stranded = result["drain_plan"]["stranded"]
    assert len(stranded) == 1
    item = stranded[0]
    assert item["connection_id"] == "t-1-c1"
    assert item["terminal_id"] == "t-1"
    assert item["state"] == "active"
    assert item["unfinished_requests"] == ["r1"]
    assert item["unfinished_request_count"] == 1
    assert item["forced_disconnect_cost"]["severity"] in ("medium", "high")
    assert item["forced_disconnect_cost"]["retry_requests"] == 1


def test_rollback_triggered_with_evidence_and_recovery_sequence():
    project = make_project()
    add_terminal(project, "t-1", last_resolve=90, ttl=300,
                 pool=[old_connection("t-1-c1", "t-1", last_used=185, idle_timeout=200)])
    add_request(project, "r1", "t-1", arrival=190, protocol="TCP", duration=100)
    result = run_project(project)
    rollback = result["drain_plan"]["rollback"]
    assert rollback["trigger_rollback"] is True
    entry = rollback["per_backend"][0]
    assert entry["backend_id"] == "ob-1"
    assert entry["terminal_evidence"] == ["t-1"]
    assert entry["connection_evidence"] == ["t-1-c1"]
    actions = [step["action"] for step in rollback["recovery_sequence"]]
    assert actions == ["restore_dns_record", "restore_old_weights", "reconcile_stranded"]


def test_no_rollback_when_connection_drains_naturally():
    project = make_project()
    add_terminal(project, "t-1", last_resolve=90, ttl=300,
                 pool=[old_connection("t-1-c1", "t-1", last_used=150, idle_timeout=20)])
    add_request(project, "r1", "t-1", arrival=190, protocol="TCP", duration=10)
    result = run_project(project)
    assert result["drain_plan"]["stranded"] == []
    assert result["drain_plan"]["rollback"]["trigger_rollback"] is False
    assert result["drain_plan"]["rollback"]["recovery_sequence"] == []


def test_baseline_divergence_confined_to_drain_window():
    project = make_project()
    add_terminal(project, "t-1", last_resolve=80, ttl=120,
                 pool=[old_connection("t-1-c1", "t-1", last_used=180, idle_timeout=200)])
    add_request(project, "r1", "t-1", arrival=210, protocol="QUIC", duration=20)
    result = run_project(project)
    comparison = result["baseline_comparison"]
    assert comparison["pre_window_snapshot_consistent"] is True
    assert comparison["divergence_only_in_drain_steps"] is True
    assert comparison["first_divergence"]["in_drain_window"] is True
