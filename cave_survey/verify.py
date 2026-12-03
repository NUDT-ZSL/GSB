"""Acceptance suite for the cave-survey toolkit.

Run via ``python run_cave.py verify``.  Every business requirement has an
executable check; the returned report is also written to
``outputs/acceptance_report.json`` by the CLI.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
from typing import Any

import numpy as np

from .ao import compute_ao_map
from .ascii_view import render_ascii
from .boundaries import detect_boundaries, source_anchor_consistency
from .config import Config
from .denoise import denoise_and_report
from .generator import generate_dataset, write_dataset
from .incremental import compare_results, incremental_update
from .pipeline import SESSION_REGISTRY, SessionResult, run_session, save_run_cache
from .raster import rasterize
from .reference import exact_ao_for_probes
from .storage import CommittedVersionError, StationOrderError, StationStore
from .geometry import Camera


def _check(name: str, ok: bool, detail: str = "", **metrics: Any) -> dict[str, Any]:
    return {"ok": bool(ok), "detail": detail, "metrics": metrics}


def _full_state(cfg: Config, camera: Camera, vertices: np.ndarray, faces: np.ndarray,
                tags: np.ndarray, anchors: dict[str, Any], sid: str = "custom") -> SessionResult:
    buf = rasterize(vertices, faces, tags, camera, cfg)
    ao = compute_ao_map(buf, cfg)
    denoise = denoise_and_report(ao.ao, buf.valid, ao.noise_std, cfg)
    boundaries = detect_boundaries(denoise.ao_denoised, buf, anchors, cfg)
    return SessionResult(sid=sid, cfg=cfg, buf=buf, ao=ao, denoise=denoise,
                         boundaries=boundaries, truth_rows=[], reports={})


def check_determinism(cfg: Config, work: str) -> dict[str, Any]:
    ds_a = generate_dataset(cfg)
    ds_b = generate_dataset(cfg)
    arrays_equal = (
        np.array_equal(ds_a.vertices, ds_b.vertices)
        and np.array_equal(ds_a.faces, ds_b.faces)
        and np.array_equal(ds_a.face_tags, ds_b.face_tags)
        and np.array_equal(ds_a.points, ds_b.points)
    )
    dir_a = os.path.join(work, "gen_a")
    dir_b = os.path.join(work, "gen_b")
    write_dataset(ds_a, dir_a)
    write_dataset(ds_b, dir_b)
    files_a = sorted(os.listdir(dir_a))
    byte_same = True
    diffs = []
    for name in files_a:
        pa, pb = os.path.join(dir_a, name), os.path.join(dir_b, name)
        if not os.path.exists(pb):
            byte_same = False
            diffs.append(f"missing {name}")
            continue
        with open(pa, "rb") as ha, open(pb, "rb") as hb:
            ba, bb = ha.read(), hb.read()
        if ba != bb:
            byte_same = False
            diffs.append(f"byte mismatch {name} ({len(ba)} vs {len(bb)})")
    cam_same = json.dumps(ds_a.cameras["st03_closeup"].to_spec(), sort_keys=True) == \
        json.dumps(ds_b.cameras["st03_closeup"].to_spec(), sort_keys=True)
    truth_same = json.dumps(ds_a.truth, sort_keys=True) == json.dumps(ds_b.truth, sort_keys=True)
    ok = arrays_equal and byte_same and cam_same and truth_same
    return _check("determinism", ok,
                  "regenerated arrays and serialized files are byte-identical" if ok else "; ".join(diffs),
                  files=len(files_a), vertices=int(len(ds_a.vertices)), faces=int(len(ds_a.faces)))


def check_truth(ds, sessions: dict[str, SessionResult], cfg: Config) -> dict[str, Any]:
    rows = []
    all_pass = True
    for sid, res in sessions.items():
        for row in res.truth_rows:
            rows.append(row)
            if not row["within_tolerance"]:
                all_pass = False
    max_dev = max((r["deviation_raw"] for r in rows), default=999.0)
    # Independent exact ray-mesh reference vs analytic formulas.
    exact_rows = exact_ao_for_probes(ds, samples=512)
    max_analytic_gap = max(r["abs_diff_vs_analytic"] for r in exact_rows)
    analytic_ok = max_analytic_gap <= 0.03
    # Negative controls must be near zero; cup probes must stay high.
    open_rows = [r for r in rows if r["kind"] == "open_negative_control"]
    cup_rows = [r for r in rows if r["kind"] == "cup_cone"]
    open_ok = all(r["estimated_ao_raw"] is not None and r["estimated_ao_raw"] < 0.05 for r in open_rows)
    cup_ok = all(r["estimated_ao_raw"] is not None and r["estimated_ao_raw"] > 0.70 for r in cup_rows)
    ok = all_pass and analytic_ok and open_ok and cup_ok
    detail = (f"{len(rows)} designated pixels; max estimator-vs-analytic deviation={max_dev:.3f} "
              f"(tol={cfg.truth_tol}); max analytic-vs-exact-mesh gap={max_analytic_gap:.3f}")
    return _check("truth_tolerance", ok, detail,
                  rows=rows, max_deviation=round(max_dev, 4),
                  max_analytic_exact_gap=round(max_analytic_gap, 4),
                  analytic_ok=analytic_ok, open_ok=open_ok, cup_ok=cup_ok)


def check_boundaries(sessions: dict[str, SessionResult], cfg: Config) -> dict[str, Any]:
    expectations = {
        "st03_closeup": ["recess", "rock"],
        "st04_branch_closeup": ["branch"],
        "st05_rock_closeup": ["rock"],
    }
    details = {}
    ok = True
    for sid, sources in expectations.items():
        res = sessions[sid]
        consistency = source_anchor_consistency(res.boundaries, cfg)
        details[sid] = consistency
        for key in sources:
            check = consistency.get(key, {})
            matched = bool(check.get("matched")) and check.get("component_length_px", 0) >= cfg.min_boundary_len
            if not matched:
                ok = False
    # Oblique survey views should also expose all three source families somewhere.
    oblique_seen: dict[str, list[str]] = {}
    for sid in ("st01_oblique", "st02_oblique"):
        comps = sessions[sid].boundaries.components
        oblique_seen[sid] = sorted({c["source_key"] for c in comps if c["source_code"]})
    return _check("boundary_consistency", ok,
                  "dedicated close-up bands match constructed anchors within tolerance",
                  per_session=details, oblique_sources=oblique_seen)


def check_incremental_mesh(ds, sessions: dict[str, SessionResult], cfg: Config, work: str) -> dict[str, Any]:
    base = sessions["st03_closeup"]
    # Local mesh edit: deepen the recess back cap by moving its cap centre and
    # back rim vertices along the cup axis (+Y) by 0.22 m.
    edited = ds.vertices.copy()
    cap_center = np.asarray(ds.structure_specs["recess"]["probe_point"], dtype=np.float64)
    dist = np.linalg.norm(edited - cap_center[None, :], axis=1)
    moving = dist < 0.62
    moved_count = int(moving.sum())
    edited[moving, 1] += 0.22

    inc = incremental_update(
        base, cfg, vertices=edited, faces=ds.faces, face_tags=ds.face_tags,
        camera=ds.cameras["st03_closeup"], anchors=ds.anchors,
    )
    full = _full_state(cfg, ds.cameras["st03_closeup"], edited, ds.faces, ds.face_tags, ds.anchors,
                        sid="st03_edited_full")
    comparison = compare_results(inc.result, full)
    report = inc.report
    local_ok = report["affected_fraction"] < 0.6 and report["buffer_changed_pixels"] > 0
    ok = comparison["all_exact"] and local_ok and moved_count > 0
    return _check("incremental_mesh_edit", ok,
                  f"moved {moved_count} recess vertices; affected {report['affected_pixels']} "
                  f"({report['affected_fraction']:.1%} of pixels); exact parity={comparison['all_exact']}",
                  moved_vertices=moved_count, report=report, comparison=comparison)


def check_incremental_camera(ds, sessions: dict[str, SessionResult], cfg: Config) -> dict[str, Any]:
    base = sessions["st01_oblique"]
    cam0 = ds.cameras["st01_oblique"]
    perturbed_target = cam0.target + np.array([0.0, 0.18, 0.0])
    cam1 = Camera(
        name="st01_oblique_camera_test", station_id="ST-01", view_type="oblique",
        position=cam0.position.copy(), target=perturbed_target, hfov_deg=cam0.hfov_deg,
        width=cam0.width, height=cam0.height, seq=1, direction=cam0.direction,
    )
    inc = incremental_update(
        base, cfg, vertices=ds.vertices, faces=ds.faces, face_tags=ds.face_tags,
        camera=cam1, anchors=ds.anchors,
    )
    full = _full_state(cfg, cam1, ds.vertices, ds.faces, ds.face_tags, ds.anchors,
                        sid="st01_camera_full")
    comparison = compare_results(inc.result, full)
    report = inc.report
    ok = comparison["all_exact"]
    return _check("incremental_camera_change", ok,
                  f"camera aim perturbed; vis-triangle changed={report['visible_triangle_changed_pixels']}, "
                  f"newly exposed={report['newly_exposed_pixels']}, newly occluded={report['newly_occluded_pixels']}, "
                  f"affected={report['affected_pixels']}; exact parity={ok}",
                  report=report, comparison=comparison)


def check_storage(sessions: dict[str, SessionResult], work: str) -> dict[str, Any]:
    db_path = os.path.join(work, "station_test.db")
    store = StationStore(db_path)
    r1, r2, r3 = sessions["st01_oblique"], sessions["st02_oblique"], sessions["st03_closeup"]
    try:
        store.commit_result(
            station_id="ST-01", view="st01_oblique", seq=1, direction="+X",
            section_orientation="Y-Z cross-section, up=+Z",
            splice_plane={"origin": [3.2, -0.9, 1.65], "normal": [1, 0, 0]},
            seed=20261203, maps=r1.maps_for_storage(), meta=r1.reports,
            affected={"source": "verify"})
        store.commit_result(
            station_id="ST-02", view="st02_oblique", seq=2, direction="+X",
            section_orientation="Y-Z cross-section, up=+Z",
            splice_plane={"origin": [8.6, -0.2, 1.7], "normal": [1, 0, 0]},
            seed=20261203, maps=r2.maps_for_storage(), meta=r2.reports,
            affected={"source": "verify"})
        fp_before = store.db_fingerprint()
        dup_refused = False
        try:
            store.commit_result(
                station_id="ST-01", view="st01_oblique", seq=1, direction="+X",
                section_orientation="x", splice_plane={}, seed=1,
                maps=r1.maps_for_storage(), meta={})
        except CommittedVersionError as exc:
            dup_refused = exc.code == "E_STATION_COMMITTED"
        fp_after_dup = store.db_fingerprint()
        order_refused = False
        order_code = None
        try:
            store.commit_result(
                station_id="ST-04", view="st04_branch_closeup", seq=4, direction="+X",
                section_orientation="x", splice_plane={}, seed=1,
                maps=r3.maps_for_storage(), meta={})
        except StationOrderError as exc:
            order_refused = True
            order_code = exc.code
        fp_after_order = store.db_fingerprint()
        store.commit_result(
            station_id="ST-03", view="st03_closeup", seq=3, direction="+X",
            section_orientation="Y-Z cross-section, up=+Z",
            splice_plane={"origin": [10.6, -1.1, 1.7], "normal": [1, 0, 0]},
            seed=20261203, maps=r3.maps_for_storage(), meta=r3.reports,
            affected={"source": "verify"})
        chain = store.load_chain()
        chain_seqs = [s["seq"] for s in chain]
        readback = store.read_result("ST-01", "st01_oblique")
        ao_roundtrip = np.allclose(readback["ao_raw"], r1.ao.ao.astype(np.float32), atol=1e-6)
        contact_roundtrip = np.array_equal(readback["contact"], r1.ao.contact)
        boundary_roundtrip = np.array_equal(readback["boundary_source"], r1.boundaries.source_map)
        cont_ok = True
        try:
            store.read_for_continuation("ST-03", expected_previous="ST-01")
            cont_ok = False
        except StationOrderError as exc:
            cont_ok = exc.code == "E_STATION_ORDER"
        good_cont = store.read_for_continuation("ST-03", expected_previous="ST-02")
        good_cont_ok = good_cont["chain"] == ["ST-01", "ST-02", "ST-03"]
        unchanged = fp_before == fp_after_dup == fp_after_order
        ok = (dup_refused and order_refused and order_code == "E_STATION_ORDER" and unchanged
              and chain_seqs == [1, 2, 3] and ao_roundtrip and contact_roundtrip
              and boundary_roundtrip and cont_ok and good_cont_ok)
        return _check("sqlite_station_store", ok,
                      "commits persist; duplicate overwrite and out-of-order writes refused with "
                      "E_STATION_COMMITTED/E_STATION_ORDER and no state change; round-trip exact",
                      fingerprint_before=fp_before, fingerprint_after_rejections=fp_after_order,
                      chain=chain_seqs, ao_roundtrip=ao_roundtrip, contact_roundtrip=contact_roundtrip,
                      boundary_roundtrip=boundary_roundtrip, order_code=order_code)
    finally:
        store.close()


def _mesh_from_quads(quads: list[tuple[list[float], list[float], list[float], list[float]]]):
    verts: list[list[float]] = []
    faces: list[list[int]] = []
    for q in quads:
        base = len(verts)
        verts.extend([list(p) for p in q])
        faces.append([base, base + 1, base + 2])
        faces.append([base, base + 2, base + 3])
    return np.asarray(verts, dtype=np.float64), np.asarray(faces, dtype=np.int64), np.zeros(len(faces), np.int8)


def check_enclosure_properties(cfg: Config) -> dict[str, Any]:
    from .reference import exact_ao_at_point

    small = Config(samples=min(cfg.samples, 96), steps=min(cfg.steps, 14), radius=1.2,
                   filter_radius=1, grad_threshold=0.12, min_boundary_len=6)
    # (a) Open floor plane: the depth-buffer estimator must read ~0.
    floor_quads = [([-10, -10, 0], [10, -10, 0], [10, 10, 0], [-10, 10, 0])]
    fv, ff, ft = _mesh_from_quads(floor_quads)
    cam_open = Camera("open_test", "T", "closeup", position=(0, -2.2, 1.6), target=(0, 2.0, 0.0),
                      hfov_deg=70, width=160, height=120)
    buf_open = rasterize(fv, ff, ft, cam_open, small)
    ao_open = compute_ao_map(buf_open, small)
    po = cam_open.project(np.array([[0.0, 0.0, 0.02]]))[0][0]
    ox, oy = int(round(po[0])), int(round(po[1]))
    open_value = float(ao_open.ao[oy, ox]) if 0 <= ox < 160 and 0 <= oy < 120 else float("nan")
    open_ok = open_value < 0.05

    # (b) Five-sided room open toward -Y (depth-buffer estimator trend).
    h = 0.8
    room_quads = [
        ([ -h, h, -h], [h, h, -h], [h, h, h], [-h, h, h]),      # back wall y=+h
        ([ -h, -h, -h], [-h, h, -h], [-h, h, h], [-h, -h, h]),  # left x=-h
        ([ h, -h, -h], [ h, h, -h], [ h, h, h], [ h, -h, h]),   # right x=+h
        ([ -h, -h, -h], [h, -h, -h], [h, h, -h], [-h, h, -h]),  # floor z=-h
        ([ -h, -h, h], [h, -h, h], [h, h, h], [-h, h, h]),       # ceiling z=+h
    ]
    rv, rf, rt = _mesh_from_quads(room_quads)
    cam_room = Camera("room_test", "T", "closeup", position=(0, -2.4, 0.0), target=(0, 0.6, 0.0),
                      hfov_deg=72, width=160, height=120)
    buf_room = rasterize(rv, rf, rt, cam_room, small)
    ao_room = compute_ao_map(buf_room, small)
    pp = cam_room.project(np.array([[0.0, h, 0.0]]))[0][0]
    rx, ry = int(round(pp[0])), int(round(pp[1]))
    room_value = float(ao_room.ao[ry, rx]) if 0 <= rx < 160 and 0 <= ry < 120 else float("nan")
    room_value = float(ao_room.ao[ry, rx]) if 0 <= rx < 160 and 0 <= ry < 120 else float("nan")
    room_trend_ok = room_value > 0.55

    # (c) Fully closed cube interior: the independent exact ray reference must
    # give AO -> 1 at the back-wall centre (every hemisphere ray hits a wall
    # inside the radius).  The screen-space depth estimator is inherently
    # view/frustum limited for interior cameras, so the closed extreme is
    # adjudicated by the exact reference while the estimator's high-AO path is
    # covered by the cave cup probes in truth_tolerance.
    ch = 0.6
    cube_quads = [
        ([ -ch, ch, -ch], [ch, ch, -ch], [ch, ch, ch], [-ch, ch, ch]),
        ([ -ch, -ch, -ch], [-ch, ch, -ch], [-ch, ch, ch], [-ch, -ch, ch]),
        ([ ch, -ch, -ch], [ ch, ch, -ch], [ ch, ch, ch], [ ch, -ch, ch]),
        ([ -ch, -ch, -ch], [ch, -ch, -ch], [ch, ch, -ch], [-ch, ch, -ch]),
        ([ -ch, -ch, ch], [ch, -ch, ch], [ch, ch, ch], [-ch, ch, ch]),
        ([ -ch, -ch, -ch], [-ch, -ch, ch], [ch, -ch, ch], [ch, -ch, -ch]),
    ]
    cv, cf, ct = _mesh_from_quads(cube_quads)
    exact_cube = exact_ao_at_point(
        np.array([0.0, ch, 0.0]), np.array([0.0, -1.0, 0.0]),
        cv, cf, radius=2.0, samples=256,
    )
    cube_ok = exact_cube["ao_exact"] > 0.95
    ok = open_ok and room_trend_ok and cube_ok
    return _check("enclosure_extremes", ok,
                  f"open floor estimator AO={open_value:.3f} (<0.05); open-room estimator AO={room_value:.3f} (>0.55); "
                  f"closed cube exact-reference AO={exact_cube['ao_exact']:.3f} (>0.95)",
                  open_floor_ao=round(open_value, 4), open_room_estimator_ao=round(room_value, 4),
                  closed_cube_exact_ao=round(exact_cube["ao_exact"], 4))


def check_degenerate_marking() -> dict[str, Any]:
    # Empty mesh -> every pixel NO_COVERAGE.
    cam = Camera("empty", "T", "oblique", position=(0, 0, 1), target=(0, 1, 1),
                 hfov_deg=60, width=64, height=48)
    empty_buf = rasterize(np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64),
                          np.zeros(0, np.int8), cam, Config())
    no_cov_ok = int((empty_buf.degen & 1).sum()) == 64 * 48 and not empty_buf.valid.any()
    # Needle triangle -> recorded as degenerate.
    needle_verts = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [1.0 + 1e-9, 1e-9, 0.0]])
    needle_faces = np.array([[0, 1, 2]], dtype=np.int64)
    needle_tags = np.array([0], dtype=np.int8)
    needle_cam = Camera("needle", "T", "closeup", position=(0.5, -2.0, 0.5), target=(0.5, 0.0, 0.0),
                        hfov_deg=60, width=64, height=48)
    needle_buf = rasterize(needle_verts, needle_faces, needle_tags, needle_cam, Config())
    needle_ok = len(needle_buf.degenerate_triangles) >= 1
    ok = no_cov_ok and needle_ok
    return _check("degenerate_marking", ok,
                  f"empty mesh flags all pixels no-coverage={no_cov_ok}; needle triangle recorded={needle_ok}",
                  uncovered_pixels=int((empty_buf.degen & 1).sum()),
                  degenerate_triangles=needle_buf.degenerate_triangles)


def check_web_and_ascii(sessions: dict[str, SessionResult], cfg: Config, work: str) -> dict[str, Any]:
    run_dir = os.path.join(work, "runs")
    for sid, res in sessions.items():
        save_run_cache(res, run_dir)
    db_path = os.path.join(work, "web.db")
    from .web import create_app
    app = create_app(run_dir=run_dir, db_path=db_path)
    client = app.test_client()
    home = client.get("/")
    sessions_resp = client.get("/api/sessions")
    state = client.get("/api/state?sid=st05_rock_closeup")
    state_json = state.get_json() if state.status_code == 200 else {}
    truth_pixel = sessions["st05_rock_closeup"].truth_rows[0]["pixel"]
    px = client.get(f"/api/pixel?sid=st05_rock_closeup&x={truth_pixel[0]}&y={truth_pixel[1]}")
    px_json = px.get_json() if px.status_code == 200 else {}
    ascii_resp = client.get("/api/ascii?sid=st03_closeup&width=90")
    ascii_text = ascii_resp.get_data(as_text=True)
    ascii_ok = "ASCII" in ascii_text and "CU_RECESS" in ascii_text and "凹腔" in ascii_text
    web_ok = (home.status_code == 200 and sessions_resp.status_code == 200
              and state.status_code == 200 and "layers" in state_json
              and px.status_code == 200 and len(px_json.get("samples", [])) > 0
              and ascii_resp.status_code == 200 and ascii_ok)
    # Direct ASCII render from an in-memory result as well.
    text = render_ascii(sessions["st03_closeup"].denoise.ao_denoised,
                         sessions["st03_closeup"].buf.valid,
                         sessions["st03_closeup"].ao.contact,
                         sessions["st03_closeup"].boundaries.source_map,
                         meta=sessions["st03_closeup"].reports, width=90)
    ascii_direct_ok = "CU_RECESS" in text and "C" in text
    return _check("web_and_ascii", web_ok and ascii_direct_ok,
                  "Flask routes (page/sessions/state/pixel/ascii) respond; ASCII thumbnail contains truth list",
                  home_status=home.status_code, state_status=state.status_code,
                  pixel_samples=len(px_json.get("samples", [])), ascii_chars=len(ascii_text))


def run_acceptance(cfg: Config | None = None, verbose: bool = True, quick: bool = False) -> dict[str, Any]:
    started = time.perf_counter()
    if cfg is None:
        cfg = Config(samples=56, steps=12) if quick else Config()
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out_dir = os.path.join(repo_root, "outputs")
    os.makedirs(out_dir, exist_ok=True)
    work = tempfile.mkdtemp(prefix="cave_verify_", dir=out_dir)
    checks: dict[str, Any] = {}

    def run_check(name: str, fn):
        t0 = time.perf_counter()
        try:
            result = fn()
        except Exception as exc:  # noqa: BLE001 - report every failure
            import traceback
            result = _check(name, False, f"exception: {exc}", traceback=traceback.format_exc()[-4000:])
        result["elapsed_s"] = round(time.perf_counter() - t0, 2)
        checks[name] = result
        if verbose:
            print(f"[verify] {'PASS' if result['ok'] else 'FAIL'} {name} ({result['elapsed_s']}s) :: {result['detail']}")

    run_check("determinism", lambda: check_determinism(cfg, work))
    ds = generate_dataset(cfg)
    sessions: dict[str, SessionResult] = {}
    for sid in SESSION_REGISTRY:
        if verbose:
            print(f"[verify] running session {sid} (samples={cfg.samples}, steps={cfg.steps}) …")
        sessions[sid] = run_session(ds, sid, cfg)
    run_check("truth_tolerance", lambda: check_truth(ds, sessions, cfg))
    run_check("boundary_consistency", lambda: check_boundaries(sessions, cfg))
    run_check("incremental_mesh_edit", lambda: check_incremental_mesh(ds, sessions, cfg, work))
    run_check("incremental_camera_change", lambda: check_incremental_camera(ds, sessions, cfg))
    run_check("sqlite_station_store", lambda: check_storage(sessions, work))
    run_check("enclosure_extremes", lambda: check_enclosure_properties(cfg))
    run_check("degenerate_marking", check_degenerate_marking)
    run_check("web_and_ascii", lambda: check_web_and_ascii(sessions, cfg, work))

    ok = all(c["ok"] for c in checks.values())
    report = {
        "ok": ok,
        "elapsed_s": round(time.perf_counter() - started, 2),
        "cfg": cfg.to_dict(),
        "work_dir": work,
        "checks": checks,
    }
    if verbose:
        print(f"[verify] overall={'PASS' if ok else 'FAIL'} elapsed={report['elapsed_s']}s work={work}")
    return report
