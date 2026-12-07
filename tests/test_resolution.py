from dns_cutover.resolution import build_resolution_map, effective_version

from .factories import add_terminal, make_project


def _row(project, tid):
    mapping = {row["terminal_id"]: row for row in build_resolution_map(project)}
    return mapping[tid]


def test_fresh_old_cache_expiry_and_first_new_time():
    project = make_project()
    add_terminal(project, "t-a", last_resolve=90, ttl=180)  # 失效 270
    row = _row(project, "t-a")
    assert row["cache_expire_time"] == 270
    assert row["first_new_resolution_time"] == 270
    assert row["snapshot_effective_version"] == "old"
    assert row["flag"] == "ok"
    assert effective_version(project, 269, row) == "old"
    assert effective_version(project, 270, row) == "new"


def test_missing_cache_uses_new_immediately_at_cutover():
    project = make_project()
    add_terminal(project, "t-m", cache_status="missing", last_resolve=None, ttl=None,
                 cached_version=None)
    row = _row(project, "t-m")
    assert "cache_missing" in row["issues"]
    assert row["first_new_resolution_time"] == 200
    assert effective_version(project, 200, row) == "new"


def test_contradiction_new_version_before_cutover_is_flagged():
    project = make_project()
    add_terminal(project, "t-c", last_resolve=150, ttl=300, cached_version="new")
    row = _row(project, "t-c")
    assert "time_contradiction" in row["issues"]
    assert row["flag"] == "time_contradiction"
    assert row["first_new_resolution_time"] == 200


def test_expired_cache_treated_as_new():
    project = make_project()
    add_terminal(project, "t-e", cache_status="expired", last_resolve=-50, ttl=120)
    row = _row(project, "t-e")
    assert row["cache_expire_time"] == 70
    assert row["snapshot_effective_version"] == "new"


def test_future_resolve_time_is_contradiction():
    project = make_project()
    add_terminal(project, "t-f", last_resolve=130, ttl=120)  # 快照在 100
    row = _row(project, "t-f")
    assert "time_contradiction" in row["issues"]
