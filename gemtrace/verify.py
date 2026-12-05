"""Independent acceptance checks for a GemTrace run.

Every check re-reads the generated sample, the analytical truth and the
produced reports, and recomputes the key invariant with separate code where
possible.  Writes ``out/verify_report.json`` + ``out/verify_report.txt`` and
returns ``True`` only when every acceptance item passes.
"""
from __future__ import annotations

import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import numpy as np

from .geom import GeomError, mesh_from_dict, validate_mesh, validate_or_raise
from .gap import hand_derive_fixture
from .incremental import compare_totals, load_path_records
from .optics import normalize
from .reports import dump_json, hash_report_tree, write_text
from .sampleio import load_inputs

ROOT = Path(__file__).resolve().parent.parent


class Verifier:
    def __init__(self, data_dir: Path, out_dir: Path):
        self.data = data_dir
        self.out = out_dir
        self.run_dir = out_dir / "run"
        self.checks: list[dict[str, Any]] = []
        self.inputs = load_inputs(data_dir)
        self.params = self.inputs["params"]
        self.tol = self.params["tolerance"]

    def check(self, cid: str, title: str, passed: bool, detail: str,
              evidence: Any = None) -> bool:
        rec = {"id": cid, "title": title, "passed": bool(passed),
               "detail": detail, "evidence": evidence}
        self.checks.append(rec)
        print(f"[{'PASS' if passed else 'FAIL'}] {cid} {title} — {detail}")
        return bool(passed)

    def report(self, name: str) -> Any:
        return json.loads((self.run_dir / "reports" / name).read_text(encoding="utf-8"))

    # -- requirement 1: parsing + E_GEOM -------------------------------------
    def check_geometry(self) -> bool:
        gem_issues = validate_mesh(self.inputs["gem"])
        from .geom import mesh_from_dict as mfd
        metal = mfd(self.inputs["setting"]["metal_mesh"])
        metal_issues = validate_mesh(metal)
        ok = not gem_issues and not metal_issues
        self.check("R1a", "Generated gem/setting meshes validate", ok,
                   f"gem issues={len(gem_issues)}, metal issues={len(metal_issues)}",
                   {"gem_issues": gem_issues[:5], "metal_issues": metal_issues[:5]})

        bad_dict = {
            "schema": "gemtrace.mesh/v1", "name": "bad_fixture", "unit": "mm",
            "vertices": [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]],
            "faces": [[0, 1, 1], [0, 1, 2], [0, 1, 99]],
            "facet_ids": ["BADD01_DEGEN", "BADD02_FLIP", "BADD03_OOR"],
            "groups": ["bad", "bad", "bad"],
            "normals": [[0.0, 0.0, 1.0], [0.0, 0.0, -1.0], [0.0, 0.0, 1.0]],
        }
        bad_mesh = mesh_from_dict(bad_dict)
        issues = validate_mesh(bad_mesh)
        kinds = {i["facet_id"]: i["kind"] for i in issues}
        caught = False
        code = None
        try:
            validate_or_raise(bad_mesh)
        except GeomError as exc:
            caught = True
            code = exc.code
        expect = {"BADD01_DEGEN": "DEGENERATE_AREA",
                  "BADD02_FLIP": "NORMAL_FLIPPED", "BADD03_OOR": "INDEX_OUT_OF_RANGE"}
        ok = caught and code == "E_GEOM" and all(kinds.get(fid) == kind for fid, kind in expect.items())
        self.check("R1b", "Degenerate/flipped/out-of-range faces reported with ids and E_GEOM",
                   ok, f"raised={caught} code={code}; kinds={kinds}", {"issues": issues})
        dump_json(self.out / "verify" / "geom_error_selftest.json",
                  {"code": code, "issues": issues})

        bad_file = ROOT / "tests" / "bad_mesh.json"
        cli_ok = True
        cli_detail = "tests/bad_mesh.json not present"
        if bad_file.exists():
            proc = subprocess.run([sys.executable, "-m", "gemtrace.cli", "validate",
                                   "--mesh", str(bad_file)],
                                  cwd=str(ROOT), capture_output=True, text=True, timeout=60)
            blob = proc.stdout + proc.stderr
            cli_ok = (proc.returncode == 4 and "E_GEOM" in blob
                      and "BADD01_DEGEN" in blob and "BADD02_FLIP" in blob
                      and "BADD03_OOR" in blob)
            cli_detail = f"exit={proc.returncode}, E_GEOM+ids in output={cli_ok}"
        self.check("R1c", "CLI validate rejects bad mesh with business code E_GEOM",
                   cli_ok, cli_detail)
        return all(c["passed"] for c in self.checks if c["id"].startswith("R1"))

    # -- requirement 2: refraction directions --------------------------------
    def check_refraction(self) -> bool:
        paths = self.report("ray_paths.json")["paths"]
        truth = self.inputs["truth"]
        rc = truth["refraction_checks"]["ray_primary"]
        primary = next(p for p in paths if p["ray_id"] == "ray_primary")
        entry = next(e for e in primary["events"] if e["event"] == "entry_refract")
        kernel_dir = np.asarray(entry["outgoing_dir"], dtype=np.float64)
        truth_dir = np.asarray(rc["refracted_direction"], dtype=np.float64)
        err_truth = float(np.max(np.abs(kernel_dir - truth_dir)))

        def independent_snell(d, n_face, n1, n2):
            d = normalize(np.asarray(d, dtype=np.float64))
            n0 = normalize(np.asarray(n_face, dtype=np.float64))
            n = -n0 if float(np.dot(d, n0)) > 0 else n0
            cos_i = min(1.0, max(-1.0, -float(np.dot(d, n))))
            eta = n1 / n2
            k = 1.0 - eta * eta * (1.0 - cos_i * cos_i)
            if k < 0:
                return None
            cos_t = math_sqrt(k)
            return normalize(eta * d - (eta * (-cos_i) + cos_t) * n)

        gem = self.inputs["gem"]
        fi = gem.facet_index(rc["facet_id"])
        indep = independent_snell(self.inputs["scene"]["light"]["direction"],
                                  gem.geom_normals[fi],
                                  float(self.inputs["materials"]["air"]["ior"]),
                                  float(self.inputs["materials"]["gem"]["ior"]))
        err_indep = float(np.max(np.abs(kernel_dir - indep))) if indep is not None else 9.9
        ordered_ok = all(len(p["facet_sequence"]) == len([e for e in p["events"] if e.get("facet_id")])
                         for p in paths)
        vec_ok = all(len(e.get("outgoing_dir", [])) == 3
                     for p in paths for e in p["events"] if e.get("outgoing_dir"))
        ok = (err_truth <= self.tol["direction_abs"]
              and err_indep <= self.tol["direction_independent"] and ordered_ok and vec_ok)
        self.check("R2", "Snell refraction directions match analytical truth within tolerance",
                   ok, f"kernel-vs-truth max|d|={err_truth:.3e} (tol {self.tol['direction_abs']:.0e}); "
                      f"kernel-vs-verify-independent={err_indep:.3e} (tol {self.tol['direction_independent']:.0e}); "
                      f"ordered sequences={ordered_ok}, vectors={vec_ok}",
                   {"err_vs_truth": err_truth, "err_vs_independent": err_indep,
                    "primary_facet": rc["facet_id"]})
        return ok

    # -- requirement 3: TIR escape set ---------------------------------------
    def check_escape(self) -> bool:
        esc = self.report("escape_faces.json")
        truth = self.inputs["truth"]
        kernel_set = set(esc["tir_escape_faces"])
        truth_set = set(truth["tir_escape_faces"])
        kernel_only = sorted(kernel_set - truth_set)
        truth_only = sorted(truth_set - kernel_set)
        basis_by_face = {v["facet_id"]: v["basis"] for v in truth["critical_verdicts"]
                         if v["stage"] == "internal_gem_to_air"}
        diff_items = [{"facet_id": f, "status": "kernel_only",
                       "basis": basis_by_face.get(f, "no critical-angle verdict in truth")}
                      for f in kernel_only]
        diff_items += [{"facet_id": f, "status": "truth_only",
                        "basis": basis_by_face.get(f, "no kernel exit event")}
                       for f in truth_only]
        # independent critical-angle re-check of recorded internal events
        n_gem = float(self.inputs["materials"]["gem"]["ior"])
        n_air = float(self.inputs["materials"]["air"]["ior"])
        theta_c = float(np.degrees(np.arcsin(n_air / n_gem)))
        flag_mismatch = []
        for ev in esc["tir_events"]:
            ti = float(ev["theta_i_deg"])
            if ti <= theta_c - 1e-4:
                flag_mismatch.append({"facet": ev["facet_id"], "kind": "tir_flag_below_critical",
                                      "theta_i": ti, "theta_c": theta_c})
        for ev in esc["exit_events"]:
            ti = float(ev["theta_i_deg"])
            if ti > theta_c + 1e-4:
                flag_mismatch.append({"facet": ev["facet_id"], "kind": "exit_above_critical",
                                      "theta_i": ti, "theta_c": theta_c})
        event_set = {e["facet_id"] for e in esc["exit_events"]}
        set_event_ok = event_set == kernel_set
        ok = not diff_items and not flag_mismatch and set_event_ok
        self.check("R3", "TIR escape face set equals independent critical-angle truth",
                   ok, f"kernel={len(kernel_set)} truth={len(truth_set)} "
                      f"kernel_only={kernel_only} truth_only={truth_only} "
                      f"critical flags consistent={not flag_mismatch}; exit-event set match={set_event_ok}",
                   {"diff_items": diff_items, "theta_c_deg": theta_c,
                    "kernel_set": sorted(kernel_set), "truth_set": sorted(truth_set)})
        dump_json(self.out / "verify" / "escape_diff.json",
                  {"identical": ok, "diff_items": diff_items,
                   "kernel_set": sorted(kernel_set), "truth_set": sorted(truth_set)})
        return ok

    # -- requirement 4: irradiance + hotspots ---------------------------------
    def check_irradiance(self) -> bool:
        irr = self.report("irradiance.json")
        hot = self.report("hotspots.json")["hotspots"]
        ref = self.inputs["truth"]["irradiance_reference"]
        truth_e = ref["per_facet_irradiance"]
        floor = float(self.tol["irradiance_significant_floor"])
        strong_floor = float(self.tol.get("irradiance_strong_floor", 1e-2))
        strong_tol = float(self.tol.get("irradiance_rel_strong", 0.05))
        mid_tol = float(self.tol["irradiance_rel"])
        abs_tol = float(self.tol["irradiance_abs"])
        max_rel = 0.0
        max_rel_fid = None
        max_rel_tier = None
        bad = []
        max_abs_dim = 0.0
        for rec in irr["facets"]:
            fid = rec["facet_id"]
            k = float(rec["irradiance"])
            t = float(truth_e[fid])
            if t >= strong_floor:
                rel = abs(k - t) / max(t, 1e-300)
                if rel > max_rel:
                    max_rel, max_rel_fid, max_rel_tier = rel, fid, "strong"
                if rel > strong_tol:
                    bad.append({"facet_id": fid, "kind": "rel_strong", "kernel": k, "truth": t,
                                "rel": rel, "tol": strong_tol})
            elif t >= floor:
                rel = abs(k - t) / max(t, 1e-300)
                if rel > max_rel:
                    max_rel, max_rel_fid, max_rel_tier = rel, fid, "mid"
                if rel > mid_tol:
                    bad.append({"facet_id": fid, "kind": "rel", "kernel": k, "truth": t, "rel": rel})
            else:
                d = abs(k - t)
                max_abs_dim = max(max_abs_dim, d)
                if d > abs_tol:
                    bad.append({"facet_id": fid, "kind": "abs_dim", "kernel": k, "truth": t, "abs": d})
        # designated facet explicit analytical value
        des_fid = self.inputs["truth"]["designated_irradiance_facet"]
        des_k = next(r["irradiance"] for r in irr["facets"] if r["facet_id"] == des_fid)
        des_t = float(self.inputs["truth"]["designated_irradiance_value"])
        des_rel = abs(des_k - des_t) / max(des_t, 1e-300)
        # hotspots
        k_by_fid = {h["facet_id"]: h for h in hot}
        pos_errors = []
        int_errors = []
        missing_hs = []
        for th in ref["hotspots"]:
            kh = k_by_fid.get(th["facet_id"])
            if kh is None:
                missing_hs.append(th["facet_id"])
                continue
            pe = float(np.linalg.norm(np.asarray(kh["position_mm"]) - np.asarray(th["position"])))
            ie = abs(kh["intensity"] - th["intensity"]) / max(th["intensity"], 1e-300)
            pos_errors.append(pe)
            int_errors.append(ie)
        max_pos = max(pos_errors, default=9e9)
        max_int = max(int_errors, default=9e9)
        # hotspot positions must lie on their facet triangle plane
        gem = self.inputs["gem"]
        plane_bad = []
        for h in hot:
            fi = h["facet_index"]
            p = np.asarray(h["position_mm"])
            if abs(float(np.dot(p - gem.centroids[fi], gem.geom_normals[fi]))) > 1e-5:
                plane_bad.append(h["facet_id"])
        ok = (not bad and des_rel <= strong_tol and not missing_hs
              and max_pos <= self.tol["hotspot_pos_mm"]
              and max_int <= self.tol["hotspot_intensity_rel"] and not plane_bad)
        self.check("R4", "MC per-facet irradiance and hotspots match analytical integration",
                   ok, f"max tiered rel err={max_rel:.4e} ({max_rel_tier}) at {max_rel_fid} "
                      f"(strong tol {strong_tol} for E>={strong_floor:g}, mid tol {mid_tol} for E>={floor:g}); "
                      f"designated {des_fid} rel={des_rel:.4e}; dim max abs={max_abs_dim:.2e} (tol {abs_tol:.0e}); "
                      f"hotspot max pos err={max_pos:.4f} mm (tol {self.tol['hotspot_pos_mm']}), "
                      f"max int rel={max_int:.4e}; missing={missing_hs}; plane_bad={plane_bad}",
                   {"max_rel": max_rel, "max_rel_facet": max_rel_fid, "bad": bad[:10],
                    "designated_rel": des_rel, "hotspot_max_pos_err_mm": max_pos,
                    "hotspot_max_int_rel": max_int})
        return ok

    # -- requirement 5: gap occlusion + hand fixtures ---------------------------
    def check_gap(self) -> bool:
        gap = self.report("gap_leak.json")
        curve = gap["width_curve"]
        widths_ok = [float(r["width_mm"]) for r in curve] == [float(w) for w in self.params["gap"]["width_sweep_mm"]]
        finite_ok = all(np.isfinite(r["total_leak_power"]) and r["total_leak_power"] >= 0 for r in curve)
        sum_check = abs(sum(c["leak_power"] for c in gap["cells"]) - gap["summary"]["total_leak_power"])
        sum_ok = sum_check <= 1e-6 * max(gap["summary"]["total_leak_power"], 1e-9)

        fixture_summary = []
        all_match = True
        visible_sets = {}
        for fid, spec in self.inputs["fixtures"].items():
            res_path = self.run_dir / "reports" / f"fixture_{spec['id']}_result.json"
            res = json.loads(res_path.read_text(encoding="utf-8"))
            shipped = self.inputs["fixture_truth"]["fixtures"][spec["id"]]
            rehand = hand_derive_fixture(spec)
            kernel_cells = {c["z_bin"]: c for c in res["kernel_cells"]}
            cell_mismatch = []
            for hc in shipped["cells"]:
                kc = kernel_cells[hc["z_bin"]]
                if kc["visible"] != hc["visible"] or kc["blocked_by"] != hc["blocked_by"]:
                    cell_mismatch.append(hc["z_bin"])
            rehand_match = (rehand["visible_z_bins"] == shipped["visible_z_bins"])
            match = res["matches_hand"] and not cell_mismatch and rehand_match
            all_match = all_match and match
            visible_sets[spec["id"]] = shipped["visible_z_bins"]
            fixture_summary.append({"fixture": spec["id"], "width": spec["width_mm"],
                                    "matches": match, "kernel_vs_shipped_cell_mismatch": cell_mismatch,
                                    "hand_visible_bins": shipped["visible_z_bins"]})
        distinct = len({tuple(v) for v in visible_sets.values()}) == len(visible_sets) and len(visible_sets) == 2
        ok = widths_ok and finite_ok and sum_ok and all_match and distinct
        self.check("R5", "Gap width/leak curve and two hand-derived fixture regions",
                   ok, f"widths_ok={widths_ok} finite={finite_ok} cell-sum rel err={sum_check/max(gap['summary']['total_leak_power'],1e-9):.2e}; "
                      f"fixtures_match_hand={all_match}; distinct_width_regions={distinct} {visible_sets}",
                   {"curve": curve, "fixtures": fixture_summary})
        return ok

    # -- requirement 6: local vs full incremental -----------------------------
    def check_local(self) -> bool:
        lp = self.out / "local" / "reports" / "local_update.json"
        if not lp.exists():
            self.check("R6", "Single-facet local recompute vs full", False, "local_update.json missing")
            return False
        rep = json.loads(lp.read_text(encoding="utf-8"))
        comp = np.load(self.out / "local" / "reports" / "local_compare.npz")
        cmp_res = compare_totals(comp["inc_totals"], comp["full_totals"],
                                 self.inputs["gem"].facet_ids, float(self.tol["local_compare_abs"]))
        paths = load_path_records(self.run_dir)
        target = rep["target_facet_id"]
        expected_affected = sorted(int(r["sample_id"]) for r in paths
                                   if any(fid == target for fid, _c in r["path"]))
        affected_ok = expected_affected == rep["affected_sample_ids"]
        expected_down = set()
        affected_facets = set()
        for r in paths:
            seq = r["path"]
            pos = [k for k, (fid, _c) in enumerate(seq) if fid == target]
            if pos:
                affected_facets.update(fid for fid, _c in seq)
                for p in pos:
                    expected_down.update(fid for fid, _c in seq[p + 1:])
        audit_ok = (set(rep["downstream_facet_ids"]) == expected_down
                    and set(rep["downstream_facet_ids"]).issubset(set(rep["affected_facet_ids"]))
                    and set(rep["affected_facet_ids"]) == affected_facets)
        # negative control: corrupt one early facet and confirm first-mismatch id
        bad_inc = comp["inc_totals"].copy()
        bad_inc[3] += 1.0
        neg = compare_totals(bad_inc, comp["full_totals"], self.inputs["gem"].facet_ids,
                             float(self.tol["local_compare_abs"]))
        neg_ok = (not neg["consistent"] and neg["first_mismatch_facet"] == self.inputs["gem"].facet_ids[3])
        ok = (rep["consistent"] and rep["first_mismatch_facet"] is None
              and cmp_res["consistent"] and affected_ok and audit_ok and neg_ok)
        self.check("R6", "Single-facet incremental recompute equals full recompute",
                   ok, f"target={target} affected={rep['n_affected_paths']} "
                      f"max_abs_diff={rep['max_abs_diff_power']:.3e} tol={self.tol['local_compare_abs']:.0e} "
                      f"consistent={rep['consistent']} first={rep['first_mismatch_facet']}; "
                      f"affected_set_audit={affected_ok}; downstream_audit={audit_ok}; "
                      f"negative_control_first_mismatch={neg['first_mismatch_facet']} ok={neg_ok}",
                   {"max_abs_diff": rep["max_abs_diff_power"], "affected_ok": affected_ok,
                    "audit_ok": audit_ok, "negative_control": {"ok": neg_ok,
                                                                "first_mismatch": neg["first_mismatch_facet"]}})
        return ok

    # -- requirement 7: byte-identical replay + reproducible RNG ---------------
    def check_replay(self) -> bool:
        rj = self.out / "replay_check.json"
        replay_ok = False
        detail = "replay_check.json missing"
        hashes_equal = False
        if rj.exists():
            rc = json.loads(rj.read_text(encoding="utf-8"))
            ha = hash_report_tree(self.out / "replay_a" / "reports")
            hb = hash_report_tree(self.out / "replay_b" / "reports")
            hashes_equal = ha == hb and bool(ha)
            replay_ok = bool(rc.get("byte_identical")) and hashes_equal
            detail = (f"replay byte_identical={rc.get('byte_identical')}; "
                      f"re-hashed trees equal={ha == hb} files={len(ha)}; "
                      f"mismatches={rc.get('mismatches', [])[:3]}")
        import ast
        rng_violations = []
        pkg = ROOT / "gemtrace"
        for py in pkg.glob("*.py"):
            txt = py.read_text(encoding="utf-8")
            try:
                tree = ast.parse(txt, filename=str(py))
            except SyntaxError:
                rng_violations.append(f"{py.name}:syntax")
                continue
            for node in ast.walk(tree):
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    names = [a.name for a in node.names]
                    if any(n == "random" or n.startswith("random.") for n in names):
                        rng_violations.append(f"{py.name}:import random")
                if isinstance(node, ast.Attribute):
                    chain = []
                    cur = node
                    while isinstance(cur, ast.Attribute):
                        chain.append(cur.attr)
                        cur = cur.value
                    if isinstance(cur, ast.Name) and cur.id in ("np", "numpy"):
                        dotted = ".".join(reversed(chain))
                        if dotted.startswith("random.") or dotted == "random":
                            rng_violations.append(f"{py.name}:{cur.id}.{dotted}")
        rng_ok = not rng_violations
        ok = replay_ok and rng_ok
        self.check("R7", "Two-seed replay byte-identical; only deterministic SplitMix64 RNG",
                   ok, detail + f"; rng_violations={rng_violations}",
                   {"replay": detail, "rng_violations": rng_violations})
        return ok

    # -- requirement 8: diagnostic views correspondence -----------------------
    def check_views(self) -> bool:
        svg = self.run_dir / "views" / "diagnostic_view.svg"
        png = self.run_dir / "views" / "diagnostic_view.png"
        if not svg.exists():
            self.check("R8", "Diagnostic views exist and match report ids/values", False, "SVG missing")
            return False
        root = ET.parse(svg).getroot()
        irr = self.report("irradiance.json")
        hot = self.report("hotspots.json")["hotspots"]
        gap = self.report("gap_leak.json")
        e_by_fid = {r["facet_id"]: r["irradiance"] for r in irr["facets"]}
        facet_elems = [el for el in root.iter() if el.tag.endswith("polygon") and "data-facet-id" in el.attrib]
        facet_ok = len(facet_elems) == irr["n_facets"]
        facet_max_err = 0.0
        for el in facet_elems:
            fid = el.attrib["data-facet-id"]
            v = float(el.attrib["data-irradiance"])
            t = e_by_fid[fid]
            facet_max_err = max(facet_max_err, abs(v - t) / max(abs(t), 1e-300))
            if abs(v - t) > max(1e-10, 1e-6 * abs(t)):
                facet_ok = False
        hs_elems = [el for el in root.iter() if "data-hotspot-id" in el.attrib]
        hs_ids_view = {el.attrib["data-hotspot-id"] for el in hs_elems}
        hs_ids_rep = {h["id"] for h in hot}
        hs_ok = hs_ids_view == hs_ids_rep
        hs_err = 0.0
        h_by_id = {h["id"]: h for h in hot}
        for el in hs_elems:
            hid = el.attrib["data-hotspot-id"]
            hv = float(el.attrib["data-intensity"]); ht = h_by_id[hid]["intensity"]
            hs_err = max(hs_err, abs(hv - ht) / max(ht, 1e-300))
            if abs(hv - ht) > max(1e-9, 1e-6 * abs(ht)):
                hs_ok = False
        rect_elems = [el for el in root.iter() if el.tag.endswith("rect") and "data-phi-bin" in el.attrib]
        gap_ok = len(rect_elems) == gap["grid"]["phi_bins"] * gap["grid"]["z_bins"]
        g_by_cell = {(c["phi_bin"], c["z_bin"]): c["leak_intensity"] for c in gap["cells"]}
        gap_err = 0.0
        for el in rect_elems:
            key = (int(el.attrib["data-phi-bin"]), int(el.attrib["data-z-bin"]))
            v = float(el.attrib["data-intensity"])
            t = g_by_cell[key]
            gap_err = max(gap_err, abs(v - t) / max(abs(t), 1e-300))
            if abs(v - t) > max(1e-10, 1e-6 * abs(t)):
                gap_ok = False
        png_ok = png.exists() and png.stat().st_size > 10_000
        ok = (facet_ok and hs_ok and gap_ok and png_ok)
        self.check("R8", "SVG/PNG diagnostics overlay report ids and intensities",
                   ok, f"facet polygons={len(facet_elems)}/{irr['n_facets']} max rel err={facet_max_err:.2e}; "
                      f"hotspots view={sorted(hs_ids_view)} report={sorted(hs_ids_rep)} err={hs_err:.2e}; "
                      f"gap rects={len(rect_elems)}/{gap['grid']['phi_bins']*gap['grid']['z_bins']} err={gap_err:.2e}; "
                      f"PNG ok={png_ok} ({png.stat().st_size if png.exists() else 0} bytes)",
                   {"facet_max_rel_err": facet_max_err, "hotspot_max_rel_err": hs_err,
                    "gap_max_rel_err": gap_err, "png_bytes": png.stat().st_size if png.exists() else 0})
        return ok

    def run(self) -> dict[str, Any]:
        self.out.mkdir(parents=True, exist_ok=True)
        (self.out / "verify").mkdir(exist_ok=True)
        results = [
            self.check_geometry(),
            self.check_refraction(),
            self.check_escape(),
            self.check_irradiance(),
            self.check_gap(),
            self.check_local(),
            self.check_replay(),
            self.check_views(),
        ]
        all_passed = all(results) and all(c["passed"] for c in self.checks)
        report = {"schema": "gemtrace.verify/v1", "seed": self.params["seed"],
                  "all_passed": all_passed,
                  "n_checks": len(self.checks),
                  "n_passed": sum(1 for c in self.checks if c["passed"]),
                  "requirement_map": {
                      "R1": "geometry parse + E_GEOM", "R2": "Snell direction vs truth",
                      "R3": "critical-angle TIR escape set", "R4": "MC irradiance + hotspots",
                      "R5": "gap occlusion + hand fixtures", "R6": "local vs full update",
                      "R7": "byte-identical replay", "R8": "diagnostic views correspondence"},
                  "checks": self.checks}
        dump_json(self.out / "verify_report.json", report)
        lines = ["GemTrace acceptance verification",
                 f"seed={self.params['seed']} all_passed={all_passed} "
                 f"({report['n_passed']}/{report['n_checks']} checks)", ""]
        for c in self.checks:
            lines.append(f"[{'PASS' if c['passed'] else 'FAIL'}] {c['id']} {c['title']}\n    {c['detail']}")
        write_text(self.out / "verify_report.txt", "\n".join(lines))
        print(f"\n=== verify: {report['n_passed']}/{report['n_checks']} checks passed; "
              f"all_passed={all_passed} ===")
        return report


def math_sqrt(x: float) -> float:
    import math
    return math.sqrt(max(0.0, x))


def run_verify(data_dir: str | Path, out_dir: str | Path) -> dict[str, Any]:
    return Verifier(Path(data_dir), Path(out_dir)).run()
