"""端到端：demo 流水线产物、CLI 子命令与模块入口。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from archive_index.cli import main as cli_main
from archive_index.demo import run_demo

ROOT = Path(__file__).resolve().parents[1]


def test_run_demo_produces_all_artifacts_and_passes_drills(tmp_path):
    workdir = tmp_path / "demo"
    result = run_demo(workdir, seed=4242, record_count=300, block_size=16)

    assert result["reproducible_byte_identical"] is True
    assert all(query["consistent"] for query in result["queries"])
    assert result["handcheck"]["all_match"] is True
    assert result["drills"]["jump_corruption"]["passed"] is True
    assert result["drills"]["decode_corruption"]["passed"] is True

    expected_files = [
        workdir / "catalog" / "archive_catalog.txt",
        workdir / "catalog" / "term_statistics.json",
        workdir / "samples" / "catalog_invalid_sample.txt",
        workdir / "index" / "index_manifest.json",
        workdir / "index" / "block_accounting.csv",
        workdir / "index" / "byte_accounting.json",
        workdir / "ledger" / "access_ledger.jsonl",
        workdir / "reports" / "query_report.json",
        workdir / "reports" / "query_report.md",
        workdir / "reports" / "term_summary.csv",
        workdir / "reports" / "term_summary.md",
        workdir / "jump_handcheck.md",
        workdir / "demo_summary.md",
        workdir / "demo_result.json",
        workdir / "corrupt_jump_index" / "index_manifest.json",
        workdir / "corrupt_decode_index" / "index_manifest.json",
    ]
    for path in expected_files:
        assert path.exists(), f"缺少产物 {path}"

    summary = (workdir / "demo_summary.md").read_text(encoding="utf-8")
    assert "E_INDEX" in summary
    assert "decode_error" in summary
    assert "手算核对" in summary


def test_cli_search_and_report_in_process(tmp_path, capsys):
    workdir = tmp_path / "cli_demo"
    run_demo(workdir, seed=7, record_count=200, block_size=8)

    exit_code = cli_main(
        [
            "search",
            "--catalog",
            str(workdir / "catalog" / "archive_catalog.txt"),
            "--index",
            str(workdir / "index"),
            "--terms",
            "经济,合同",
            "--year-from",
            "1990",
            "--year-to",
            "2024",
            "--levels",
            "public",
            "--combine",
            "intersect",
            "--ledger",
            str(workdir / "cli_ledger.jsonl"),
            "--query-id",
            "CLI-IN-PROC",
        ]
    )
    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["consistency"]["matches"] is True
    assert payload["consistency"]["diff_count"] == 0

    report_code = cli_main(
        [
            "report",
            "--ledger",
            str(workdir / "cli_ledger.jsonl"),
            "--outdir",
            str(workdir / "cli_reports"),
        ]
    )
    assert report_code == 0
    assert (workdir / "cli_reports" / "query_report.json").exists()


def test_cli_generate_and_validate_subprocess(tmp_path):
    catalog_path = tmp_path / "generated.txt"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "archive_index",
            "generate",
            "--out",
            str(catalog_path),
            "--seed",
            "99",
            "--records",
            "120",
            "--year-mode",
            "ordered",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    generated = json.loads(proc.stdout)
    assert generated["record_count"] == 120
    assert catalog_path.exists()

    index_dir = tmp_path / "idx"
    build_proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "archive_index",
            "build",
            "--catalog",
            str(catalog_path),
            "--index",
            str(index_dir),
            "--block-size",
            "8",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert build_proc.returncode == 0, build_proc.stderr

    validate_proc = subprocess.run(
        [sys.executable, "-m", "archive_index", "validate-index", "--index", str(index_dir), "--deep"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert validate_proc.returncode == 0, validate_proc.stderr
    validation = json.loads(validate_proc.stdout)
    assert validation["deep_ok"] is True


def test_cli_demo_command_subprocess(tmp_path):
    workdir = tmp_path / "subprocess_demo"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "archive_index",
            "demo",
            "--workdir",
            str(workdir),
            "--records",
            "120",
            "--block-size",
            "8",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["handcheck_all_match"] is True
    assert payload["drills_passed"] == {"jump": True, "decode": True}
    assert (workdir / "demo_summary.md").exists()
