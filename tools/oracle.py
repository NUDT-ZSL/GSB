#!/usr/bin/env python3
"""Independent fixed-width archive oracle.

The oracle parses the archive and the format description directly in Python.
It does not call the C++ library and is used as the per-field expected text.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from nwlib import (
    aggregate_line,
    parse_grade_bounds,
    parse_line,
    parse_spec,
    render_expected,
    totals_from_views,
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", required=True)
    parser.add_argument("--input", required=True)
    parser.add_argument("--expected-out", required=True)
    parser.add_argument("--summary-out", required=True)
    args = parser.parse_args()

    spec = parse_spec(args.spec)
    bounds = parse_grade_bounds(spec)
    input_path = Path(args.input)
    expected_path = Path(args.expected_out)
    expected_path.parent.mkdir(parents=True, exist_ok=True)
    output_hash = hashlib.sha256()
    input_hash = hashlib.sha256()
    views: dict[int, dict[str, object]] = {}
    lines = 0
    with input_path.open("rb") as source, expected_path.open("wb") as output:
        for physical in source:
            input_hash.update(physical)
            line = physical[:-1] if physical.endswith(b"\n") else physical
            parsed = parse_line(line, spec)
            expected = render_expected(parsed, spec).encode("utf-8") + b"\n"
            output.write(expected)
            output_hash.update(expected)
            aggregate_line(parsed, spec, bounds, views)
            lines += 1

    totals = totals_from_views(views, [label for label, _ in spec.grades])
    sorted_views = []
    for view_id in sorted(views):
        state = views[view_id]
        sorted_views.append(
            {
                "view_id": view_id,
                "records": state["records"],
                "detected_rows": state["detected_rows"],
                "detection_sum": state["detection_sum"],
                "min_observed_at": state["min_observed_at"],
                "max_observed_at": state["max_observed_at"],
                "brightness_grade_counts": state["grades"],
            }
        )
    summary = {
        "schema": "nightwatch-process-summary/v1",
        "engine": "python-oracle",
        "versions": {
            "platform_version": spec.platform_version,
            "format_spec_id": spec.spec_id,
            "format_spec_sha256": spec.sha256,
            "layout_sha256": spec.layout_sha256,
            "input_sha256": input_hash.hexdigest(),
            "output_sha256": output_hash.hexdigest(),
            "reader_compatibility": "nightwatch-fixed-width-reader/v1",
        },
        "batch": {
            "source": input_path.name,
            "line_count": lines,
            "line_width": spec.line_width,
            "field_count": len(spec.fields),
        },
        "format": {
            "layout_sha256": spec.layout_sha256,
            "fields": [
                {
                    "name": field.name,
                    "start": field.start,
                    "end": field.end,
                    "width": field.width,
                }
                for field in spec.fields
            ],
        },
        "coverage": {
            "record_count": totals["records"],
            "detected_rows": totals["detected_rows"],
            "detection_sum": totals["detection_sum"],
            "min_observed_at": totals["min_observed_at"],
            "max_observed_at": totals["max_observed_at"],
            "brightness_grade_counts": totals["grades"],
            "views": sorted_views,
        },
    }
    Path(args.summary_out).write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
