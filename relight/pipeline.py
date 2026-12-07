"""End-to-end pipeline: derive -> relight -> cross-check -> attribute."""

import hashlib
import json

import numpy as np

from . import consistency, db, groups, reference, synth
from .lights import derive_view_lights
from .metrics import highlight_centroid, luminance, shadow_direction
from .pngenc import png_bytes, to_8bit
from .sample import generate

SHADOW_DISCREPANCY_THR = 15.0        # degrees
HIGHLIGHT_DISCREPANCY_THR = 0.02     # metres


def _angle_deg(a, b):
    cos = float(np.clip(np.dot(a, b)
                        / max(np.linalg.norm(a) * np.linalg.norm(b), 1e-12),
                        -1.0, 1.0))
    return float(np.degrees(np.arccos(cos)))


def run_pipeline(plan_id, artifact="bronze-relief-01", db_path="relight.db",
                 store=True):
    sample = generate(plan_id)
    light_tables = {}
    ledger_rows = []
    truth_rows = []
    ref_rows = []
    view_data = {}
    pngs = {}
    for view_name, view in sample["views"].items():
        table = derive_view_lights(sample, view_name)
        light_tables[view_name] = table
        # Flat albedo at the artefact's mean bronze reflectance: the relit
        # image is the pure illumination model, checked against the
        # physically acquired image.
        albedo = np.full(view["mask"].shape, 0.52)
        relit, ledger = synth.relight(
            view["normal_map"], view["index_map"], view["mask"],
            sample["points"], view["camera"]["pos"], table, albedo)
        ledger_rows.extend(ledger)
        # Independent reference implementation (same params, own code).
        ref_lum = reference.reference_render(
            view["normal_map"], view["index_map"], view["mask"],
            sample["points"], view["camera"]["pos"], table, albedo)
        mask = view["mask"]
        main_lum = luminance(relit)
        sd_main = shadow_direction(main_lum, mask)
        hc_main = highlight_centroid(main_lum, mask)
        sd_ref = shadow_direction(ref_lum, mask)
        hc_ref = highlight_centroid(ref_lum, mask)
        ref_rows.append({
            "view": view_name,
            "ref_shadow_diff_deg": _angle_deg(sd_main, sd_ref),
            "ref_highlight_diff_px": float(np.linalg.norm(hc_main - hc_ref)),
        })
        # Check against the embedded ground truth of the sample.
        truth = sample["truth"]["views"][view_name]
        dir_errs = [_angle_deg(np.asarray(e["direction"]),
                               np.asarray(truth["light_dirs"][e["lamp"]]))
                    for e in table if e["valid"]]
        truth_rows.append({
            "view": view_name,
            "lamp_dir_err_deg": max(dir_errs) if dir_errs else float("nan"),
            "shadow_err_deg": _angle_deg(
                sd_main, np.asarray(truth["shadow_dir_xy"])),
            "highlight_err_px": float(np.linalg.norm(
                hc_main - np.asarray(truth["highlight_centroid_xy"]))),
        })
        view_data[view_name] = {
            "relit": relit,
            "acquired": view["image"],
            "mask": mask,
            "index_map": view["index_map"],
            "normal_map": view["normal_map"],
            "camera": view["camera"],
            "points": sample["points"],
        }
        pngs[view_name] = png_bytes(to_8bit(relit, mask))
    obs = consistency.view_observations(view_data)
    pair_rows, cov = consistency.cross_view(view_data, obs)
    evidence = consistency.suspicious_views(
        pair_rows, view_data, light_tables, obs,
        SHADOW_DISCREPANCY_THR, HIGHLIGHT_DISCREPANCY_THR)
    group_rows = groups.analyse(view_data, light_tables)
    input_summary = {
        "artifact": artifact,
        "plan": plan_id,
        "description": sample["description"],
        "seed": sample["seed"],
        "showcase": sample["showcase"],
        "lamps": {k: {"pos": v["pos"].tolist(), "cct": v["cct"],
                      "lux_1m": v["lux_1m"]}
                  for k, v in sample["lamps"].items()},
        "missing_measurements": sorted(
            f"{v}/{l}" for (v, l) in
            {(vv, ll) for vv in sample["views"] for ll in sample["lamps"]}
            - set(sample["measurements"])),
        "views": sorted(sample["views"]),
    }
    input_hash = hashlib.sha256(
        json.dumps(input_summary, sort_keys=True).encode()).hexdigest()
    results = {
        "artifact": artifact,
        "plan": plan_id,
        "input_summary": input_summary,
        "input_hash": input_hash,
        "light_tables": light_tables,
        "ledger": ledger_rows,
        "truth_rows": truth_rows,
        "ref_rows": ref_rows,
        "pair_rows": pair_rows,
        "coverage": cov,
        "evidence": evidence,
        "group_rows": group_rows,
        "obs": obs,
        "pngs": pngs,
    }
    if store:
        conn = db.connect(db_path)
        with conn:
            run_id = db.insert_run(conn, artifact, plan_id, sample["seed"],
                                   input_summary, input_hash,
                                   {"n_suspicious": len(evidence)})
            db.insert_light_params(conn, run_id, light_tables)
            db.insert_ledger(conn, run_id, ledger_rows)
            db.insert_attribution(conn, run_id, pair_rows)
            db.insert_ref_compare(conn, run_id, ref_rows)
            db.insert_truth_check(conn, run_id, truth_rows)
            db.insert_suspicious(conn, run_id, evidence)
            db.insert_normal_groups(conn, run_id, group_rows)
            db.insert_coverage(conn, run_id, cov)
            for view_name, png in pngs.items():
                db.insert_image(conn, run_id, view_name, "relit", png)
        results["run_id"] = run_id
        conn.close()
    return results


def ledger_signature(ledger_rows):
    sig = []
    for e in ledger_rows:
        sig.append((e["view"], e["lamp"],
                    tuple(round(x, 9) for x in e["direction"]),
                    round(e["lux"], 6), e["cct"], e["n_pixels"], e["status"]))
    return sorted(sig, key=repr)


def evidence_signature(evidence):
    return sorted(json.dumps(ev, sort_keys=True) for ev in evidence)
