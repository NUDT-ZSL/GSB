from dns_cutover.engine import run_project
from dns_cutover.resolution import build_resolution_map, cache_descriptors
from dns_cutover.simulator import simulate

from .factories import add_request, add_terminal, make_project, old_connection


def _decisions(result):
    return {d["request_id"]: d for d in result["requests_decisions"]}


def test_reuse_old_connection_when_cache_still_fresh():
    project = make_project()
    add_terminal(project, "t-1", last_resolve=90, ttl=300,
                 pool=[old_connection("t-1-c1", "t-1", last_used=180, max_concurrency=2)])
    add_request(project, "r1", "t-1", arrival=190, protocol="TCP")
    result = run_project(project)
    decision = _decisions(result)["r1"]
    assert decision["decision"] == "reuse_old"
    assert decision["chosen_connection_id"] == "t-1-c1"
    assert decision["target_backend_id"] == "ob-1"
    assert decision["basis"]["active_requests_before"] == 0


def test_new_backend_connection_after_cache_expiry():
    project = make_project()
    add_terminal(project, "t-1", last_resolve=80, ttl=120,  # 失效 200
                 pool=[old_connection("t-1-c1", "t-1", last_used=180)])
    add_request(project, "r1", "t-1", arrival=210, protocol="QUIC")
    result = run_project(project)
    decision = _decisions(result)["r1"]
    assert decision["effective_version"] == "new"
    assert decision["decision"] == "new_connection_new"
    assert decision["target_backend_id"] == "nb-1"
    assert decision["basis"]["no_reusable_reason"]["protocol_match"] is False


def test_reuse_new_connection_for_second_new_request():
    project = make_project()
    add_terminal(project, "t-1", cache_status="missing", last_resolve=None, ttl=None,
                 cached_version=None)
    add_request(project, "r1", "t-1", arrival=210, protocol="QUIC", duration=50)
    add_request(project, "r2", "t-1", arrival=220, protocol="QUIC", duration=10)
    result = run_project(project)
    decisions = _decisions(result)
    assert decisions["r1"]["decision"] == "new_connection_new"
    assert decisions["r2"]["decision"] == "reuse_new"
    assert decisions["r2"]["chosen_connection_id"] == decisions["r1"]["chosen_connection_id"]


def test_capacity_limit_forces_another_connection_on_old_side():
    project = make_project()
    project["meta"]["snapshot_time"] = 118
    add_terminal(project, "t-1", last_resolve=90, ttl=300,
                 pool=[old_connection("t-1-c1", "t-1", active=2, last_used=118,
                                      max_concurrency=2)])
    add_request(project, "r1", "t-1", arrival=120, protocol="TCP", duration=50)
    rows = cache_descriptors(project, build_resolution_map(project))
    sim = simulate(project, mode="cutover", cache_rows=rows)
    decision = sim.decisions[0]
    assert decision["decision"] == "new_connection_old"
    assert decision["basis"]["no_reusable_reason"]["capacity_available"] is False


def test_decision_includes_pool_field_evidence():
    project = make_project()
    add_terminal(project, "t-1", cache_status="missing", last_resolve=None, ttl=None,
                 cached_version=None)
    add_request(project, "r1", "t-1", arrival=210, protocol="QUIC")
    result = run_project(project)
    decision = _decisions(result)["r1"]
    assert decision["version_basis"].startswith("cutover:")
    assert "pool_snapshot_before_decision" in decision
    assert decision["idle_timeout"] > 0
