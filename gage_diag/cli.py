"""Command line interface for the diagnostic kernel."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .kernel import diagnose_payload
from .reference import reference_diagnose


def _read_payload(path: str | None) -> Any:
    if path and path != "-":
        return json.loads(Path(path).read_text(encoding="utf-8"))
    return json.load(sys.stdin)


def _attach_reference(payload: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    if "batches" in payload and isinstance(payload["batches"], list):
        references = []
        for batch in payload["batches"]:
            references.append(
                reference_diagnose(
                    batch.get("records", []),
                    batch.get("config", {}),
                    batch.get("truth"),
                    str(batch.get("batch_id", "")),
                )
            )
        result["reference"] = references
    else:
        result["reference"] = reference_diagnose(
            payload.get("records", []),
            payload.get("config", {}),
            payload.get("truth"),
            str(payload.get("batch_id", "")),
        )
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the repeatability diagnostic kernel on a JSON batch."
    )
    parser.add_argument(
        "input",
        nargs="?",
        default="-",
        help="JSON input path, or '-' to read stdin",
    )
    parser.add_argument(
        "--output",
        "-o",
        default="-",
        help="output JSON path, or '-' for stdout",
    )
    parser.add_argument(
        "--with-reference",
        action="store_true",
        help="also emit the independent reference result (requires truth metadata)",
    )
    args = parser.parse_args(argv)

    payload = _read_payload(args.input)
    try:
        result = diagnose_payload(payload)
    except ValueError as exc:
        result = {
            "status": "rejected",
            "decision": "reject",
            "estimate": None,
            "ci": None,
            "warnings": [str(exc)],
        }
    if args.with_reference:
        result = _attach_reference(payload, result)
    text = json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False)
    if args.output == "-":
        print(text)
    else:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
    return 0

