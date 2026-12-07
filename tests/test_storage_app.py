from dns_cutover.app import create_app
from dns_cutover.generator import generate_project
from dns_cutover.storage import AuditStore

from .factories import add_request, add_terminal, make_project, old_connection


def _small_project():
    project = make_project()
    add_terminal(project, "t-1", last_resolve=90, ttl=300,
                 pool=[old_connection("t-1-c1", "t-1", last_used=185, idle_timeout=200)])
    add_request(project, "r1", "t-1", arrival=190, protocol="TCP", duration=100)
    return project


def test_audit_store_filters_by_terminal_and_backend(tmp_path):
    db = tmp_path / "audit.db"
    project = _small_project()
    with AuditStore(str(db)) as store:
        from dns_cutover.service import submit_and_run
        outcome = submit_and_run(store, project, run_id="run-fixed")
        run_id = outcome["run_id"]
        resolution = store.query_audit(run_id, stage="resolution", terminal_id="t-1")
        assert len(resolution) == 1
        drain = store.query_audit(run_id, stage="drain_step", backend_id="ob-1")
        assert len(drain) == 4
        stranded = store.query_audit(run_id, stage="stranded")
        assert stranded and stranded[0]["basis"]["unfinished_requests"] == ["r1"]


def test_rerun_same_project_is_byte_stable(tmp_path):
    from dns_cutover.engine import run_project
    project = generate_project(seed=42)
    first = run_project(project)
    second = run_project(project)
    assert first == second


def test_flask_endpoints_submit_run_and_query(tmp_path):
    app = create_app(db_path=str(tmp_path / "api.db"))
    client = app.test_client()
    assert client.get("/health").get_json()["status"] == "ok"

    sample = client.post("/api/projects/sample", json={"seed": 7}).get_json()
    assert sample["project_id"] == "proj-7"

    created = client.post("/api/projects", json=_small_project())
    assert created.status_code == 201
    run_id = created.get_json()["run_id"]

    decisions = client.get(f"/api/runs/{run_id}", query_string={"section": "decisions"}).get_json()
    assert len(decisions["requests_decisions"]) == 1

    audit = client.get(
        f"/api/runs/{run_id}/audit",
        query_string={"stage": "rollback", "backend_id": "ob-1"},
    ).get_json()
    assert audit["count"] == 1
    assert audit["records"][0]["verdict"] == "rollback"

    assert client.get("/api/runs/unknown").status_code == 404


def test_invalid_project_returns_400(tmp_path):
    app = create_app(db_path=str(tmp_path / "bad.db"))
    client = app.test_client()
    response = client.post("/api/projects", json={"project_id": "broken"})
    assert response.status_code == 400
