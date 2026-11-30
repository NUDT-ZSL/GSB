"""Convenience wrapper for the bundled deterministic sample."""

from pathlib import Path

from topk_nucleus.cli import main


ROOT = Path(__file__).resolve().parent


if __name__ == "__main__":
    raise SystemExit(
        main(
            [
                "--config",
                str(ROOT / "configs" / "sample_config.json"),
                "--output",
                str(ROOT / "reports" / "sample_report.json"),
            ]
        )
    )
