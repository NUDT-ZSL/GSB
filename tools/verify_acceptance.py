#!/usr/bin/env python3
"""End-to-end acceptance checks for the autoscaler verification kernel.

Regenerates the fixed-seed samples into a temporary workspace, runs the
CLI in its various modes and asserts every acceptance point:
  1. normalized field provenance across the three schema versions
  2. probe-missing inheritance chains (never zero-filled)
  3. per-tick replica decisions with trigger basis
  4. cooldown suppression records
  5. inventory-deduction replica retention floor + capacity gaps
  6. incremental vs full recompute consistency
  7. SQLite snapshot versioning and resume equivalence
  8. structured declaration errors abort before replay
  9. human-annotation alignment with zero diffs
"""

import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from tools.gen_samples import write_tree  # noqa: E402

CHECKS = []


def check(name, ok, detail=""):
    CHECKS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}"
          + (f"  -- {detail}" if detail and not ok else ""))


def run_cli(samples, db, report, summary, *extra):
    cmd = [sys.executable, "-m", "scaler_verify.cli",
           "--samples", samples, "--db", db,
           "--report", report, "--summary", summary, *extra]
    proc = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True)
    return proc


def main():
    tmp = tempfile.mkdtemp(prefix="scaler_verify_accept_")
    samples = os.path.join(tmp, "samples")
    write_tree(samples)
    invalid = os.path.join(tmp, "samples_invalid")

    # --- full run -----------------------------------------------------
    db = os.path.join(tmp, "full.db")
    proc = run_cli(samples, db, os.path.join(tmp, "r.json"),
                   os.path.join(tmp, "s.txt"))
    check("full run exits 0 (annotations aligned)", proc.returncode == 0,
          proc.stderr[-400:])
    rep = json.load(open(os.path.join(tmp, "r.json")))

    # 1. provenance
    norm = rep["normalization"]
    ok = (set(norm) == {"catalog-query", "store-order", "parts-search"}
          and norm["catalog-query"]["schema_version"] == "v1"
          and norm["store-order"]["schema_version"] == "v2"
          and norm["parts-search"]["schema_version"] == "v3")
    prov_ok = all(
        {"source_version", "field_path", "raw_value"} <= set(src)
        for svc in norm.values() for src in svc["provenance"].values())
    check("three schema versions normalized with provenance", ok and prov_ok)
    cq = norm["catalog-query"]["provenance"]
    check("v1 cooldown seconds normalized to ticks",
          cq["cooldown"]["field_path"] == "spec.cooldownSeconds"
          and cq["cooldown"]["raw_value"] == 60
          and norm["catalog-query"]["model"]["cooldown_up_ticks"] == 2)

    # 2. probe-missing inheritance
    inh = {(m["service"], m["tick"]): m for m in rep["metric_inheritance"]}
    m = inh.get(("catalog-query", 6))
    check("missing probe inherits previous valid value with chain",
          m is not None and m["inherited_from"] == 4
          and m["chain"] == [4, 5, 6] and m["value"] != 0)

    # 3/4. decisions, trigger basis, cooldown suppression
    dec = rep["decisions"]
    trig_ok = all({"metric", "threshold", "raw_value", "rounded_desired"}
                  <= set(d["trigger"]) for d in dec)
    check("every decision carries trigger basis", trig_ok)
    sup = [d for d in dec if d["suppressed"]]
    check("cooldown suppressions recorded with reasons",
          len(sup) > 0 and all(d["suppress_reason"] for d in sup))
    bounded = all(norm[d["service"]]["model"]["min_replicas"]
                  <= d["after"] <= norm[d["service"]]["model"]["max_replicas"]
                  for d in dec)
    check("replica decisions stay within declared limits", bounded)

    # 5. retention floor + capacity gaps
    prot = rep["protections"]
    floor_ok = all(p["replicas"] >= p["min_alive"] for p in prot)
    gaps = [p for p in prot if not p["capacity_satisfied"]]
    check("inventory-deduction replicas never below min_alive", floor_ok)
    check("capacity gaps flagged with numeric deficit",
          len(gaps) > 0 and all(p["capacity_gap"] > 0 for p in gaps))
    check("protection suppressions counted in summary",
          any(r["protection_suppressions"] > 0
              for r in rep["service_summary"]))

    # 6. incremental vs full
    comp = rep["incremental_comparison"]
    check("incremental recompute consistent with full recompute",
          comp is not None and comp["consistent"])
    check("affected tick derivation is selective",
          comp["affected_ticks_per_service"].get("parts-search") is None)

    # 7. snapshot versioning + resume equivalence
    import sqlite3
    conn = sqlite3.connect(db)
    versions = [r[0] for r in conn.execute(
        "SELECT version FROM snapshots ORDER BY version")]
    conn.close()
    check("snapshot versions identify wholesale replacement",
          versions == ["v1", "v2"])
    db2 = os.path.join(tmp, "resume.db")
    p1 = run_cli(samples, db2, os.path.join(tmp, "t1.json"),
                 os.path.join(tmp, "t1.txt"), "--max-ticks", "11")
    p2 = run_cli(samples, db2, os.path.join(tmp, "t2.json"),
                 os.path.join(tmp, "t2.txt"), "--resume")
    resumed = json.load(open(os.path.join(tmp, "t2.json")))
    same = ([(d["tick"], d["service"], d["after"], d["direction"])
             for d in resumed["decisions"]]
            == [(d["tick"], d["service"], d["after"], d["direction"])
                for d in rep["decisions"]])
    check("resume from last complete tick matches full replay",
          p1.returncode == 0 and p2.returncode == 0 and same
          and resumed["resume"]["from_tick"] == 11)

    # 8. structured declaration errors
    p3 = run_cli(invalid, os.path.join(tmp, "bad.db"),
                 os.path.join(tmp, "bad.json"), os.path.join(tmp, "bad.txt"))
    try:
        json_text = p3.stderr[:p3.stderr.rfind("}") + 1]
        errs = {e["code"] for e in json.loads(json_text)["errors"]}
    except Exception:
        errs = set()
    check("invalid declarations abort with structured errors",
          p3.returncode == 2
          and {"E_UNKNOWN_VERSION", "E_LIMITS_INVERTED", "E_MISSING_FIELD"}
          <= errs)

    # 9. annotation alignment
    align = rep["annotation_alignment"]
    check("human annotations aligned with zero diffs",
          align["total_annotations"] > 0 and align["diff_count"] == 0)

    failed = [c for c in CHECKS if not c[1]]
    print(f"\n{len(CHECKS) - len(failed)}/{len(CHECKS)} checks passed"
          f" (workspace {tmp})")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
