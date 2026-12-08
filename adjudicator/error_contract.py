"""Verify requirement 8: distinguishable business codes and fail-fast diagnostics."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from .errors import BizCode
from .io_utils import write_json


def _run_cli_argv(argv: list[str]) -> tuple[int, str]:
    """Invoke the CLI main in-process and capture the returned exit code."""
    import contextlib
    import io

    from .cli import main

    err = io.StringIO()
    out = io.StringIO()
    with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
        try:
            code = main(argv)
        except SystemExit as exc:  # pragma: no cover - defensive
            code = int(exc.code) if isinstance(exc.code, int) else 1
    return int(code or 0), err.getvalue() + out.getvalue()


def run_error_contract_checks(reports_dir: str | Path | None = None) -> dict:
    checks: list[dict] = []

    # 1) Missing clip set -> BIZ_DATA_MISSING / exit 2.
    with tempfile.TemporaryDirectory(prefix="adj_err_") as tmp:
        tmp_path = Path(tmp)
        missing_data = tmp_path / "no_data"
        code, diag = _run_cli_argv(
            ["scenario", "matrix", "--data", str(missing_data),
             "--out", str(tmp_path / "out_missing")])
        checks.append({
            "name": "missing_clip_set",
            "expected_code": BizCode.DATA_MISSING, "expected_exit": 2,
            "observed_exit": code,
            "diagnostic_contains_code": BizCode.DATA_MISSING in diag,
            "passed": code == 2 and BizCode.DATA_MISSING in diag,
            "diagnostic_tail": diag.strip().splitlines()[-1][:240] if diag.strip() else "",
        })

        # 2) Malformed clip record (missing required field + bad dimension) ->
        #    BIZ_FORMAT_INVALID / exit 3.
        bad_data = tmp_path / "bad_data"
        bad_data.mkdir()
        bad_clip = {
            "clip_id": "BAD-1", "student_id": "S_C01_00", "class_id": "C01",
            "n_foot": 3, "n_pad": 0, "weight": 1.0, "arrival_position": 0,
            "target": 0.1,
            "features": [[0.0] * 4 for _ in range(3)],  # wrong feature dim
        }
        (bad_data / "clips.jsonl").write_text(
            json.dumps(bad_clip, ensure_ascii=False) + "\n", encoding="utf-8")
        code, diag = _run_cli_argv(
            ["scenario", "matrix", "--data", str(bad_data),
             "--out", str(tmp_path / "out_bad")])
        checks.append({
            "name": "malformed_clip_format",
            "expected_code": BizCode.FORMAT_INVALID, "expected_exit": 3,
            "observed_exit": code,
            "diagnostic_contains_code": BizCode.FORMAT_INVALID in diag,
            "passed": code == 3 and BizCode.FORMAT_INVALID in diag,
            "diagnostic_tail": diag.strip().splitlines()[-1][:240] if diag.strip() else "",
        })

        # 2b) Duplicate clip id -> format invalid.
        dup_data = tmp_path / "dup_data"
        dup_data.mkdir()
        good = {
            "clip_id": "DUP-1", "student_id": "S_C01_00", "class_id": "C01",
            "n_foot": 2, "n_pad": 0, "weight": 1.0, "arrival_position": 0,
            "target": 0.1, "features": [[0.1] * 8 for _ in range(2)],
        }
        (dup_data / "clips.jsonl").write_text(
            json.dumps(good, ensure_ascii=False) + "\n"
            + json.dumps({**good, "arrival_position": 1}, ensure_ascii=False) + "\n",
            encoding="utf-8")
        code, diag = _run_cli_argv(
            ["scenario", "matrix", "--data", str(dup_data),
             "--out", str(tmp_path / "out_dup")])
        checks.append({
            "name": "duplicate_clip_id",
            "expected_code": BizCode.FORMAT_INVALID, "expected_exit": 3,
            "observed_exit": code,
            "diagnostic_contains_code": BizCode.FORMAT_INVALID in diag,
            "passed": code == 3 and BizCode.FORMAT_INVALID in diag,
            "diagnostic_tail": diag.strip().splitlines()[-1][:240] if diag.strip() else "",
        })

        # 3) Seed out of range (too large / negative / non-integer) ->
        #    BIZ_SEED_OUT_OF_RANGE / exit 4, before any generation.
        for label, seed_arg in (("too_large", "99999999999"),
                                ("negative", "-1"),
                                ("non_integer", "not-a-seed")):
            code, diag = _run_cli_argv(
                ["generate", "--data", str(tmp_path / f"gen_{label}"),
                 "--seed", seed_arg])
            checks.append({
                "name": f"seed_out_of_range_{label}",
                "seed_arg": seed_arg,
                "expected_code": BizCode.SEED_OUT_OF_RANGE, "expected_exit": 4,
                "observed_exit": code,
                "diagnostic_contains_code": BizCode.SEED_OUT_OF_RANGE in diag,
                "passed": code == 4 and BizCode.SEED_OUT_OF_RANGE in diag,
                "diagnostic_tail": diag.strip().splitlines()[-1][:240] if diag.strip() else "",
            })

    summary = {
        "scenario": "error_contract",
        "all_passed": all(c["passed"] for c in checks),
        "check_count": len(checks),
        "checks": checks,
        "contract": {
            BizCode.DATA_MISSING: "片段集/快照缺失 -> exit 2",
            BizCode.FORMAT_INVALID: "片段格式不合规/重复/快照不一致 -> exit 3",
            BizCode.SEED_OUT_OF_RANGE: "种子越界或非整数 -> exit 4",
            BizCode.CHECK_FAILED: "验收不变量未达标 -> exit 5",
        },
        "fail_fast": "所有校验在引擎/缩放器构造之前完成；每次运行均为全新进程与全新 LossScaler，"
                      "不存在沿用上一窗口缩放因子与计数的路径。",
    }
    if reports_dir is not None:
        write_json(Path(reports_dir) / "error_contract.json", summary)
    return summary
