#!/usr/bin/env python3
"""Deterministic NightWatch fixed-width corpus generator."""

from __future__ import annotations

import argparse
import hashlib
import json
import random
from pathlib import Path

from nwlib import Spec, parse_spec, render_record

SEED = 20261211


def decimal_sample(
    rng: random.Random,
    *,
    extreme: bool,
    negative_zero_rate: float,
    exponent_rate: float,
    width: int,
) -> str:
    if rng.random() < negative_zero_rate:
        fraction = rng.randint(0, min(10, width - 6))
        return "-0." + ("0" * fraction) + "e+00"
    if extreme:
        exponent = rng.randint(-300, 300)
    else:
        exponent = rng.randint(-8, 6)
    coefficient_length = rng.randint(1, 10)
    coefficient = str(rng.randint(1, 9))
    if coefficient_length > 1:
        coefficient += "".join(str(rng.randint(0, 9)) for _ in range(coefficient_length - 1))
    sign = "-" if rng.random() < 0.5 else ""
    if exponent_rate and rng.random() < exponent_rate:
        if len(coefficient) > 1:
            mantissa = coefficient[0] + "." + coefficient[1:]
        else:
            mantissa = coefficient
        text = f"{sign}{mantissa}e{'+' if exponent >= 0 else '-'}{abs(exponent)}"
        if len(text) <= width:
            return text
    scale = rng.randint(0, 8)
    text = f"{sign}{coefficient}"
    if scale:
        if len(text) + 1 + scale > width:
            scale = max(0, width - len(text) - 1)
        if scale:
            text += "." + ("0" * scale)
    return text


def make_line(
    spec: Spec,
    view_id: int,
    observed_at: int,
    brightness: str,
    background: str,
    detection: int,
) -> str:
    return render_record(
        {
            "view_id": str(view_id),
            "observed_at": str(observed_at),
            "target_brightness": brightness,
            "sky_background": background,
            "detection_count": str(detection),
        },
        spec,
    )


def generate_regular(path: Path, spec: Spec, lines: int, views: int) -> None:
    rng = random.Random(SEED)
    brightness = spec.field("target_brightness")
    background = spec.field("sky_background")
    with path.open("w", encoding="utf-8", newline="\n") as output:
        for index in range(lines):
            view = index % views + 1
            timestamp = 20261211000000000 + index
            target = decimal_sample(
                rng,
                extreme=False,
                negative_zero_rate=0.004,
                exponent_rate=0.12,
                width=brightness.width,
            )
            sky = decimal_sample(
                rng,
                extreme=False,
                negative_zero_rate=0.002,
                exponent_rate=0.18,
                width=background.width,
            )
            detection = int(rng.random() * 1_000_000)
            output.write(make_line(spec, view, timestamp, target, sky, detection))
            output.write("\n")


def generate_extreme(path: Path, spec: Spec, lines: int, views: int) -> None:
    rng = random.Random(SEED + 17)
    brightness = spec.field("target_brightness")
    background = spec.field("sky_background")
    with path.open("w", encoding="utf-8", newline="\n") as output:
        for index in range(lines):
            view = index % views + 1
            timestamp = 20261211000000000 + index * 3
            target = decimal_sample(
                rng,
                extreme=True,
                negative_zero_rate=0.32,
                exponent_rate=0.72,
                width=brightness.width,
            )
            sky = decimal_sample(
                rng,
                extreme=True,
                negative_zero_rate=0.30,
                exponent_rate=0.78,
                width=background.width,
            )
            detection = (
                9_999_999_999
                if index % 97 == 0
                else rng.randint(0, 9_999_999)
            )
            output.write(make_line(spec, view, timestamp, target, sky, detection))
            output.write("\n")


def generate_edge(path: Path, spec: Spec) -> None:
    brightness = spec.field("target_brightness")
    background = spec.field("sky_background")
    targets = [
        "-0.000000000e+00",
        "-0.0000000000e+00",
        "-0.00000000000e+00",
        "-1.234567890e+300",
        "-1.234567890e-300",
        "1.2345678901e+300",
        "9.9999999999e-301",
        "-9.9999999999e+300",
    ]
    backgrounds = [
        "-0.000000000e+00",
        "1.0000000000e-300",
        "-9.9999999999e+300",
        "9.9999999999e-301",
        "-1.234567890e-300",
    ]
    lines: list[str] = []
    for index in range(64):
        target = targets[index % len(targets)]
        sky = backgrounds[index % len(backgrounds)]
        if len(target) > brightness.width:
            raise AssertionError(f"edge target too wide: {target!r}")
        if len(sky) > background.width:
            raise AssertionError(f"edge background too wide: {sky!r}")
        lines.append(
            make_line(
                spec,
                (index % 8) + 1,
                20261211000000000 + index,
                target,
                sky,
                (index * 1_000_003) % 10_000_000_000,
            )
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def file_info(path: Path) -> dict[str, object]:
    data = path.read_bytes()
    return {
        "path": path.name,
        "lines": data.count(b"\n"),
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", default="config/nightwatch.fwspec")
    parser.add_argument("--out", default="artifacts/corpus")
    parser.add_argument("--regular-lines", type=int, default=120_000)
    parser.add_argument("--extreme-lines", type=int, default=40_000)
    parser.add_argument("--scale1-lines", type=int, default=50_000)
    args = parser.parse_args()
    spec = parse_spec(args.spec)
    root = Path(args.out)
    root.mkdir(parents=True, exist_ok=True)

    regular = root / "regular.txt"
    extreme = root / "extreme.txt"
    edge = root / "edge.txt"
    scale1 = root / "scale1.txt"
    scale4 = root / "scale4x.txt"
    chunk_source = root / "chunk-source.txt"

    generate_regular(regular, spec, args.regular_lines, 2048)
    generate_extreme(extreme, spec, args.extreme_lines, 4096)
    generate_edge(edge, spec)
    generate_regular(scale1, spec, args.scale1_lines, args.scale1_lines)
    # Four times the rows, same view cardinality, so the memory check isolates
    # row-count scaling from a deliberately growing coverage map.
    with scale1.open("rb") as source, scale4.open("wb") as output:
        data = source.read()
        for _ in range(4):
            output.write(data)
    with regular.open("rb") as source, chunk_source.open("wb") as output:
        for _ in range(12_000):
            line = source.readline()
            if not line:
                break
            output.write(line)

    manifest = {
        "schema": "nightwatch-corpus-manifest/v1",
        "seed": SEED,
        "spec": {
            "path": spec.path.name,
            "spec_id": spec.spec_id,
            "platform_version": spec.platform_version,
            "sha256": spec.sha256,
        },
        "files": {
            path.stem: file_info(path)
            for path in (regular, extreme, edge, scale1, scale4, chunk_source)
        },
    }
    (root / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
