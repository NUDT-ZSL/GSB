#!/usr/bin/env python3
"""Acceptance checks for the offline acoustic graph audit.

Run:
    .venv/bin/python tests/acceptance_check.py

It runs the full pipeline once into ``outputs/``, asserts every business
requirement and the mandated log-domain boundary manual sample behaviour,
then runs the pipeline twice into temporary directories and checks that all
persisted fields are byte-for-byte deterministic for the fixed seed.
"""
from __future__ import annotations

import json
import sys
import tempfile
import traceback
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from acoustic_audit.config import (SEED, OUTPUTS_DIR, GRAPHS_DIR,  # noqa: E402
                                   MAIN_GRAPH_NAME, BOUNDARY_GRAPH_NAME,
                                   BOUNDARY_NAIVE_NAME, FP_GRAPH_NAME,
                                   INVALID_LOG_NAME, INVALID_REF_NAME,
                                   INVALID_SHAPE_NAME)
from acoustic_audit.graphio import load_json  # noqa: E402
from acoustic_audit.pipeline import run_all  # noqa: E402


CHECKS: list[dict] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    CHECKS.append({"name": name, "passed": bool(condition), "detail": detail})
    print(f"[{'PASS' if condition else 'FAIL'}] {name}"
          + (f" -- {detail}" if detail and not condition else ""))
    if not condition:
        print(f"    >>> failed detail: {detail}")


def jload(path: Path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main() -> int:
    print(f"=== acceptance check (seed={SEED}, numpy={np.__version__}) ===")

    # ---- Run the canonical pipeline ----------------------------------------
    result = run_all(outputs_root=OUTPUTS_DIR)
    idx = result["index"]
    out = OUTPUTS_DIR

    # ---- 1. Environment ------------------------------------------------------
    check("numpy available", np.__version__ is not None, np.__version__)
    check("fixed seed manifest", idx["seed"] == SEED, str(idx["seed"]))

    # ---- 2. Validation / business error codes / skip ------------------------
    validation = jload(out / "validation_report.json")
    check("9 sample graphs validated", validation["graph_count"] == 9,
          str(validation["graph_count"]))
    by_file = {e["file"]: e for e in validation["entries"]}
    check("three invalid graphs reported", validation["invalid_count"] == 3,
          str(validation["invalid_files"]))

    def issue_codes(fname: str) -> list[dict]:
        return by_file[fname]["issues"]

    log_issues = issue_codes(INVALID_LOG_NAME)
    check("invalid log -> ACG-E-LOG-DOMAIN with operator id",
          any(i["code"] == "ACG-E-LOG-DOMAIN" and i["node_id"] == "n_log_bad"
              for i in log_issues),
          json.dumps(log_issues, ensure_ascii=False)[:300])
    ref_issues = issue_codes(INVALID_REF_NAME)
    check("dangling reference -> ACG-E-REF-CLOSURE with operator id",
          any(i["code"] == "ACG-E-REF-CLOSURE" and i["node_id"] == "n_scale_bad"
              and i["details"].get("missing_ref") == "n_missing_node"
              for i in ref_issues),
          json.dumps(ref_issues, ensure_ascii=False)[:300])
    shape_issues = issue_codes(INVALID_SHAPE_NAME)
    check("zero dimension -> ACG-E-SHAPE-POSITIVE with operator id",
          any(i["code"] == "ACG-E-SHAPE-POSITIVE" and i["node_id"] == "n_empty"
              for i in shape_issues),
          json.dumps(shape_issues, ensure_ascii=False)[:300])
    for stem in ("invalid_log_domain", "invalid_bad_reference",
                "invalid_zero_shape"):
        check(f"invalid graph skipped (no output dir): {stem}",
              not (out / stem).exists()
              and not (out / "scenarios" / stem).exists())

    # ---- 3. Forward records --------------------------------------------------
    records_doc = jload(out / "forward_records.json")
    main_graph = load_json(GRAPHS_DIR / MAIN_GRAPH_NAME)
    main_ids = [n["id"] for n in main_graph["nodes"]]
    check("forward record count equals node count",
          len(records_doc["records"]) == len(main_ids) == 26,
          f"{len(records_doc['records'])} vs {len(main_ids)}")
    record_ids = {r["node_id"] for r in records_doc["records"]}
    check("forward records cover every node", record_ids == set(main_ids))
    for record in records_doc["records"]:
        assert {"node_id", "op", "shape", "min", "max"} <= set(record), record
    check("main forward values all finite",
          all(not r["has_nonfinite"] for r in records_doc["records"]),
          json.dumps([(r["node_id"], r["nan_count"], r["inf_count"])
                      for r in records_doc["records"] if r["has_nonfinite"]]))

    # ---- 4. Gradient ledger completeness and provenance ----------------------
    ledger = jload(out / "gradient_ledger.json")
    entries = ledger["entries"]
    check("ledger has one entry per node", set(entries) == set(main_ids),
          f"{len(entries)} entries")
    for nid, entry in entries.items():
        ug = entry["upstream_gradient"]
        check(f"ledger {nid}: upstream gradient shape matches",
              ug["shape"] == entry["shape"] and len(ug["values"]) > 0)
        check(f"ledger {nid}: local derivatives recorded",
              isinstance(entry["local_derivatives"], list))
        check(f"ledger {nid}: contrib sources recorded",
              isinstance(entry["contrib_sources"], list))
        check(f"ledger {nid}: reverse path to sink exists",
              len(entry["reverse_paths_to_sink"]) >= 1
              and entry["reverse_paths_to_sink"][0][-1] == "n_loss")
        grad_arr = np.asarray(ug["values"])
        check(f"ledger {nid}: analytic gradient finite",
              bool(np.isfinite(grad_arr).all()))

    # ---- 5. Central-difference comparison on the fixed seed graph ------------
    comparison = jload(out / "gradient_comparison.json")
    check("main ledger vs central FD: all within declared tolerance",
          comparison["all_within_tolerance"] is True
          and comparison["n_over_tolerance"] == 0,
          f"over={comparison['n_over_tolerance']} "
          f"tol={comparison['tolerance']}")
    check("declared tolerance recorded",
          comparison["tolerance"]["rtol"] == 1e-5
          and comparison["tolerance"]["atol"] == 1e-7,
          json.dumps(comparison["tolerance"]))
    worst_rel = max((s.get("max_rel_err") or 0.0)
                    for s in comparison["node_summaries"])
    check("worst node max relative FD deviation < 1e-4", worst_rel < 1e-4,
          f"worst={worst_rel:.3e}")
    fd_ref = jload(out / "fd_reference_gradients.json")
    check("FD reference covers every node",
          set(fd_ref["gradients"]) == set(main_ids))
    check("FD reference is independent central difference",
          fd_ref["method"] == "central_difference"
          and fd_ref["h"] == 1e-6)
    band_flags = [b for b in comparison["band_summary"]
                  if b["flagged_elements"] > 0]
    check("band summary emitted for all acoustic bands",
          len(comparison["band_summary"]) == 6)

    # ---- 6. Safe fusion mapping + fused graph + equivalence ------------------
    fusion = jload(out / "fusion_mapping.json")
    products = fusion["products"]
    check("two safe fusion products", len(products) == 2,
          str([(p["fusion_id"], p["covered_original_nodes"]) for p in products]))
    by_fid = {p["fusion_id"]: p for p in products}
    check("F1 covers band calibration + floor",
          by_fid["F1"]["covered_original_nodes"] == ["n_band_cal", "n_floor"])
    check("F2 covers log scale + bias + output gain",
          by_fid["F2"]["covered_original_nodes"] ==
          ["n_db_scale", "n_cal_bias", "n_out_gain"])
    mapped = {m["original_node_id"]: m for m in fusion["mapping"]}
    check("mapping table covers every original node",
          set(mapped) == set(main_ids) and len(fusion["mapping"]) == 26)
    check("covered nodes map to fused ids",
          all(mapped[n]["fused_node_id"] == "f_f2_chain"
              for n in ["n_db_scale", "n_cal_bias", "n_out_gain"])
          and mapped["n_logspec"]["decision"] == "unchanged")
    kept = {k["node_id"]: k for k in fusion["kept_unfused"]}
    check("domain-sensitive log kept unfused with reason",
          "n_logspec" in kept and "定义域" in kept["n_logspec"]["reason"],
          kept.get("n_logspec", {}).get("reason", ""))
    check("non-elementwise conv kept unfused with reason",
          "n_conv" in kept and "非逐元素" in kept["n_conv"]["reason"],
          kept.get("n_conv", {}).get("reason", ""))
    fused_graph = jload(out / "fused_graph.json")
    fused_ids = {n["id"] for n in fused_graph["nodes"]}
    check("fused graph contains fusion products and drops covered nodes",
          {"f_f1_chain", "f_f2_chain"} <= fused_ids
          and not {"n_db_scale", "n_cal_bias", "n_out_gain",
                   "n_band_cal", "n_floor"} & fused_ids)
    check("fused graph output rewired to fusion product",
          fused_graph["outputs"] == ["f_f2_chain"], str(fused_graph["outputs"]))
    equiv_safe = jload(out / "equivalence_report.json")
    check("safe fusion judged structurally/differentially equivalent",
          equiv_safe["equivalent"] is True
          and equiv_safe["failed_products"] == [],
          equiv_safe.get("conclusion", ""))
    fused_comp = jload(out / "fused_safe" / "gradient_comparison.json")
    check("fused graph ledger also matches central FD",
          fused_comp["all_within_tolerance"] is True
          and fused_comp["n_over_tolerance"] == 0)

    # ---- 7. Log-domain boundary manual sample (mandated acceptance) ----------
    bdir = out / "scenarios" / Path(BOUNDARY_GRAPH_NAME).stem
    b_attr = jload(bdir / "attribution_report.json")
    equiv_b_safe = jload(bdir / "safe_equivalence.json")
    equiv_naive = jload(bdir / "naive_equivalence.json")
    check("boundary original safe fusion equivalent",
          equiv_b_safe["equivalent"] is True)
    check("designer aggressive merge judged semantic change",
          equiv_naive["equivalent"] is False
          and equiv_naive["verdict"] == "semantic_change_detected")
    required_affected = {"n_power", "n_floor", "n_log", "n_db_scale",
                         "n_cal_bias", "n_re"}
    check("naive merge affected original node set is the log-power chain",
          required_affected <= set(equiv_naive["affected_original_nodes"]),
          str(equiv_naive["affected_original_nodes"]))
    check("fusion impact localized to low band [20,180] Hz",
          equiv_naive["affected_bands"]["range_hz"] == [20.0, 180.0],
          json.dumps(equiv_naive["affected_bands"]))

    domain_findings = [f for f in b_attr["findings"]
                      if f["primary_class"] == "log_domain_boundary"]
    critical = [f for f in domain_findings
                if f["severity"] == "critical_domain_violation"
                and f["node_id"] == "n_naive_merge"]
    check("boundary attribution classifies naive merge as log-domain boundary",
          len(critical) == 1,
          json.dumps([(f["finding_id"], f["primary_class"])
                      for f in b_attr["findings"]], ensure_ascii=False))
    crit = critical[0]
    check("critical domain evidence points at low-band zero/negative bins",
          crit["measured"]["min"] < 0
          and {tuple(i) for i in crit["measured"]["nonpositive_indices"]}
          >= {(0, 0), (0, 1)},
          json.dumps(crit["measured"], ensure_ascii=False)[:300])
    crit_band_ids = {b["id"] for b in crit["bands"] if isinstance(b, dict)}
    crit_ranges = [b.get("range_hz") for b in crit["bands"]
                   if isinstance(b, dict)]
    check("critical boundary finding carries low band band_0 [20,180]",
          "band_0" in crit_band_ids and [20.0, 180.0] in crit_ranges,
          f"{crit_band_ids} {crit_ranges}")
    fusion_findings = [f for f in b_attr["findings"]
                       if f["primary_class"] == "operator_fusion_order"]
    check("boundary attribution emits fusion-order root-cause finding",
          len(fusion_findings) >= 1
          and any("log_domain_boundary" in
                  [c["class"] for c in f["candidate_classes"]]
                  for f in fusion_findings),
          json.dumps([(f["finding_id"], f["primary_class"],
                       [c["class"] for c in f["candidate_classes"]])
                      for f in b_attr["findings"]], ensure_ascii=False))
    ff = fusion_findings[-1]
    check("multi-candidate decision cites band and intermediate quantities",
          "20.0" in json.dumps(ff, ensure_ascii=False)
          and ("log" in ff["decision_basis"] or "对数" in ff["decision_basis"]))
    b_comp = jload(bdir / "gradient_comparison.json")
    check("boundary original ledger stays within declared tolerance",
          b_comp["all_within_tolerance"] is True,
          f"over={b_comp['n_over_tolerance']}")

    # ---- 8. Finite-precision attribution sample ------------------------------
    fp_dir = out / "scenarios" / Path(FP_GRAPH_NAME).stem
    fp_attr = jload(fp_dir / "attribution_report.json")
    fp_comp = jload(fp_dir / "gradient_comparison.json")
    fp_primary = [f["primary_class"] for f in fp_attr["findings"]]
    check("FP stress sample classified finite_precision_accumulation",
          fp_primary == ["finite_precision_accumulation"], str(fp_primary))
    fp_finding = fp_attr["findings"][0]
    sweep = fp_finding["h_sweep"]
    rels = [r["max_rel_err_vs_analytic"] for r in sweep["sweep_rows"]]
    check("h-sweep shows O(h^2) FD convergence signature",
          sweep["finite_precision_signature"] is True
          and rels[0] > 1e-5 and rels[-1] < rels[0] / 1e3,
          str(rels))
    check("coarse-step FP comparison records exceedance",
          fp_comp["n_over_tolerance"] >= 1)

    # ---- 9. Incremental recompute provenance --------------------------------
    mat_report = jload(out / "incremental" / "material_change_report.json")
    mic_report = jload(out / "incremental" / "mic_change_report.json")
    mat_recomp = set(mat_report["recomputed_nodes"])
    expected_mat = {"p_alpha", "n_alpha_eff", "n_alpha_bb",
                    "n_one_minus_alpha", "n_rho", "n_path_gain", "n_rir",
                    "n_rir_norm", "n_conv", "n_dft_cos", "n_dft_sin",
                    "n_power", "n_band_cal", "n_floor", "n_logspec",
                    "n_db_scale", "n_cal_bias", "n_out_gain", "n_loss"}
    check("material change recomputes exactly the alpha->loss closure (19)",
          mat_recomp == expected_mat and mat_report["recomputed_node_count"] == 19,
          f"extra={mat_recomp - expected_mat} missing={expected_mat - mat_recomp}")
    check("material change reuses geometry/mic/excitation nodes (7)",
          mat_report["reused_node_count"] == 7
          and {"p_room_dims", "p_src_pos", "p_mic_pos", "n_paths",
               "c_one", "c_excitation", "n_exc_amp"}
          <= set(mat_report["reused_nodes"]))
    check("reused cache tensors are exactly equal",
          mat_report["correctness_check"]["reuse_exact"] is True)
    ann = mat_report["per_node_recompute_annotation"]
    check("every recomputed node carries recompute source and path",
          all(a["forward_status"] == "recomputed"
              and a["recompute_source"] == "p_alpha" and a["dependency_path"]
              for nid, a in ann.items() if nid in mat_recomp))
    check("every reused node marked reused_from_cache",
          all(a["forward_status"] == "reused_from_cache"
              for nid, a in ann.items() if nid not in mat_recomp))
    mic_recomp = set(mic_report["recomputed_nodes"])
    check("mic change closure includes paths/RIR/conv but not material chain",
          {"p_mic_pos", "n_paths", "n_path_gain", "n_rir", "n_conv",
           "n_loss"} <= mic_recomp
          and not ({"p_alpha", "n_alpha_eff", "n_rho",
                    "n_alpha_bb"} & mic_recomp),
          str(sorted(mic_recomp)))
    check("mic incremental reuse exact",
          mic_report["correctness_check"]["reuse_exact"] is True)
    for kind in ("material", "mic"):
        doc = jload(out / "incremental" / f"incremental_ledger_{kind}.json")
        check(f"incremental ledger {kind} embeds recompute annotation",
              "recompute_annotation" in doc and "ledger" in doc)

    # ---- 10. Persisted deliverables exist ------------------------------------
    required_files = [
        "validation_report.json", "forward_records.json",
        "gradient_ledger.json", "fd_reference_gradients.json",
        "gradient_comparison.json", "fusion_mapping.json", "fused_graph.json",
        "equivalence_report.json", "attribution_report.json",
        "attribution_report.md", "incremental_report.json", "index.json",
        f"scenarios/{Path(BOUNDARY_GRAPH_NAME).stem}/attribution_report.json",
        f"scenarios/{Path(FP_GRAPH_NAME).stem}/attribution_report.json",
    ]
    for rel in required_files:
        check(f"artifact exists: {rel}", (out / rel).is_file())

    # ---- 11. Determinism: two fresh runs into temp dirs ----------------------
    with tempfile.TemporaryDirectory(prefix="acg_acc_a_") as tmp_a, \
            tempfile.TemporaryDirectory(prefix="acg_acc_b_") as tmp_b:
        print("--- determinism run A ---")
        run_all(outputs_root=tmp_a)
        print("--- determinism run B ---")
        run_all(outputs_root=tmp_b)
        compare_files = [
            "validation_report.json", "forward_records.json",
            "gradient_ledger.json", "fd_reference_gradients.json",
            "gradient_comparison.json", "fusion_mapping.json", "fused_graph.json",
            "equivalence_report.json", "attribution_report.json",
            "attribution_report.md", "incremental_report.json", "index.json",
            "fused_safe/gradient_comparison.json",
            f"scenarios/{Path(BOUNDARY_GRAPH_NAME).stem}/attribution_report.json",
            f"scenarios/{Path(BOUNDARY_GRAPH_NAME).stem}/naive_equivalence.json",
            f"scenarios/{Path(FP_GRAPH_NAME).stem}/attribution_report.json",
            "incremental/material_change_report.json",
            "incremental/mic_change_report.json",
        ]
        for rel in compare_files:
            bytes_a = (Path(tmp_a) / rel).read_bytes()
            bytes_b = (Path(tmp_b) / rel).read_bytes()
            check(f"byte-identical rerun: {rel}", bytes_a == bytes_b,
                  f"len {len(bytes_a)} vs {len(bytes_b)}")

    # ---- Summary -------------------------------------------------------------
    passed = sum(1 for c in CHECKS if c["passed"])
    summary = {"total": len(CHECKS), "passed": passed,
               "failed": len(CHECKS) - passed, "checks": CHECKS}
    dump = out / "acceptance_check.json"
    dump.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")
    print(f"\n=== ACCEPTANCE: {passed}/{len(CHECKS)} checks passed ===")
    if passed != len(CHECKS):
        print("FAILED CHECKS:")
        for c in CHECKS:
            if not c["passed"]:
                print(f"  - {c['name']} :: {c['detail'][:200]}")
        return 1
    print("ACCEPTANCE RESULT: ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        traceback.print_exc()
        print("ACCEPTANCE RESULT: FAILED")
        raise SystemExit(1)
