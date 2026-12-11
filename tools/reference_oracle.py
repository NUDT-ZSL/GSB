#!/usr/bin/env python3
"""Independent whole-file reference for the sparse normal-equation model.

This implementation deliberately does not share the C++ CSR builder or its
deduplication code.  It groups raw records in a dictionary, extracts one
canonical record per (band, endpoint, endpoint) key, then evaluates

    N x = rhs
    correction = (rhs - N x) / diag(N)

with ``math.fsum``.  It is intended for acceptance and audit, not for the
steady-state business loop.
"""

from __future__ import annotations

import argparse
import math
import os
from array import array
from pathlib import Path
from typing import Iterable


def normalize(value: str) -> str:
    return "".join(
        ch.lower()
        for ch in value.strip().lstrip("\ufeff")
        if ch not in "_-.:/()[]" and not ch.isspace()
    )


POINT_ALIASES = {
    "pointid": "id",
    "point": "id",
    "id": "id",
    "pid": "id",
    "code": "id",
    "name": "id",
    "controlpoint": "id",
    "点号": "id",
    "控制点号": "id",
    "编号": "id",
    "点名": "id",
    "coordinate": "coordinate",
    "coord": "coordinate",
    "x": "coordinate",
    "z": "coordinate",
    "height": "coordinate",
    "approxcoordinate": "coordinate",
    "approximatecoordinate": "coordinate",
    "value": "coordinate",
    "近似坐标": "coordinate",
    "近似坐标整数缩比值": "coordinate",
    "坐标": "coordinate",
    "坐标缩比": "coordinate",
    "整数量化值": "coordinate",
    "type": "type",
    "pointtype": "type",
    "kind": "type",
    "category": "type",
    "点类型": "type",
    "类型": "type",
    "控制点类型": "type",
    "valid": "valid",
    "validflag": "valid",
    "enabled": "valid",
    "active": "valid",
    "有效标志": "valid",
    "有效": "valid",
    "是否有效": "valid",
}

EDGE_ALIASES = {
    "from": "from",
    "start": "from",
    "source": "from",
    "src": "from",
    "u": "from",
    "frompoint": "from",
    "startpoint": "from",
    "起点": "from",
    "起点点号": "from",
    "始点": "from",
    "to": "to",
    "end": "to",
    "target": "to",
    "dst": "to",
    "v": "to",
    "topoint": "to",
    "endpoint": "to",
    "终点点号": "to",
    "终点": "to",
    "止点": "to",
    "band": "band",
    "bandid": "band",
    "channel": "band",
    "observationband": "band",
    "波段": "band",
    "波段标识": "band",
    "观测波段": "band",
    "observation": "observation",
    "obs": "observation",
    "measurement": "observation",
    "vector": "observation",
    "delta": "observation",
    "d": "observation",
    "value": "observation",
    "观测": "observation",
    "观测向量": "observation",
    "观测向量整数量化值": "observation",
    "整数量化值": "observation",
    "weight": "weight",
    "w": "weight",
    "precision": "weight",
    "p": "weight",
    "边权": "weight",
    "权重": "weight",
    "观测权": "weight",
    "void": "void",
    "voided": "void",
    "disabled": "void",
    "invalid": "void",
    "deleted": "void",
    "canceled": "void",
    "cancelled": "void",
    "作废": "void",
    "作废标记": "void",
    "废弃": "void",
}

TRUE_WORDS = {
    "1",
    "true",
    "yes",
    "y",
    "on",
    "invalid",
    "disabled",
    "void",
    "voided",
    "作废",
    "是",
    "关闭",
}
FALSE_WORDS = {
    "0",
    "false",
    "no",
    "n",
    "off",
    "valid",
    "enabled",
    "有效",
    "否",
    "正常",
}


def parse_bool(value: str, default: bool) -> bool:
    word = normalize(value)
    if not word:
        return default
    if word in TRUE_WORDS:
        return True
    if word in FALSE_WORDS:
        return False
    return default


def read_table(path: Path, aliases: dict[str, str]) -> tuple[list[dict[str, str]], list[str]]:
    with path.open("r", encoding="utf-8", newline="") as stream:
        lines = [line.rstrip("\r\n").lstrip("\ufeff") for line in stream]
    lines = [line for line in lines if line.strip() and not line.startswith("#")]
    if not lines:
        return [], []
    delimiter = "\t"
    for candidate in ("\t", ",", ";", "|"):
        if candidate in lines[0]:
            delimiter = candidate
            break
    fields = [part.strip() for part in lines[0].split(delimiter)]
    canonical = [aliases.get(normalize(field)) for field in fields]
    has_header = any(item is not None for item in canonical)
    rows: list[dict[str, str]] = []
    if not has_header:
        canonical = list(aliases.values())
        start = 0
    else:
        start = 1
    for line in lines[start:]:
        parts = [part.strip() for part in line.split(delimiter)]
        row: dict[str, str] = {}
        for index, name in enumerate(canonical):
            if name is not None and index < len(parts):
                row.setdefault(name, parts[index])
        rows.append(row)
    return rows, canonical


def load_points(path: Path) -> list[tuple[str, int, str, bool]]:
    rows, _ = read_table(path, POINT_ALIASES)
    points: list[tuple[str, int, str, bool]] = []
    for row in rows:
        identifier = row.get("id", "").strip()
        if not identifier:
            continue
        try:
            coordinate = int(float(row.get("coordinate", "0") or 0))
        except ValueError:
            coordinate = 0
        points.append(
            (
                identifier,
                coordinate,
                row.get("type", ""),
                parse_bool(row.get("valid", "1"), True),
            )
        )
    points.sort()
    unique: list[tuple[str, int, str, bool]] = []
    for point in points:
        if not unique or unique[-1][0] != point[0]:
            unique.append(point)
    return unique


def load_edge_stream(path: Path) -> Iterable[tuple[str, str, str, int, float, bool]]:
    with path.open("r", encoding="utf-8", newline="") as stream:
        first = ""
        for line in stream:
            first = line.rstrip("\r\n").lstrip("\ufeff")
            if first.strip() and not first.startswith("#"):
                break
        if not first:
            return
        delimiter = "\t"
        for candidate in ("\t", ",", ";", "|"):
            if candidate in first:
                delimiter = candidate
                break
        first_fields = [part.strip() for part in first.split(delimiter)]
        canonical = [EDGE_ALIASES.get(normalize(field)) for field in first_fields]
        has_header = any(item is not None for item in canonical)
        if not has_header:
            canonical = ["from", "to", "band", "observation", "weight", "void"]

        def parse_line(line: str):
            fields = [part.strip() for part in line.split(delimiter)]
            row: dict[str, str] = {}
            for index, name in enumerate(canonical):
                if name is not None and index < len(fields):
                    row.setdefault(name, fields[index])
            if not row.get("from") or not row.get("to"):
                return None
            band = row.get("band", "0") or "0"
            try:
                observation = int(float(row.get("observation", "0") or 0))
            except ValueError:
                observation = 0
            try:
                weight = float(row.get("weight", "1") or 1)
            except ValueError:
                weight = 1.0
            voided = parse_bool(row.get("void", "0"), False)
            return row["from"], row["to"], band, observation, weight, voided

        if not has_header:
            parsed = parse_line(first)
            if parsed is not None:
                yield parsed
        for line in stream:
            parsed = parse_line(line.rstrip("\r\n"))
            if parsed is not None:
                yield parsed


def reason_name(
    valid: bool,
    accepted_degree: int,
    raw_incident: int,
    void_incident: int,
    self_loops: int,
    max_correction: float,
    limit: float,
) -> str:
    if not valid:
        return "invalid_flag"
    if accepted_degree > 0:
        return "correction_out_of_range" if max_correction > limit else "accepted"
    if raw_incident == 0:
        return "isolated"
    if self_loops == raw_incident:
        return "self_loop_only"
    if void_incident == raw_incident:
        return "all_edges_void"
    return "no_accepted_edge"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--points", type=Path)
    parser.add_argument("--edges", type=Path)
    parser.add_argument("--corpus", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--correction-limit", type=float, default=1_000_000.0)
    args = parser.parse_args()

    if args.corpus is not None:
        points_path = args.corpus / "points.tsv"
        edges_path = args.corpus / "edges.tsv"
    else:
        if args.points is None or args.edges is None:
            parser.error("provide --corpus or both --points and --edges")
        points_path = args.points
        edges_path = args.edges

    points = load_points(points_path)
    point_index = {point[0]: index for index, point in enumerate(points)}
    n = len(points)

    bands = set()
    raw_incident = array("I", [0]) * n
    accepted_incident = array("I", [0]) * n
    void_incident = array("I", [0]) * n
    self_loop_incident = array("I", [0]) * n

    # key -> [group_size, best_nonvoid_candidate]
    groups: dict[tuple[str, int, int], list] = {}
    for from_id, to_id, band, observation, weight, voided in load_edge_stream(edges_path):
        bands.add(band)
        u = point_index.get(from_id)
        v = point_index.get(to_id)
        if u is None or v is None:
            continue
        if u > v:
            u, v = v, u
            observation = -observation
        self_loop = u == v
        invalid_endpoint = not points[u][3] or not points[v][3]
        invalid_weight = not (weight > 0.0)
        raw_incident[u] += 1
        if not self_loop:
            raw_incident[v] += 1
        if voided:
            void_incident[u] += 1
            if not self_loop:
                void_incident[v] += 1
        if self_loop:
            self_loop_incident[u] += 1
        key = (band, u, v)
        group = groups.get(key)
        if group is None:
            group = [0, None]
            groups[key] = group
        group[0] += 1
        eligible = (
            not voided
            and not self_loop
            and not invalid_endpoint
            and not invalid_weight
        )
        if eligible:
            candidate = (observation, weight)
            if group[1] is None or candidate < group[1]:
                group[1] = candidate

    band_names = sorted(bands) if bands else ["0"]
    band_index = {band: index for index, band in enumerate(band_names)}
    band_count = len(band_names)

    account_count = n * band_count
    diag = array("d", [0.0]) * account_count
    rhs = array("d", [0.0]) * account_count
    accepted_band = array("H")
    accepted_u = array("I")
    accepted_v = array("I")
    accepted_weight = array("d")

    for (band, u, v), (_, candidate) in groups.items():
        if candidate is None:
            continue
        observation, weight = candidate
        b = band_index[band]
        accepted_band.append(b)
        accepted_u.append(u)
        accepted_v.append(v)
        accepted_weight.append(weight)
        accepted_incident[u] += 1
        accepted_incident[v] += 1
        diag[u * band_count + b] += weight
        diag[v * band_count + b] += weight
        rhs[u * band_count + b] -= weight * observation
        rhs[v * band_count + b] += weight * observation
    del groups

    edge_count = len(accepted_weight)
    row_count = array("I", [0]) * (n * band_count)
    for index in range(edge_count):
        b = accepted_band[index]
        row_count[accepted_u[index] * band_count + b] += 1
        row_count[accepted_v[index] * band_count + b] += 1
    for point in range(n):
        for b in range(band_count):
            if diag[point * band_count + b] != 0.0:
                row_count[point * band_count + b] += 1

    offsets = array("Q", [0]) * (n * (band_count + 1))
    total = 0
    for point in range(n):
        base = point * (band_count + 1)
        for b in range(band_count):
            offsets[base + b] = total
            total += row_count[point * band_count + b]
        offsets[base + band_count] = total
    col = array("I", [0]) * total
    value = array("d", [0.0]) * total
    cursor = array("Q", offsets)
    for point in range(n):
        base = point * (band_count + 1)
        for b in range(band_count):
            diagonal = diag[point * band_count + b]
            if diagonal != 0.0:
                position = cursor[base + b]
                col[position] = point
                value[position] = diagonal
                cursor[base + b] += 1
    for index in range(edge_count):
        b = accepted_band[index]
        u = accepted_u[index]
        v = accepted_v[index]
        weight = accepted_weight[index]
        ub = u * (band_count + 1) + b
        vb = v * (band_count + 1) + b
        position = cursor[ub]
        col[position] = v
        value[position] = -weight
        cursor[ub] += 1
        position = cursor[vb]
        col[position] = u
        value[position] = -weight
        cursor[vb] += 1

    corrections = array("d", [0.0]) * account_count
    numerators = array("d", [0.0]) * account_count
    max_correction = array("d", [0.0]) * n
    for point in range(n):
        base = point * (band_count + 1)
        for b in range(band_count):
            begin = offsets[base + b]
            end = offsets[base + b + 1]
            products = (
                value[index] * points[col[index]][1]
                for index in range(begin, end)
            )
            product = math.fsum(products)
            account = point * band_count + b
            numerator = rhs[account] - product
            numerators[account] = numerator
            diagonal = diag[account]
            correction = numerator / diagonal if diagonal != 0.0 else 0.0
            corrections[account] = correction
            max_correction[point] = max(max_correction[point], abs(correction))

    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / "point_bands.tsv").open("w", encoding="utf-8") as out:
        out.write(
            "point_id\tband\tcorrection\tnumerator\tnormal_diag\tnormal_rhs\n"
        )
        for point, (identifier, _coordinate, _type, _valid) in enumerate(points):
            for b, band in enumerate(band_names):
                account = point * band_count + b
                out.write(
                    f"{identifier}\t{band}\t{corrections[account]:.17g}\t"
                    f"{numerators[account]:.17g}\t{diag[account]:.17g}\t"
                    f"{rhs[account]:.17g}\n"
                )

    for name, source in (("normal_diag.tsv", diag), ("normal_rhs.tsv", rhs)):
        with (args.out / name).open("w", encoding="utf-8") as out:
            out.write("point_id\tband\tvalue\n")
            for point, (identifier, _coordinate, _type, _valid) in enumerate(points):
                for b, band in enumerate(band_names):
                    out.write(
                        f"{identifier}\t{band}\t"
                        f"{source[point * band_count + b]:.17g}\n"
                    )

    with (args.out / "normal_entries.tsv").open("w", encoding="utf-8") as out:
        out.write(
            "band\trow_index\trow_point\tcol_index\tcol_point\tkind\tvalue\n"
        )
        for row, (identifier, _coordinate, _type, _valid) in enumerate(points):
            row_base = row * (band_count + 1)
            for b, band in enumerate(band_names):
                begin = offsets[row_base + b]
                end = offsets[row_base + b + 1]
                positions = sorted(range(begin, end), key=lambda index: col[index])
                for position in positions:
                    target = col[position]
                    kind = "diagonal" if target == row else "offdiagonal"
                    out.write(
                        f"{band}\t{row}\t{identifier}\t{target}\t"
                        f"{points[target][0]}\t{kind}\t{value[position]:.17g}\n"
                    )

    with (args.out / "point_verdicts.tsv").open("w", encoding="utf-8") as out:
        out.write(
            "point_id\tcoordinate\tpoint_type\tsource_valid\tdecision\t"
            "trusted\treason\tcorrection_total\taccepted_degree\tvoid_edges\t"
            "self_loops\tduplicate_edges\n"
        )
        for point, (identifier, coordinate, point_type, valid) in enumerate(points):
            reason = reason_name(
                valid,
                accepted_incident[point],
                raw_incident[point],
                void_incident[point],
                self_loop_incident[point],
                max_correction[point],
                args.correction_limit,
            )
            accepted = reason == "accepted"
            total_correction = math.fsum(
                corrections[point * band_count + b] for b in range(band_count)
            )
            out.write(
                f"{identifier}\t{coordinate}\t{point_type}\t"
                f"{1 if valid else 0}\t"
                f"{'accepted' if accepted else 'rejected'}\t"
                f"{'trusted' if accepted else 'untrusted'}\t{reason}\t"
                f"{total_correction:.17g}\t{accepted_incident[point]}\t"
                f"{void_incident[point]}\t{self_loop_incident[point]}\t0\n"
            )

    summary_path = args.out / "summary.txt"
    summary_path.write_text(
        f"points={n}\naccepted_edges={edge_count}\nbands={band_count}\n"
        f"csr_nonzeros={total}\ncorrection_limit={args.correction_limit:.17g}\n",
        encoding="utf-8",
    )
    print(
        f"oracle_ok points={n} accepted_edges={edge_count} "
        f"bands={band_count} csr_nonzeros={total}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
