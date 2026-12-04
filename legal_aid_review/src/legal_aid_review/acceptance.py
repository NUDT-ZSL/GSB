"""Acceptance checks for the legal-aid review toolkit.

Run with the project virtualenv::

    PYTHONPATH=src .venv/bin/python -m legal_aid_review.acceptance

or via the CLI::

    PYTHONPATH=src .venv/bin/python -m legal_aid_review.cli accept

The checks exercise the fixed generated batch against its embedded speaker
labels and phoneme boundaries, the compensation ranking improvement, the
channel-plosive guard, and the batch-rejection / alignment-error handling for
anomaly fixtures.  Every check prints PASS/FAIL evidence and the process exits
non-zero if any critical check fails.
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

from .report import filter_review_items, write_report_artifacts
from .sample_builder import default_config, generate_batch
from .validate import BatchValidationError, validate_batch
from .wavio import write_wav

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = PROJECT_ROOT / "src"
DEFAULT_BATCH = PROJECT_ROOT / "data" / "batch_v1"


class CheckRunner:
    def __init__(self) -> None:
        self.results: list[tuple[str, bool, str]] = []

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.results.append((name, bool(ok), detail))
        mark = "PASS" if ok else "FAIL"
        print(f"[{mark}] {name}" + (f" — {detail}" if detail else ""))
        return bool(ok)

    @property
    def failures(self) -> list[tuple[str, str]]:
        return [(name, detail) for name, ok, detail in self.results if not ok]


def _checksum_map(batch_dir: Path) -> dict[str, str]:
    return json.loads((batch_dir / "SHA256SUMS.json").read_text(encoding="utf-8"))


def _expect_validation_rejection(runner: CheckRunner, path: Path,
                                 expected_codes: set[str], label: str) -> BatchValidationError | None:
    try:
        validate_batch(path)
        runner.check(f"validation rejects {label}", False, "no BatchValidationError raised")
        return None
    except BatchValidationError as exc:
        codes = {i.code for i in exc.issues}
        ok = expected_codes.issubset(codes)
        runner.check(f"validation rejects {label}", ok,
                     f"codes={sorted(codes)}; expected includes {sorted(expected_codes)}")
        for issue in exc.issues:
            print(f"        - [{issue.code}] {issue.message}")
        return exc


def run_acceptance(batch_dir: str | Path | None = None,
                   work_dir: str | Path | None = None,
                   keep_fixtures: bool = False) -> int:
    runner = CheckRunner()
    batch_dir = Path(batch_dir) if batch_dir else DEFAULT_BATCH
    work = Path(work_dir) if work_dir else Path(tempfile.mkdtemp(prefix="lar_accept_"))
    work.mkdir(parents=True, exist_ok=True)
    print(f"== acceptance work dir: {work}")
    print(f"== canonical batch: {batch_dir}")

    runner.check("numpy available", np.__version__ != "", f"numpy {np.__version__}")
    runner.check("canonical batch manifest exists", (batch_dir / "batch_manifest.json").exists(),
                 str(batch_dir))

    # ------------------------------------------------------------------
    # 1. Constructor determinism (byte-identical repeated runs)
    # ------------------------------------------------------------------
    cfg = default_config()
    det_a = work / "det_a"
    det_b = work / "det_b"
    generate_batch(cfg, det_a)
    generate_batch(cfg, det_b)
    same = _checksum_map(det_a) == _checksum_map(det_b)
    runner.check("constructor byte-identical across repeated runs", same,
                 f"{len(_checksum_map(det_a))} files hashed")

    if (batch_dir / "SHA256SUMS.json").exists():
        fresh = work / "fresh_from_config"
        generate_batch(cfg, fresh)
        canonical_hashes = _checksum_map(batch_dir)
        fresh_hashes = _checksum_map(fresh)
        common = set(canonical_hashes) & set(fresh_hashes)
        mismatched = [p for p in common if canonical_hashes[p] != fresh_hashes[p]]
        runner.check("canonical batch reproduces from declared config",
                     not mismatched and len(common) >= len(canonical_hashes) - 2,
                     f"common={len(common)} mismatched={mismatched[:3]}")

    # ------------------------------------------------------------------
    # 2. Main pipeline on the fixed batch
    # ------------------------------------------------------------------
    from .pipeline import run_pipeline

    result = run_pipeline(batch_dir)
    report = result.report
    runner.check("pipeline completes with no alignment errors",
                 report["summary"]["alignment_error_count"] == 0,
                 f"alignment_errors={report['alignment_errors']}")
    runner.check("validation status ok", report["validation"]["status"] == "ok")

    # 2a. Boundary accuracy against embedded phoneme annotations
    frame_drifts: list[int] = []
    phone_total = 0
    for rid in result.ids:
        alignment = result.alignments[rid]
        ann_path = batch_dir / "annotations" / f"{rid}.json"
        annotation = json.loads(ann_path.read_text(encoding="utf-8"))
        gt_by_index = {p["index"]: p for p in annotation["phonemes"]}
        for boundary in alignment.phones:
            gt = gt_by_index.get(boundary.index)
            if gt is None:
                continue
            phone_total += 1
            frame_drifts.append(max(
                abs(boundary.start_frame - int(gt["start_frame"])),
                abs(boundary.end_frame_exclusive - int(gt["end_frame_exclusive"]))))
    within3 = sum(1 for d in frame_drifts if d <= 3) / max(1, len(frame_drifts))
    mean_drift = float(np.mean(frame_drifts)) if frame_drifts else 99
    runner.check("forced-alignment boundaries match embedded grid (>=90% within 3 frames)",
                 within3 >= 0.90, f"phones={phone_total}, within3={within3:.3f}, mean_drift={mean_drift:.2f} frames")
    monotonic_ok = all(
        all(b.start_frame < b.end_frame_exclusive for b in al.phones)
        for al in result.alignments.values() if al.ok)
    runner.check("alignment boundaries monotonic and non-empty", monotonic_ok)

    # 2b. Phoneme bias localization against injected ground truth
    gt_errors: dict[tuple[str, int], dict] = {}
    for rid in result.ids:
        annotation = json.loads((batch_dir / "annotations" / f"{rid}.json").read_text(encoding="utf-8"))
        for err in annotation.get("ground_truth_errors", []):
            gt_errors[(rid, err["phone_index"])] = err
    findings = report["phoneme_findings"]
    found_by_key: dict[tuple[str, int], list[dict]] = {}
    for finding in findings:
        found_by_key.setdefault((finding["recording_id"], finding["phone_index"]), []).append(finding)
    matched = 0
    kind_matched = 0
    kind_details = []
    for key, err in gt_errors.items():
        hits = found_by_key.get(key, [])
        if hits:
            matched += 1
            if any(h["kind"] == err["kind"] for h in hits):
                kind_matched += 1
            kind_details.append(f"{key[0]}#{key[1]} {err['kind']}->{hits[0]['kind']}")
    runner.check(f"all {len(gt_errors)} injected bias phonemes localized by index",
                 matched == len(gt_errors), f"matched={matched}/{len(gt_errors)}")
    runner.check("detected bias kinds match ground truth",
                 kind_matched == len(gt_errors), f"kind_match={kind_matched}/{len(gt_errors)}; "
                 + "; ".join(kind_details))
    runner.check("phoneme finding list is non-empty", len(findings) > 0, f"findings={len(findings)}")

    phone_plosive_findings = [
        f for f in findings
        if f["channel"] == "phone_narrowband" and f["symbol"] in {"b", "p", "d", "t", "g", "k"}
    ]
    runner.check("no telephone-channel plosive reported as pronunciation error",
                 not phone_plosive_findings, f"plosive_findings={len(phone_plosive_findings)}")
    suppressed = [g for g in report["channel_guards"] if g["suppressed"]]
    runner.check("telephone plosive channel weighting suppresses would-be flags",
                 len(suppressed) >= 9, f"suppressed_guards={len(suppressed)}")

    # 2c. Identity decisions against embedded speaker labels
    matches = report["recording_matches"]
    queries = [m for m in matches if m["role"] == "query"]
    wrong_reject = [m for m in queries if m["identity_verdict"] == "reject"]
    accept_rows = [m for m in queries if m["identity_verdict"] == "accept"]
    top1_correct = sum(1 for m in queries if m["prediction_matches_registered"])
    runner.check("no query is hard-rejected against its registered consultant",
                 not wrong_reject, f"wrong_reject={[m['recording_id'] for m in wrong_reject]}")
    runner.check("most queries top-match the registered candidate",
                 top1_correct >= 10, f"top1_correct={top1_correct}/12")
    runner.check("confident accepts all agree with registered label",
                 all(m["prediction_matches_registered"] for m in accept_rows),
                 f"accepts={[m['recording_id'] for m in accept_rows]}")
    review_rows = [m for m in queries if m["identity_verdict"] == "manual_review"]
    runner.check("manual-review tier is populated for ambiguous cross-channel cases",
                 len(review_rows) >= 3, f"review_queries={[m['recording_id'] for m in review_rows]}")

    rc = report["ranking_comparison"]
    runner.check("CMN compensation improves same-speaker cross-channel ranking percentile",
                 rc["main_cmn"]["mean_percentile_rank_same_cross"]
                 > rc["pre_cmn_no_compensation"]["mean_percentile_rank_same_cross"] + 0.15,
                 f"main={rc['main_cmn']['mean_percentile_rank_same_cross']} "
                 f"pre={rc['pre_cmn_no_compensation']['mean_percentile_rank_same_cross']}")
    runner.check("CMN score-vs-label rank correlation is positive and raw is not",
                 rc["main_cmn"]["spearman_score_vs_cross_same_label"] > 0.20
                 and rc["pre_cmn_no_compensation"]["spearman_score_vs_cross_same_label"] < 0.10,
                 f"main_rho={rc['main_cmn']['spearman_score_vs_cross_same_label']} "
                 f"pre_rho={rc['pre_cmn_no_compensation']['spearman_score_vs_cross_same_label']}")
    runner.check("independent reference scorer correlation and disagreement list produced",
                 isinstance(rc["spearman_main_vs_reference_all_pairs"], float)
                 and len(report["reference_disagreements"]) >= 10,
                 f"rho={rc['spearman_main_vs_reference_all_pairs']}, "
                 f"disagreements={len(report['reference_disagreements'])}")
    runner.check("pair decisions record score + thresholds for every pair",
                 all("score_main_cmn" in p and "threshold_accept_cos" in p
                     and p["verdict_main"] in {"accept", "manual_review", "reject"}
                     for p in report["pair_decisions"]),
                 f"pairs={len(report['pair_decisions'])}")

    # 2d. Report artifacts and filtering
    art_dir = work / "report_artifacts"
    written = write_report_artifacts(report, art_dir)
    expected_files = ["report.json", "report.md", "pair_decisions.csv",
                      "phoneme_findings.csv", "phone_scores.csv", "review_items.csv",
                      "similarity_matrix_main_cmn.csv"]
    missing = [name for name in expected_files if not (art_dir / name).exists()]
    runner.check("report artifacts written", not missing and len(written) >= 10,
                 f"missing={missing} files={len(written)}")
    c02_review = filter_review_items(report, speaker="C02")
    runner.check("review filter by consultant C02 returns only C02 review rows",
                 all(r["registered_speaker"] == "C02" or r["best_candidate"] == "C02"
                     for r in c02_review) and len(c02_review) >= 1,
                 f"rows={[r['recording_id'] for r in c02_review]}")
    phone_review = filter_review_items(report, channel="phone_narrowband")
    runner.check("review filter by phone channel returns only phone rows",
                 all(r["channel"] == "phone_narrowband" for r in phone_review),
                 f"rows={[r['recording_id'] for r in phone_review]}")

    # CLI query smoke (subprocess, uses the same interpreter and src layout)
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run(
        [sys.executable, "-m", "legal_aid_review.cli", "query",
         "--report", str(art_dir / "report.json"), "--review-only", "--format", "json"],
        cwd=str(PROJECT_ROOT), env=env, capture_output=True, text=True, timeout=120)
    cli_ok = proc.returncode == 0
    cli_rows = []
    if cli_ok:
        try:
            cli_rows = json.loads(proc.stdout)
        except json.JSONDecodeError:
            cli_ok = False
    runner.check("CLI query --review-only --format json works", cli_ok and isinstance(cli_rows, list),
                 proc.stderr[-300:] if not cli_ok else f"{len(cli_rows)} rows")

    # ------------------------------------------------------------------
    # 3. Anomaly inputs: whole-batch rejection with locatable messages
    # ------------------------------------------------------------------
    missing_ref = work / "missing_ref"
    cfg_missing = copy.deepcopy(cfg)
    cfg_missing["recordings"] = [r for r in cfg_missing["recordings"] if r["id"] != "REF-C03"]
    generate_batch(cfg_missing, missing_ref)
    exc = _expect_validation_rejection(
        runner, missing_ref, {"MISSING_REFERENCE_SEGMENT"}, "missing candidate reference")
    if exc is not None:
        msg = " ".join(i.message for i in exc.issues)
        runner.check("missing-reference error names candidate C03", "C03" in msg, msg[:160])

    count_bad = work / "count_mismatch"
    generate_batch(cfg, count_bad)
    (count_bad / "annotations" / "REF-C01.json").unlink()
    shutil.copy(count_bad / "audio" / "REF-C02.wav", count_bad / "audio" / "EXTRA.wav")
    _expect_validation_rejection(
        runner, count_bad, {"ANNOTATION_COUNT_MISMATCH", "AUDIO_COUNT_MISMATCH"},
        "annotation/audio count mismatch")

    unknown_ch = work / "unknown_channel"
    generate_batch(cfg, unknown_ch)
    manifest_path = unknown_ch / "batch_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for rec in manifest["recordings"]:
        if rec["id"] == "Q-C01-phone":
            rec["channel"] = "phone_unknown_modem"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    ann_path = unknown_ch / "annotations" / "Q-C01-phone.json"
    ann = json.loads(ann_path.read_text(encoding="utf-8"))
    ann["channel"] = "phone_unknown_modem"
    ann_path.write_text(json.dumps(ann, ensure_ascii=False, indent=2), encoding="utf-8")
    exc = _expect_validation_rejection(
        runner, unknown_ch, {"UNKNOWN_CHANNEL"}, "unknown channel")
    if exc is not None:
        unknown_issues = [i for i in exc.issues if i.code == "UNKNOWN_CHANNEL"]
        loc_ok = any(i.recording_id == "Q-C01-phone" and "phone_unknown_modem" in i.message
                     for i in unknown_issues)
        runner.check("unknown-channel error locates recording and allowed list", loc_ok,
                     unknown_issues[0].message[:200] if unknown_issues else "")

    # ------------------------------------------------------------------
    # 4. Alignment failure on a silence-only recording is reported, not skipped
    # ------------------------------------------------------------------
    silence_batch = work / "silence_batch"
    generate_batch(cfg, silence_batch)
    silence_manifest = json.loads((silence_batch / "batch_manifest.json").read_text(encoding="utf-8"))
    target = next(r for r in silence_manifest["recordings"] if r["id"] == "Q-C04-phone")
    write_wav(silence_batch / target["audio_file"],
              np.zeros(int(target["n_samples"]), dtype=np.float64),
              int(silence_manifest["sample_rate"]))
    silence_result = run_pipeline(silence_batch)
    align_errors = silence_result.report["alignment_errors"]
    silence_err = [e for e in align_errors if e["recording_id"] == "Q-C04-phone"
                   and e["code"] == "ALIGN_NO_SPEECH"]
    runner.check("silence-only recording yields locatable ALIGN_NO_SPEECH error",
                 bool(silence_err), json.dumps(align_errors, ensure_ascii=False)[:300])

    # ------------------------------------------------------------------
    # Summary
    # ------------------------------------------------------------------
    print("\n== acceptance summary ==")
    passed = sum(1 for _, ok, _ in runner.results if ok)
    total = len(runner.results)
    print(f"passed {passed}/{total} checks")
    if runner.failures:
        print("FAILED checks:")
        for name, detail in runner.failures:
            print(f"  - {name}: {detail}")
        if not keep_fixtures:
            print(f"fixture work dir retained at: {work}")
        return 1
    if not keep_fixtures and work_dir is None:
        shutil.rmtree(work, ignore_errors=True)
    print("ALL ACCEPTANCE CHECKS PASSED")
    return 0


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Run legal-aid review acceptance checks")
    parser.add_argument("--batch", default=None)
    parser.add_argument("--work-dir", default=None)
    parser.add_argument("--keep-fixtures", action="store_true")
    args = parser.parse_args()
    return run_acceptance(args.batch, args.work_dir, args.keep_fixtures)


if __name__ == "__main__":
    raise SystemExit(main())
