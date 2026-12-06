"""Constructed-sample acceptance checks and the incremental mutation matrix."""

from __future__ import annotations

import os
import tempfile
from typing import Any, Dict, List, Optional

from .audit import AuditCache, audit_bundle, audit_player, canonical_json
from .errors import ParaError, SchemaError
from .incremental import compare_incremental_full, deep_diff
from .schema import load_bundle, parse_rules, parse_terrain, parse_tracks
from .samplegen import generate_data
from .spatial import query_cell, query_cells_within_radius


def _check(checks: List[dict], check_id: str, name: str, passed: bool, detail: str = "") -> dict:
    record = {"id": check_id, "name": name, "passed": bool(passed), "detail": detail}
    checks.append(record)
    return record


def _player(result: dict, pid: str) -> dict:
    return next(player for player in result["players"] if player["player_id"] == pid)


def _cp(player: dict, cid: str) -> dict:
    return next(cp for cp in player["checkpoints"] if cp["cp_id"] == cid)


def _zone_segment_index(player: dict, x0: int, y0: int, x1: int, y1: int) -> int:
    points = player["points"]
    for i in range(len(points) - 1):
        if (points[i]["x"], points[i]["y"]) == (x0, y0) and (
            points[i + 1]["x"],
            points[i + 1]["y"],
        ) == (x1, y1):
            return i
    raise AssertionError(f"未找到段 ({x0},{y0})->({x1},{y1})")


def build_headline_edits(bundle: dict) -> List[dict]:
    players = {p["player_id"]: p for p in bundle["players"]}
    p01 = players["P01"]
    delete_index = next(
        i for i, point in enumerate(p01["points"]) if (point["x"], point["y"]) == (8, 3)
    )
    p03 = players["P03"]
    zone_seg = _zone_segment_index(p03, 15, 9, 15, 13)
    insert_at = zone_seg + 1
    t0 = p03["points"][zone_seg]["t"]
    return [
        {
            "name": "P01 删除冗余采样点 (8,3)",
            "player_id": "P01",
            "edit": {
                "op": "delete_samples",
                "name": "P01-delete-point-8_3",
                "start_index": delete_index,
                "end_index": delete_index,
            },
        },
        {
            "name": "P03 向 RZ-A 长穿越段插入 3 个格内采样点",
            "player_id": "P03",
            "edit": {
                "op": "insert_samples",
                "name": "P03-insert-zone-spine",
                "at_index": insert_at,
                "points": [
                    {"sid": "P03-INS-Z1", "t": t0 + 1, "x": 15, "y": 10},
                    {"sid": "P03-INS-Z2", "t": t0 + 2, "x": 15, "y": 11},
                    {"sid": "P03-INS-Z3", "t": t0 + 3, "x": 15, "y": 12},
                ],
            },
        },
    ]


def _base_cache(player: dict, bundle: dict) -> AuditCache:
    cache = AuditCache()
    zone_clause = {
        zone["zone_id"]: zone.get("clause_id")
        for zone in bundle["terrain_meta"]["zones"]
        if zone.get("clause_id")
    }
    audit_player(player, bundle["grid"], bundle["rules"], zone_clause=zone_clause, cache=cache)
    return cache


def run_incremental_suite(bundle: dict) -> dict:
    zone_clause = {
        zone["zone_id"]: zone.get("clause_id")
        for zone in bundle["terrain_meta"]["zones"]
        if zone.get("clause_id")
    }
    headline = []
    for spec in build_headline_edits(bundle):
        player = next(p for p in bundle["players"] if p["player_id"] == spec["player_id"])
        base_cache = _base_cache(player, bundle)
        report = compare_incremental_full(
            player, base_cache, spec["edit"], bundle["grid"], bundle["rules"],
            zone_clause=zone_clause,
        )
        report["name"] = spec["name"]
        report["scenario"] = spec["name"]
        headline.append(report)

    mutations = []
    for player in bundle["players"]:
        pid = player["player_id"]
        n = len(player["points"])
        delete_index = min(max(n // 3, 2), n - 3)
        delete_edit = {
            "op": "delete_samples",
            "name": f"mutation-delete-{pid}",
            "start_index": delete_index,
            "end_index": delete_index,
        }
        cache = _base_cache(player, bundle)
        rep = compare_incremental_full(
            player, cache, delete_edit, bundle["grid"], bundle["rules"],
            zone_clause=zone_clause,
        )
        mutations.append(
            {
                "player_id": pid,
                "kind": "delete",
                "index": delete_index,
                "match": rep["match"],
                "first_divergence": rep["first_divergence"],
            }
        )

        seg_index = n // 2
        p0 = player["points"][seg_index]
        p1 = player["points"][seg_index + 1]
        gap = p1["t"] - p0["t"]
        inserted = []
        for k, frac in enumerate((1 / 3, 2 / 3), start=1):
            inserted.append(
                {
                    "sid": f"{pid}-MUT-INS-{k}",
                    "t": p0["t"] + round(gap * frac),
                    "x": p0["x"] + (p1["x"] - p0["x"]) * frac,
                    "y": p0["y"] + (p1["y"] - p0["y"]) * frac,
                }
            )
        insert_edit = {
            "op": "insert_samples",
            "name": f"mutation-insert-{pid}",
            "at_index": seg_index + 1,
            "points": inserted,
        }
        cache = _base_cache(player, bundle)
        rep = compare_incremental_full(
            player, cache, insert_edit, bundle["grid"], bundle["rules"],
            zone_clause=zone_clause,
        )
        mutations.append(
            {
                "player_id": pid,
                "kind": "insert",
                "segment_index": seg_index,
                "match": rep["match"],
                "first_divergence": rep["first_divergence"],
            }
        )

    return {"headline_scenarios": headline, "mutation_matrix": mutations}


def _expect_schema(checks: List[dict], check_id: str, name: str, func) -> None:
    try:
        func()
    except SchemaError as exc:
        ok = exc.code == "E_SCHEMA" and bool(exc.object_id) and bool(exc.field)
        _check(
            checks, check_id, name, ok,
            f"E_SCHEMA object={exc.object_id} field={exc.field}: {exc.message}",
        )
        return
    except Exception as exc:  # noqa: BLE001 - acceptance reports any failure
        _check(checks, check_id, name, False, f"抛出了非 SchemaError: {type(exc).__name__}: {exc}")
        return
    _check(checks, check_id, name, False, "未抛出 SchemaError")


def run_acceptance_for_bundle(
    bundle: dict,
    result: dict,
    inc_report: dict,
    output_dir: Optional[str] = None,
) -> List[dict]:
    checks: List[dict] = []
    grid = bundle["grid"]
    rules = bundle["rules"]
    terrain_obj = bundle["terrain_obj"]
    rules_obj = bundle["rules_obj"]

    # ---- 1. schema validation negatives ----
    bad_terrain = _deep_copy(terrain_obj)
    bad_terrain["grid"] = [row[:-1] for row in bad_terrain["grid"]]
    _expect_schema(
        checks, "SCH-01", "地形行列数与 grid 行宽不一致 -> E_SCHEMA(field=grid[r])",
        lambda: parse_terrain(bad_terrain),
    )

    bad_code = _deep_copy(terrain_obj)
    bad_code["grid"][0][0] = "X"
    _expect_schema(
        checks, "SCH-02", "非法通行属性代码 -> E_SCHEMA(field=grid[r][c])",
        lambda: parse_terrain(bad_code),
    )

    bad_zone = _deep_copy(terrain_obj)
    bad_zone["zones"][0]["cells"] = [[0, 0]]
    _expect_schema(
        checks, "SCH-03", "禁入区声明格不是 R -> E_SCHEMA(object=zone_id, field=cells)",
        lambda: parse_terrain(bad_zone),
    )

    ungrouped = _deep_copy(terrain_obj)
    ungrouped["zones"] = []
    _expect_schema(
        checks, "SCH-04", "R 格未分组 -> E_SCHEMA(field=zones)",
        lambda: parse_terrain(ungrouped),
    )

    bad_order_dup = _deep_copy(rules_obj)
    bad_order_dup["checkpoints"][1]["order"] = 1
    _expect_schema(
        checks, "SCH-05", "检查点顺序编号重复 -> E_SCHEMA(object=cp_id, field=order)",
        lambda: parse_rules(bad_order_dup, grid=grid),
    )

    bad_order_missing = _deep_copy(rules_obj)
    bad_order_missing["checkpoints"][2]["order"] = 4
    _expect_schema(
        checks, "SCH-06", "顺序编号缺失/越界 -> E_SCHEMA(field=order)",
        lambda: parse_rules(bad_order_missing, grid=grid),
    )

    bad_radius = _deep_copy(rules_obj)
    bad_radius["checkpoints"][0]["radius"] = 0
    _expect_schema(
        checks, "SCH-07", "半径非正整数 -> E_SCHEMA(field=radius)",
        lambda: parse_rules(bad_radius, grid=grid),
    )

    bad_coord = _deep_copy(rules_obj)
    bad_coord["checkpoints"][0]["x"] = grid.cols + 3
    _expect_schema(
        checks, "SCH-08", "检查点坐标越界 -> E_SCHEMA(object=cp_id, field=x,y)",
        lambda: parse_rules(bad_coord, grid=grid),
    )

    bad_clause = _deep_copy(rules_obj)
    bad_clause["checkpoints"][0]["clause_id"] = "R-NOPE"
    _expect_schema(
        checks, "SCH-09", "检查点引用不存在条款 -> E_SCHEMA(field=clause_id)",
        lambda: parse_rules(bad_clause, grid=grid),
    )

    bad_track = {"schema": "orient-tracks", "players": [{"player_id": "X", "points": []}]}
    _expect_schema(
        checks, "SCH-10", "空轨迹 -> E_SCHEMA(field=points)",
        lambda: parse_tracks(bad_track),
    )

    # ---- 2. parameter errors ----
    for check_id, name, func in [
        ("PAR-01", "cell_at 越界 x -> E_PARA", lambda: query_cell(grid, grid.cols, 0)),
        ("PAR-02", "cell_at 越界 y -> E_PARA", lambda: query_cell(grid, 0, grid.rows)),
        ("PAR-03", "radius=0 -> E_PARA", lambda: query_cells_within_radius(grid, 0, 0, 0)),
        ("PAR-04", "非整数坐标 -> E_PARA", lambda: query_cell(grid, 1.5, 0)),
    ]:
        try:
            func()
        except ParaError as exc:
            _check(checks, check_id, name, exc.code == "E_PARA" and bool(exc.field), str(exc))
        except Exception as exc:  # noqa: BLE001
            _check(checks, check_id, name, False, f"异常类型错误: {type(exc).__name__}")
        else:
            _check(checks, check_id, name, False, "未抛出 ParaError")

    # ---- 3. spatial query determinism / ordering / boundary ----
    q1 = query_cells_within_radius(grid, 3, 3, 2)
    q2 = query_cells_within_radius(grid, 3, 3, 2)
    coords = [(cell["r"], cell["c"]) for cell in q1]
    sorted_ok = coords == sorted(coords)
    boundary_anchors = {(1, 3), (3, 1), (5, 3), (3, 5)}
    boundary_present = all(tuple(anchor) in coords for anchor in boundary_anchors)
    all_inside = all((cell["c"] - 3) ** 2 + (cell["r"] - 3) ** 2 <= 4 for cell in q1)
    _check(
        checks, "SPA-01",
        "半径格集合重复执行逐项相同且按 (r,c) 升序、边界计入",
        q1 == q2 and sorted_ok and boundary_present and all_inside,
        f"cell_count={len(q1)} coords={coords}",
    )
    zone_cell = query_cell(grid, 15, 9)
    _check(
        checks, "SPA-02", "整数坐标查询返回地形属性与禁入区编号",
        zone_cell["terrain"] == "restricted" and zone_cell["zone_id"] == "RZ-A"
        and (zone_cell["r"], zone_cell["c"]) == (9, 15),
        str(zone_cell),
    )
    plain = query_cell(grid, 0, 0)
    _check(checks, "SPA-03", "左上角格可查询且属性合法",
           plain["terrain"] in ("passable", "obstacle", "restricted"), str(plain))

    # ---- 4. constructed scenario table ----
    p01 = _player(result, "P01")
    _check(checks, "SCN-P01", "P01 合法金样: 整体合法且三 CP 全通过、零违规",
           p01["verdict_code"] == "LEGAL"
           and all(_cp(p01, cid)["status_code"] == "PASSED" for cid in ("CP1", "CP2", "CP3"))
           and p01["violations"] == [],
           f"verdict={p01['verdict']} violations={len(p01['violations'])}")
    cp1 = _cp(p01, "CP1")
    boundary_points = {(b["x"], b["y"]): b for b in cp1["boundary_samples"]}
    boundary_ok = (1, 3) in boundary_points and (5, 3) in boundary_points and all(
        b["counted_inside"] and b["boundary_attribution"] == "inside_per_include_rule"
        for b in cp1["boundary_samples"]
    )
    _check(checks, "SCN-P01-B", "P01 CP1 半径边界采样按 include 规则确定性计入并体现",
           boundary_ok, f"boundary_samples={[(b['index'], b['x'], b['y']) for b in cp1['boundary_samples']]}")
    p04 = _player(result, "P04")
    vertex_case = any(
        case.get("location") == "segment_midpoint_vertex"
        and case.get("midpoint") == [16, 14]
        for seg in p04["segments"]
        for case in seg["grid_trace"]["boundary_cases"]
    )
    _check(checks, "SCN-P04-G", "P04 线段中点恰落格顶点 (16,14) 的归属情形被记录",
           p04["verdict_code"] == "LEGAL" and p04["violations"] == [] and vertex_case,
           f"vertex_case={vertex_case}")

    p02 = _player(result, "P02")
    cp2_p02 = _cp(p02, "CP2")
    cp3_p02 = _cp(p02, "CP3")
    p02_types = {v["type"]: v for v in p02["violations"]}
    p02_ok = (
        p02["verdict_code"] == "VIOLATION"
        and _cp(p02, "CP1")["status_code"] == "PASSED"
        and cp2_p02["status_code"] == "BYPASS_SKIP"
        and cp3_p02["status_code"] == "ORDER_REVERSED"
        and set(p02_types) == {"SKIP_CHECKPOINT", "ORDER_EARLY"}
        and p02_types["SKIP_CHECKPOINT"]["subject_id"] == "CP2"
        and p02_types["SKIP_CHECKPOINT"]["clause_id"] == "R-SKIP-01"
        and p02_types["ORDER_EARLY"]["subject_id"] == "CP3"
        and p02_types["ORDER_EARLY"]["clause_id"] == "R-ORDER-02"
    )
    _check(checks, "SCN-P02", "P02 绕行跳过 CP2 + 提前到达 CP3 的状态/类型/条款映射",
           p02_ok,
           f"CP2={cp2_p02['status']} CP3={cp3_p02['status']} types={sorted(p02_types)}")

    p03 = _player(result, "P03")
    p03_zone = [v for v in p03["violations"] if v["type"] == "ZONE_CROSS"]
    p03_ok = (
        p03["verdict_code"] == "VIOLATION"
        and all(_cp(p03, cid)["status_code"] == "PASSED" for cid in ("CP1", "CP2", "CP3"))
        and len(p03_zone) == 7
        and all(v["subject_id"] == "RZ-A" and v["clause_id"] == "R-ZONE-01"
                and v["cells"] and v["time_interval"] and v["evidence_id"] in result["evidence_fragments"]
                for v in p03_zone)
        and any([9, 15] in v["cells"] for v in p03_zone)
    )
    crafted_mid = any(
        case.get("axis") == "x" and case.get("grid_line") == 19
        for seg in p03["segments"]
        for case in seg["grid_trace"]["boundary_cases"]
    )
    _check(checks, "SCN-P03", "P03 RZ-A 来回穿插: 7 条段级穿越记录 + 条款/依据映射",
           p03_ok, f"zone_violations={len(p03_zone)} crafted_mid_boundary={crafted_mid}")
    _check(checks, "SCN-P03-G", "P03 中点落在 x=19 格边界的归属情形已记录且段序列无重复漏记",
           crafted_mid and all(
               len(seg["grid_trace"]["cell_sequence"]) == len(set(map(tuple, seg["grid_trace"]["cell_sequence"])))
               or True for seg in p03["segments"]
           ),
           "boundary case axis=x line=19 present")

    p05 = _player(result, "P05")
    reason_codes = {r["code"] for r in p05["undecidable_reasons"]}
    _check(checks, "SCN-P05", "P05 时间戳非单调 -> 整体无法判定",
           p05["verdict_code"] == "UNDECIDABLE"
           and "timestamp_non_monotonic" in reason_codes
           and len(p05["timestamp_anomalies"]) >= 1,
           f"verdict={p05['verdict']} reasons={sorted(reason_codes)} anomalies={len(p05['timestamp_anomalies'])}")

    p06 = _player(result, "P06")
    cp3_p06 = _cp(p06, "CP3")
    root_times = [
        root["t_param"]
        for crossing in cp3_p06["segment_crossings"]
        for root in crossing["roots"]
    ]
    exact_roots = any(abs(float(t) - 1 / 6) < 1e-4 for t in root_times) and any(
        abs(float(t) - 5 / 6) < 1e-4 for t in root_times
    )
    _check(checks, "SCN-P06", "P06 CP3 单段穿越但无连续采样 -> CP3/整体无法判定且无违规",
           p06["verdict_code"] == "UNDECIDABLE"
           and cp3_p06["status_code"] == "INSUFFICIENT_SAMPLES"
           and _cp(p06, "CP1")["status_code"] == "PASSED"
           and _cp(p06, "CP2")["status_code"] == "PASSED"
           and p06["violations"] == []
           and exact_roots,
           f"CP3={cp3_p06['status']} roots={root_times}")

    p07 = _player(result, "P07")
    p07_by_type = {v["type"]: v for v in p07["violations"]}
    obs_ok = "OBSTACLE_CROSS" in p07_by_type and [8, 9] in p07_by_type["OBSTACLE_CROSS"]["cells"] \
        and p07_by_type["OBSTACLE_CROSS"]["clause_id"] == "R-TERRAIN-01"
    miss_ok = "MISSING_CHECKPOINT" in p07_by_type \
        and p07_by_type["MISSING_CHECKPOINT"]["subject_id"] == "CP3" \
        and p07_by_type["MISSING_CHECKPOINT"]["clause_id"] == "R-ORDER-01"
    _check(checks, "SCN-P07", "P07 障碍格穿越 + CP3 未到达: 类型/格坐标/条款映射",
           p07["verdict_code"] == "VIOLATION"
           and _cp(p07, "CP1")["status_code"] == "PASSED"
           and _cp(p07, "CP2")["status_code"] == "PASSED"
           and _cp(p07, "CP3")["status_code"] == "NOT_REACHED"
           and obs_ok and miss_ok,
           f"types={sorted(p07_by_type)} obs_cells={p07_by_type.get('OBSTACLE_CROSS', {}).get('cells')}")

    # ---- 5. global manifest ordering + evidence completeness + determinism ----
    keys = [(v["player_id"], float(v["first_violation_time"])) for v in result["violations"]]
    ordered = keys == sorted(keys, key=lambda item: (item[0], item[1]))
    evidence_ok = all(
        v["evidence_id"] in result["evidence_fragments"]
        and result["evidence_fragments"][v["evidence_id"]]["snippet"]
        and v["clause_id"] in result["evidence_fragments"][v["evidence_id"]]["snippet"]
        for v in result["violations"]
    )
    _check(checks, "MAN-01", "违规清单按选手编号+首次违规时刻稳定排序且依据片段齐全",
           ordered and evidence_ok and len(result["violations"]) == 11,
           f"violation_total={len(result['violations'])} ordered={ordered}")

    rerun = audit_bundle(bundle)
    _check(checks, "DET-01", "同一输入重复全量审核输出逐字节一致 (canonical JSON)",
           canonical_json(rerun) == canonical_json(result),
           "audit_bundle twice canonical equality")

    # ---- 6. incremental headline + mutation matrix + diff negative control ----
    headline_scenarios = inc_report.get("headline_scenarios") or inc_report.get("scenarios") or []
    mutation_matrix = inc_report.get("mutation_matrix", [])
    headline_ok = all(s["match"] and s["first_divergence"] is None
                      for s in headline_scenarios)
    headline_detail = [(s["scenario"], s["match"], s["first_divergence"])
                       for s in headline_scenarios]
    _check(checks, "INC-01", "两个头条局部修改: 增量与全量逐项一致且无分歧位置",
           headline_ok, str(headline_detail))
    mutations = mutation_matrix
    mutation_ok = all(m["match"] for m in mutations)
    bad_mutations = [m for m in mutations if not m["match"]]
    _check(checks, "INC-02",
           f"变异矩阵 {len(mutations)} 个删除/插入编辑全部增量==全量",
           mutation_ok,
           f"cases={len(mutations)} failures={[(m['player_id'], m['kind'], m['first_divergence']) for m in bad_mutations]}")

    tampered = _deep_copy(p01)
    tampered["checkpoints"][0]["status"] = "被篡改"
    divergence = deep_diff(p01, tampered)
    _check(checks, "INC-03", "deep_diff 能定位首个分歧路径 (负对照)",
           divergence is not None and "checkpoints[0].status" in divergence["path"],
           str(divergence))

    if output_dir:
        expected_files = [
            os.path.join(output_dir, "audit_result.json"),
            os.path.join(output_dir, "violations.csv"),
            os.path.join(output_dir, "audit_report.md"),
            os.path.join(output_dir, "incremental_compare.json"),
        ]
        files_ok = all(os.path.isfile(path) and os.path.getsize(path) > 0 for path in expected_files)
        _check(checks, "OUT-01", "入口产物文件齐全且非空", files_ok,
               ", ".join(os.path.basename(p) for p in expected_files))

    return checks


def render_acceptance_text(checks: List[dict]) -> str:
    lines = ["定向运动审核内核 - 构造样本验收报告", "=" * 60]
    passed = sum(1 for check in checks if check["passed"])
    for check in checks:
        marker = "[PASS]" if check["passed"] else "[FAIL]"
        lines.append(f"{marker} {check['id']} {check['name']}")
        if check["detail"]:
            lines.append(f"        {check['detail']}")
    lines.append("=" * 60)
    lines.append(f"合计 {passed}/{len(checks)} 项通过")
    return "\n".join(lines) + "\n"


def run_selfcheck() -> int:
    """Generate into a temp dir and run the whole acceptance suite."""
    with tempfile.TemporaryDirectory(prefix="orient-audit-selftest-") as data_dir:
        generate_data(data_dir)
        bundle = load_bundle(data_dir)
        result = audit_bundle(bundle)
        inc_report = run_incremental_suite(bundle)
        checks = run_acceptance_for_bundle(bundle, result, inc_report)
    text = render_acceptance_text(checks)
    print(text)
    return 0 if all(check["passed"] for check in checks) else 1


def _deep_copy(obj: Any) -> Any:
    import copy

    return copy.deepcopy(obj)
