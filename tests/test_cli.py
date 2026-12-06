from __future__ import annotations

import json
import tempfile
from pathlib import Path

from alias_kernel.cli import main


def test_cli_run_and_query_round_trip(capsys):
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "run"
        code = main(
            [
                "run",
                "--out",
                str(out),
                "--benchmark-warmups",
                "0",
                "--benchmark-repeats",
                "1",
            ]
        )
        assert code == 0
        summary = json.loads(capsys.readouterr().out)
        assert summary["verification"]["consistent"] is True
        assert (out / "run_report.json").exists()
        assert (out / "group_plan.csv").exists()
        assert (out / "ledger.sqlite3").exists()

        ledger = out / "ledger.sqlite3"
        code = main(
            [
                "query",
                "--ledger",
                str(ledger),
                "--group",
                "g05_extreme_sparse",
            ]
        )
        assert code == 0
        queried = json.loads(capsys.readouterr().out)
        assert queried["group"]["plan"]["strategy"] == "intra_group_block"
        assert queried["group"]["rationale"]
