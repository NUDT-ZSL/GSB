import copy

from dns_cutover.generator import DEFAULT_PARAMS, generate_project


def test_same_seed_produces_identical_project():
    first = generate_project(seed=7)
    second = generate_project(seed=7)
    assert first == second


def test_different_seed_changes_arrival_sequence():
    first = generate_project(seed=1)
    second = generate_project(seed=2)
    assert [r["arrival_time"] for r in first["requests"]] != [
        r["arrival_time"] for r in second["requests"]
    ]


def test_project_contains_all_required_sections():
    project = generate_project(seed=42)
    for key in ("resolution_events", "backends", "terminals", "requests", "drain", "meta"):
        assert key in project
    assert project["meta"]["time_unit"] == "logical_tick"
    # effective_time 独立保留，供缓存生效时刻核对。
    for terminal in project["terminals"]:
        assert "effective_time" in terminal


def test_params_override_is_deterministic():
    params = copy.deepcopy(DEFAULT_PARAMS)
    params["terminal_count"] = 6
    params["drain_timeout"] = 60
    first = generate_project(seed=11, params=params)
    second = generate_project(seed=11, params=params)
    assert first == second
    assert len(first["terminals"]) == 6


def test_sample_project_includes_abnormal_terminals():
    project = generate_project(seed=42)
    statuses = {terminal["terminal_id"]: terminal["cache_status"] for terminal in project["terminals"]}
    # 末尾三个终端固定承担 missing / fresh(矛盾) / expired。
    assert statuses["t-10"] == "missing"
    assert statuses["t-11"] == "fresh"
    assert statuses["t-12"] == "expired"
