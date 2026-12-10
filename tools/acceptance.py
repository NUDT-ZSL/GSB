#!/usr/bin/env python3
"""End-to-end acceptance matrix for gsb-channel.

Runs the C++ engine and the independent NumPy reference on every corpus
tier, checks zero point-level diffs, cut invariance, boundary evidence
traceability, revision impact invariants, and the throughput/latency/memory
gates from docs/SPEC.md and the task statement.

Outputs:
  reports/acceptance/acceptance.json / acceptance.md / diff-list.json
  reports/perf/*.json
  reports/revision-impact.json
  reports/run-registry.jsonl
  reports/revision-ledger.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "corpora"
REPORTS = ROOT / "reports"
RUNS = REPORTS / "runs"
REF = REPORTS / "ref"
PERF = REPORTS / "perf"
ACC = REPORTS / "acceptance"
BIN = ROOT / "build" / "gsb-channel"
PY = sys.executable

REQUIRED_CUTS = ["cut-grid-coarse", "cut-grid-fine", "cut-strips-5"]
MI = 1024 * 1024


class Recorder:
    def __init__(self):
        self.checks = []

    def add(self, cid: str, group: str, name: str, ok: bool, detail="", **metrics):
        rec = {"id": cid, "group": group, "name": name, "pass": bool(ok),
               "detail": detail, "metrics": metrics}
        self.checks.append(rec)
        flag = "PASS" if ok else "FAIL"
        print(f"[{flag}] {cid} {name} {detail}", flush=True)
        return rec

    def all_pass(self):
        return all(c["pass"] for c in self.checks)


def run_cmd(cmd, timeout=1800, cwd=ROOT):
    t0 = time.time()
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout, p.stderr, time.time() - t0


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_jsonl_map(path: Path):
    out = {}
    order = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            o = json.loads(line)
            out[o["point_id"]] = o
            order.append(o["point_id"])
    return out, order


def canon(o: dict):
    return (
        int(o["region_id"]),
        int(o["review"]),
        tuple(o.get("reasons", [])),
        tuple(sorted((int(e["polygon_id"]), int(e["edge_index"]), e["role"])
                     for e in o.get("boundary_edges", []))),
    )


def compare_decisions(engine_path: Path, ref_path: Path, sample_ids=None, limit=50):
    eng, _ = load_jsonl_map(engine_path)
    ref, _ = load_jsonl_map(ref_path)
    if sample_ids is not None:
        ref = {pid: ref[pid] for pid in sample_ids if pid in ref}
    diffs = []
    for pid, r in ref.items():
        e = eng.get(pid)
        if e is None:
            diffs.append({"point_id": pid, "kind": "missing_engine"})
            continue
        if canon(e) != canon(r):
            diffs.append({"point_id": pid, "kind": "mismatch",
                          "engine": e, "reference": r})
            if len(diffs) >= limit:
                break
    return len(diffs), diffs, len(ref)


def engine_review(bundle: Path, cut: str, out: Path, threads: int,
                  dataset_version: str, manifest: Path | None = None):
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [str(BIN), "review", "--bundle", str(bundle), "--cut", cut,
           "--out", str(out), "--threads", str(threads),
           "--dataset-version", dataset_version]
    if manifest:
        cmd += ["--manifest", str(manifest)]
    rc, so, se, dt = run_cmd(cmd)
    if rc != 0:
        raise RuntimeError(f"engine review failed {bundle} {cut}: {se[-2000:]}")
    return dt


def run_reference(bundle: Path, out: Path, sample: int = 0, seed: int = 7):
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [PY, str(ROOT / "tools" / "channel_reference.py"),
           "--bundle", str(bundle), "--out", str(out)]
    if sample:
        cmd += ["--sample", str(sample), "--seed", str(seed)]
    rc, so, se, dt = run_cmd(cmd, timeout=3600)
    if rc != 0:
        raise RuntimeError(f"reference failed {bundle}: {se[-2000:]}")
    return dt, so.strip()


def read_tsv(path: Path):
    rows = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n").rstrip("\r")
            if not line or line.startswith("#"):
                continue
            rows.append(line.split("\t"))
    return rows


def load_geometry(bundle: Path):
    rid_of = {int(r[0]): int(r[1]) for r in read_tsv(bundle / "polygon_region.tsv")}
    polys = {}
    poly_order = []
    for row in read_tsv(bundle / "polygons.tsv"):
        pid = int(row[0])
        verts = []
        for tok in row[2].split(";"):
            if tok:
                x, y = tok.split(",")
                verts.append((int(x), int(y)))
        polys[pid] = {"rid": rid_of[pid], "verts": verts}
        poly_order.append(pid)
    points = {}
    point_order = []
    for row in read_tsv(bundle / "points.tsv"):
        pid = int(row[0])
        points[pid] = (int(row[1]), int(row[2]))
        point_order.append(pid)
    cuts = json.loads((bundle / "cuts.json").read_text(encoding="utf-8"))["cuts"]
    return polys, points, point_order, cuts


def on_segment(a, b, p):
    (x1, y1), (x2, y2) = a, b
    px, py = p
    cr = (x2 - x1) * (py - y1) - (y2 - y1) * (px - x1)
    if cr != 0:
        return False
    return (min(x1, x2) <= px <= max(x1, x2) and min(y1, y2) <= py <= max(y1, y2))


def ray_crosses(a, b, p):
    (x1, y1), (x2, y2) = a, b
    px, py = p
    if (y1 > py) == (y2 > py):
        return False
    dx, dy = x2 - x1, y2 - y1
    cr = dx * (py - y1) - dy * (px - x1)
    return (cr > 0 and dy > 0) or (cr < 0 and dy < 0)


def check_evidence(bundle: Path, decisions_path: Path):
    polys, points, _order, _cuts = load_geometry(bundle)
    decisions, _ = load_jsonl_map(decisions_path)
    violations = []
    review_count = 0
    checked_edges = 0
    for pid, o in decisions.items():
        if not o["review"]:
            if o["boundary_edges"]:
                violations.append({"point_id": pid, "issue": "non-review has edges"})
            continue
        review_count += 1
        edges = o["boundary_edges"]
        if not edges:
            violations.append({"point_id": pid, "issue": "review without boundary edges"})
            continue
        p = points.get(pid)
        if p is None:
            violations.append({"point_id": pid, "issue": "point missing from points.tsv"})
            continue
        for e in edges:
            checked_edges += 1
            poly = polys.get(e["polygon_id"])
            if poly is None:
                violations.append({"point_id": pid, "issue": f"unknown polygon {e['polygon_id']}"})
                continue
            ei = e["edge_index"]
            verts = poly["verts"]
            if not (0 <= ei < len(verts)):
                violations.append({"point_id": pid, "issue": f"edge index out of range {ei}"})
                continue
            a = verts[ei]
            b = verts[(ei + 1) % len(verts)]
            role = e["role"]
            ok = on_segment(a, b, p) if role == "contact" else ray_crosses(a, b, p)
            if not ok:
                violations.append({"point_id": pid, "issue": f"edge {e['polygon_id']}:{ei} role {role} does not correspond"})
    return review_count, checked_edges, violations[:50], len(violations)


def candidate_regions(polys, p):
    regions = set()
    for pid, poly in polys.items():
        verts = poly["verts"]
        n = len(verts)
        contact = False
        parity = 0
        for ei in range(n):
            a = verts[ei]
            b = verts[(ei + 1) % n]
            if on_segment(a, b, p):
                contact = True
            if ray_crosses(a, b, p):
                parity ^= 1
        if contact or parity:
            regions.add(poly["rid"])
    return regions


def sheet_ids_containing(cuts, cut_id, p):
    cut = next((c for c in cuts if c["cut_id"] == cut_id), cuts[0])
    px, py = p
    hit = []
    for s in cut["sheets"]:
        x0, y0, x1, y1 = s["bounds"]
        if x0 <= px <= x1 and y0 <= py <= y1:
            hit.append(s["sheet_id"])
    return hit, cut["cut_id"]


def run_bench(bundle: Path, batches: int, warmup: int, threads: int, json_out: Path,
              stream: bool = True):
    json_out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [str(BIN), "bench", "--bundle", str(bundle), "--batches", str(batches),
           "--warmup", str(warmup), "--threads", str(threads), "--json", str(json_out)]
    if stream:
        cmd.append("--stream")
    rc, so, se, dt = run_cmd(cmd, timeout=3600)
    if rc != 0:
        raise RuntimeError(f"bench failed {bundle}: {se[-2000:]}")
    return json.loads(json_out.read_text(encoding="utf-8"))


def rss_kb(bench: dict) -> int:
    # Prefer the kernel's /proc high-water mark; fall back to getrusage.
    return int(bench.get("vm_hwm_kb") or bench.get("peak_rss_kb") or 0)


def append_registry(records):
    RUNS.mkdir(parents=True, exist_ok=True)
    path = REPORTS / "run-registry.jsonl"
    with path.open("a", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--threads", type=int, default=16)
    ap.add_argument("--perf-batches", type=int, default=500)
    ap.add_argument("--quick", action="store_true", help="smaller perf batches for iteration")
    ap.add_argument("--skip-perf", action="store_true")
    ap.add_argument("--skip-reference-heavy", action="store_true")
    ap.add_argument("--reuse-perf", action="store_true",
                    help="evaluate perf gates from reports/perf/*.json instead of rerunning benches")
    args = ap.parse_args()

    for d in (RUNS, REF, PERF, ACC):
        d.mkdir(parents=True, exist_ok=True)
    rec = Recorder()
    registry = []

    if not BIN.exists():
        rc, so, se, _ = run_cmd(["bash", str(ROOT / "build.sh")])
        if rc != 0:
            raise RuntimeError("build failed: " + se[-2000:])
    rc, so, se, _ = run_cmd([str(BIN), "selftest"])
    rec.add("selftest", "core", "C++ built-in geometric known-answer tests",
            rc == 0 and "ALL PASS" in so, so.strip().splitlines()[-1] if so else se[-200:])

    def dataset_meta(name):
        mp = DATA / name / "manifest.json"
        m = json.loads(mp.read_text(encoding="utf-8")) if mp.exists() else {}
        sha = {}
        for fn in ("polygons.tsv", "points.tsv", "cuts.json", "polygon_region.tsv"):
            p = DATA / name / fn
            if p.exists():
                sha[fn] = sha256_file(p)
        return m.get("dataset_version_id", name), sha

    def review_and_register(scenario, bundle_name, cut, threads=args.threads):
        bundle = DATA / bundle_name
        out = RUNS / f"{scenario}-engine.jsonl"
        manifest = RUNS / f"{scenario}-manifest.json"
        version, sha = dataset_meta(bundle_name)
        dt = engine_review(bundle, cut, out, threads, version, manifest)
        cut_hash = hashlib.sha256((bundle / "cuts.json").read_bytes()).hexdigest()[:16]
        registry.append({"ts_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                         "scenario": scenario, "dataset_version_id": version,
                         "dataset_files_sha256": sha, "cut_config_id": cut,
                         "cuts_sha256_16": cut_hash, "engine": "gsb-channel 1.0.0",
                         "threads": threads, "elapsed_s": round(dt, 4),
                         "decisions": str(out.relative_to(ROOT))})
        return out

    # ---- 1. standard correctness + three cut invariance -------------------
    std_engine = review_and_register("std-coarse", "corpus_std", REQUIRED_CUTS[0], 4)
    std_ref = REF / "std.jsonl"
    dt, msg = run_reference(DATA / "corpus_std", std_ref)
    ndiff, diffs, ncmp = compare_decisions(std_engine, std_ref)
    rec.add("correct:std", "correctness", "corpus_std engine vs independent reference (7.7k pts)",
            ndiff == 0, f"compared={ncmp} diffs={ndiff} ref_run={dt:.1f}s", diffs=len(diffs))
    if diffs:
        (ACC / "diff-list.json").write_text(json.dumps(diffs, ensure_ascii=False, indent=2),
                                             encoding="utf-8")

    cut_outputs = {"cut-grid-coarse": std_engine}
    for cut in REQUIRED_CUTS[1:]:
        cut_outputs[cut] = review_and_register(f"std-{cut}", "corpus_std", cut, 4)
    base_map, _ = load_jsonl_map(std_engine)
    cut_diffs = {}
    for cut, path in cut_outputs.items():
        m, _ = load_jsonl_map(path)
        bad = [pid for pid in base_map if canon(m[pid]) != canon(base_map[pid])]
        cut_diffs[cut] = len(bad)
    rec.add("invariance:cuts", "cut-invariance",
            "same points under 3 sheet cuts produce identical decisions",
            all(v == 0 for v in cut_diffs.values()), json.dumps(cut_diffs, ensure_ascii=False))

    rc_count, edge_count, violations, nviol = check_evidence(DATA / "corpus_std", std_engine)
    rec.add("trace:evidence-std", "traceability",
            "every review point carries verified boundary indices",
            nviol == 0 and rc_count > 0,
            f"review_points={rc_count} edges_checked={edge_count} violations={nviol}",
            violations=violations[:10])

    # ---- 2. adverse correctness tier (4000-vert / 30% pathology) ----------
    adv_engine = review_and_register("adverse-coarse", "corpus_adverse", REQUIRED_CUTS[0],
                                      min(args.threads, 12))
    adv_ref = REF / "adverse.jsonl"
    if not adv_ref.exists():
        dt, msg = run_reference(DATA / "corpus_adverse", adv_ref)
    else:
        dt = -1
    ndiff_a, diffs_a, ncmp_a = compare_decisions(adv_engine, adv_ref)
    rec.add("correct:adverse", "correctness",
            "adverse tier (vertices up to 4000, degenerate/self-contact ~30%) vs reference",
            ndiff_a == 0, f"compared={ncmp_a} diffs={ndiff_a} ref_run={dt:.1f}s",
            diffs=len(diffs_a))
    if diffs_a:
        (ACC / "diff-list-adverse.json").write_text(
            json.dumps(diffs_a[:100], ensure_ascii=False, indent=2), encoding="utf-8")
    rc_a, ec_a, viol_a, nviol_a = check_evidence(DATA / "corpus_adverse", adv_engine)
    rec.add("trace:evidence-adverse", "traceability",
            "adverse review points carry verifiable boundary indices",
            nviol_a == 0, f"review_points={rc_a} edges_checked={ec_a} violations={nviol_a}")

    # ---- 3. revision batches ----------------------------------------------
    rev_versions = ["base", "r1", "r2", "r3"]
    rev_engine = {}
    rev_ref = {}
    for v in rev_versions:
        rev_engine[v] = review_and_register(f"rev-{v}", f"corpus_rev/{v}",
                                            REQUIRED_CUTS[0], 4)
        rp = REF / f"rev-{v}.jsonl"
        run_reference(DATA / f"corpus_rev/{v}", rp)
        rev_ref[v] = rp
        nd, df, nc = compare_decisions(rev_engine[v], rp)
        rec.add(f"correct:rev-{v}", "revision", f"revision bundle {v} vs reference",
                nd == 0, f"compared={nc} diffs={nd}")

    impact_path = REPORTS / "revision-impact.json"
    rc, so, se, _ = run_cmd([str(BIN), "impact", "--bundle", str(DATA / "corpus_rev/base"),
                             "--revisions", str(DATA / "corpus_rev/revisions.json"),
                             "--cut", REQUIRED_CUTS[0], "--out", str(impact_path)])
    rec.add("rev:impact-command", "revision", "gsb-channel impact produces batch impact list",
            rc == 0 and impact_path.exists(), se[-300:])
    impact = json.loads(impact_path.read_text(encoding="utf-8"))
    revisions = json.loads((DATA / "corpus_rev/revisions.json").read_text(encoding="utf-8"))["batches"]
    ledger = []
    prev_version = "base"
    for bi, batch in enumerate(revisions, start=1):
        bid = batch["batch_id"]
        next_version = f"r{bi}"
        imp = next(b for b in impact["batches"] if b["batch_id"] == bid)
        expected_regions = sorted({int(op["region_id"]) for op in batch["ops"]})
        regions_ok = imp["affected_regions"] == expected_regions
        polys_ok = {p["polygon_id"] for p in imp["affected_polygons"]} == \
                   {int(op["polygon_id"]) for op in batch["ops"]}
        # Pre/post decision diff.
        pre_map, _ = load_jsonl_map(rev_engine[prev_version])
        post_map, _ = load_jsonl_map(rev_engine[next_version])
        changed = [pid for pid in pre_map
                   if canon(pre_map[pid]) != canon(post_map[pid])]
        polys_pre, points, _po, cuts = load_geometry(DATA / f"corpus_rev/{prev_version}")
        polys_post, _p2, _o2, _c2 = load_geometry(DATA / f"corpus_rev/{next_version}")
        affected_regions = set(imp["affected_regions"])
        affected_sheets = set(imp["affected_sheets"])
        unexplained = []
        for pid in changed:
            p = points[pid]
            cr_pre = candidate_regions(polys_pre, p)
            cr_post = candidate_regions(polys_post, p)
            involved = cr_pre | cr_post
            region_hit = bool(involved & affected_regions)
            sheets, cut_used = sheet_ids_containing(cuts, imp["cut_config_id"], p)
            sheet_hit = bool(set(sheets) & affected_sheets)
            if not (region_hit and sheet_hit):
                unexplained.append({"point_id": pid, "region_hit": region_hit,
                                    "sheet_hit": sheet_hit,
                                    "candidate_regions": sorted(involved), "sheets": sheets})
        # Strong invariant: points with no relation to affected regions are unchanged
        # (already implied by changed list being explainable; additionally count).
        rec.add(f"rev:impact-{bid}", "revision",
                f"{bid} affected regions/sheets match ops and all {len(changed)} changed points are explained",
                regions_ok and polys_ok and len(unexplained) == 0,
                f"regions={imp['affected_regions']} sheets={len(imp['affected_sheets'])} "
                f"changed={len(changed)} unexplained={len(unexplained)}",
                unexplained=unexplained[:20])
        ledger.append({"batch_id": bid, "dataset_from": f"ds-rev-{prev_version}-seed20261215",
                       "dataset_to": f"ds-rev-{next_version}-seed20261215",
                       "cut_config_id": imp["cut_config_id"],
                       "affected_regions": imp["affected_regions"],
                       "affected_polygons": imp["affected_polygons"],
                       "affected_sheets": imp["affected_sheets"],
                       "changed_points": len(changed), "unexplained": len(unexplained),
                       "impact_report": str(impact_path.relative_to(ROOT)),
                       "pre_decisions": str(rev_engine[prev_version].relative_to(ROOT)),
                       "post_decisions": str(rev_engine[next_version].relative_to(ROOT))})
        prev_version = next_version
    (REPORTS / "revision-ledger.json").write_text(
        json.dumps({"batches": ledger}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    append_registry(registry)

    # ---- 4. million-scale oracle spot checks -----------------------------
    if not args.skip_reference_heavy:
        for name, tag, sample in [("corpus_perf", "perf", 20000),
                                  ("corpus_adverse_perf", "adverseperf", 20000)]:
            eng_path = review_and_register(f"{tag}-full", name, REQUIRED_CUTS[0],
                                           min(args.threads, 16))
            ref_path = REF / f"{tag}-sample.jsonl"
            run_reference(DATA / name, ref_path, sample=sample, seed=11)
            ref_map, _ = load_jsonl_map(ref_path)
            nd, df, nc = compare_decisions(eng_path, ref_path, sample_ids=set(ref_map))
            rec.add(f"correct:{tag}-sample", "scale-oracle",
                    f"{name} engine vs reference on deterministic {sample} stratified sample",
                    nd == 0, f"compared={nc} diffs={nd}")

    # ---- 5. performance / memory gates ------------------------------------
    perf_summary = {}
    if not args.skip_perf:
        batches = 20 if args.quick else args.perf_batches
        tthreads = args.threads
        if args.reuse_perf:
            base_bench = json.loads((PERF / "baseline-bench.json").read_text(encoding="utf-8"))
        else:
            base_bench = run_bench(DATA / "corpus_perf", batches, 5, tthreads,
                                   PERF / "baseline-bench.json")
        perf_summary["baseline_500"] = base_bench
        bps = base_bench["throughput_batches_per_s"]
        p95 = base_bench["p95_ms"]
        mx = base_bench["max_ms"]
        rss_mib = rss_kb(base_bench) / 1024
        primary = bps >= 6.0 and p95 <= 120.0 and mx <= 900.0 and rss_mib <= 320
        relaxed = bps >= 3.5 and p95 <= 180.0 and mx <= 900.0 and rss_mib <= 320
        rec.add("perf:baseline-continuous", "performance",
                f"{batches} continuous batches x 1M points (threads={tthreads})",
                primary or relaxed,
                f"bps={bps:.2f} p95={p95:.1f}ms max={mx:.1f}ms rss={rss_mib:.0f}MiB "
                f"primary={primary} relaxed={relaxed}",
                primary_gate=primary, relaxed_gate=relaxed)

        scale_batches = 10 if args.quick else 20
        if args.reuse_perf:
            scaled = json.loads((PERF / "scaled4x-bench.json").read_text(encoding="utf-8"))
        else:
            scaled = run_bench(DATA / "corpus_perf4x", scale_batches, 2, tthreads,
                               PERF / "scaled4x-bench.json")
        rss4 = rss_kb(scaled) / 1024
        base_rss = rss_kb(base_bench) / 1024
        growth = (rss4 - base_rss) / base_rss if base_rss else 0
        rec.add("mem:scale-4x", "memory",
                "4x points peak RSS growth <= 1.6x baseline",
                growth <= 1.6 and rss4 <= 320,
                f"rss_base={base_rss:.0f}MiB rss_4x={rss4:.0f}MiB growth={growth:.2f}x "
                f"ratio={rss4 / base_rss:.2f}x")
        perf_summary["scaled4x"] = scaled

        cmp_batches = 20 if args.quick else 200
        if args.reuse_perf:
            reg200 = json.loads((PERF / "regular-compare-bench.json").read_text(encoding="utf-8"))
            adv = json.loads((PERF / "adverse-bench.json").read_text(encoding="utf-8"))
        else:
            reg200 = run_bench(DATA / "corpus_perf", cmp_batches, 3, tthreads,
                               PERF / "regular-compare-bench.json")
            adv = run_bench(DATA / "corpus_adverse_perf", cmp_batches, 3, tthreads,
                            PERF / "adverse-bench.json")
        drop = 1 - adv["throughput_batches_per_s"] / reg200["throughput_batches_per_s"]
        adv_rss = rss_kb(adv) / 1024
        rec.add("perf:adverse-tier", "performance",
                "4000-vert/30% pathology tier throughput drop <= 45% and RSS <= 320MiB",
                drop <= 0.45 and adv_rss <= 320,
                f"regular_bps={reg200['throughput_batches_per_s']:.2f} "
                f"adverse_bps={adv['throughput_batches_per_s']:.2f} drop={drop:.2%} "
                f"p95={adv['p95_ms']:.1f}ms max={adv['max_ms']:.1f}ms rss={adv_rss:.0f}MiB")
        perf_summary["regular_compare"] = reg200
        perf_summary["adverse"] = adv
        (PERF / "perf-summary.json").write_text(
            json.dumps(perf_summary, ensure_ascii=False, indent=2), encoding="utf-8")

    # ---- report -----------------------------------------------------------
    overall = rec.all_pass()
    report = {"overall_pass": overall, "generated_at_utc":
              time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "checks": rec.checks}
    (ACC / "acceptance.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    write_markdown(rec.checks, overall)
    print(f"\n[acceptance] OVERALL={'PASS' if overall else 'FAIL'} "
          f"({sum(c['pass'] for c in rec.checks)}/{len(rec.checks)} checks)")
    return 0 if overall else 1


def write_markdown(checks, overall):
    lines = ["# GSB 航道管制归属复核 — 验收报告", "",
             f"生成时间 (UTC): {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}",
             f"总体结论: **{'PASS' if overall else 'FAIL'}** "
             f"（{sum(c['pass'] for c in checks)}/{len(checks)} 项检查通过）", "",
             "| 检查 | 分组 | 结果 | 明细 |", "| --- | --- | --- | --- |"]
    for c in checks:
        detail = str(c["detail"]).replace("|", "\\|").replace("\n", " ")
        if len(detail) > 220:
            detail = detail[:220] + "…"
        lines.append(f"| `{c['id']}` | {c['group']} | "
                     f"{'PASS' if c['pass'] else 'FAIL'} | {detail} |")
    lines.append("")
    lines.append("阈值口径见 `docs/SPEC.md` 第 7 节；原始指标见 `reports/perf/`。")
    (ACC / "acceptance.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
