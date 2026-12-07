"""End-to-end CLI runs plus SQLite fingerprint isolation."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

from legal_verify.cli import main
from legal_verify.ledger import Ledger
from legal_verify.intervals import canonical_registry_fingerprint
from legal_verify.loader import load_samples

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLES = REPO_ROOT / "samples"


def test_cli_verify_writes_artifacts_and_passes_truth(tmp_path):
    out = tmp_path / "out"
    exit_code = main(["verify", str(SAMPLES), str(out), "--quiet"])
    assert exit_code == 0
    truth = json.loads((out / "truth_report.json").read_text(encoding="utf-8"))
    assert truth["all_passed"] is True
    assert (out / "legal_verify.sqlite3").exists()
    manifest = json.loads((out / "ledger_manifest.json").read_text(encoding="utf-8"))
    assert manifest["truth_all_passed"] is True
    assert manifest["fingerprints"]["registry"].startswith(("0", "1", "2", "3", "4", "5", "6", "7", "8", "9", "a", "b", "c", "d", "e", "f"))


def test_module_entrypoint_subprocess(tmp_path):
    out = tmp_path / "sub_out"
    proc = subprocess.run(
        [sys.executable, "-m", "legal_verify", "verify", str(SAMPLES), str(out), "--quiet"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert (out / "verification_summary.md").exists()


def test_ledger_query_by_citation_and_article(tmp_path):
    out = tmp_path / "out"
    assert main(["verify", str(SAMPLES), str(out), "--quiet"]) == 0
    db = out / "legal_verify.sqlite3"
    ledger = Ledger(db)
    payload = ledger.query_citation("C01")
    assert payload["citation"]["adjudicated_version"] == "v2"
    assert len(payload["hops"]) == 2
    assert payload["suggestion"]["kind"] == "version_replace"
    article = ledger.query_article("ART-LIAB")
    ids = {row["citation_id"] for row in article["citations"]}
    assert {"C01", "C02", "C03", "C12"} <= ids
    ledger.close()


def test_same_samples_rerun_keeps_fingerprint_and_runs_history(tmp_path):
    out = tmp_path / "out"
    db = out / "ledger.sqlite3"
    assert main(["verify", str(SAMPLES), str(out), "--db", str(db), "--quiet"]) == 0
    assert main(["verify", str(SAMPLES), str(out), "--db", str(db), "--quiet"]) == 0
    ledger = Ledger(db)
    runs = ledger.list_runs()
    assert len(runs) == 2
    assert runs[0]["status"] == "current"
    assert runs[1]["status"] == "archived"
    assert runs[0]["registry_fingerprint"] == runs[1]["registry_fingerprint"]
    guard = ledger.registry_fingerprint_guard(runs[0]["registry_fingerprint"])
    assert guard["registry_set_changed"] is False
    ledger.close()


def test_registry_change_isolates_old_and_new_accounts(tmp_path):
    out1 = tmp_path / "out1"
    db = tmp_path / "shared.sqlite3"
    assert main(["verify", str(SAMPLES), str(out1), "--db", str(db), "--quiet"]) == 0
    ledger = Ledger(db)
    old_run_id = ledger.current_run_id()
    old_fp = ledger.list_runs()[0]["registry_fingerprint"]
    ledger.close()

    changed_samples = tmp_path / "samples_changed"
    shutil.copytree(SAMPLES, changed_samples)
    registry_path = changed_samples / "version_registry.json"
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    for record in registry["records"]:
        if record["doc_id"] == "ART-LIAB" and record["version_no"] == "v2":
            record["effective_from"] = "2021-06-01"
    registry_path.write_text(json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8")
    changed_fp = canonical_registry_fingerprint(load_samples(changed_samples).versions)

    guard_ledger = Ledger(db)
    guard_before = guard_ledger.registry_fingerprint_guard(changed_fp)
    assert guard_before["registry_set_changed"] is True
    assert guard_before["previous_run_id"] == old_run_id
    guard_ledger.close()

    out2 = tmp_path / "out2"
    main(["verify", str(changed_samples), str(out2), "--db", str(db), "--quiet"])

    ledger = Ledger(db)
    runs = ledger.list_runs()
    assert len(runs) == 2
    new_run = runs[0]
    assert new_run["status"] == "current"
    assert new_run["registry_fingerprint"] != old_fp

    current_c01 = ledger.query_citation("C01")
    assert current_c01["run_id"] == new_run["run_id"]
    old_c01 = ledger.query_citation("C01", run_id=old_run_id)
    assert old_c01["run_id"] == old_run_id
    current_article = ledger.query_article("ART-LIAB")
    assert current_article["run_id"] == new_run["run_id"]
    old_article = ledger.query_article("ART-LIAB", run_id=old_run_id)
    assert old_article["run_id"] == old_run_id
    assert all(hop["run_id"] == current_c01["run_id"] for hop in current_c01["hops"])
    assert all(hop["run_id"] == old_c01["run_id"] for hop in old_c01["hops"])
    ledger.close()
