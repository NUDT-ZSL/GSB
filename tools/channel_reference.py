#!/usr/bin/env python3
"""Independent exact reference oracle for gsb-channel bundles.

This implementation shares only the written semantic contract
(docs/SPEC.md) with the C++ engine; it evaluates every polygon edge for
every point with vectorized exact integer predicates (no spatial index),
so agreement with the C++ binary validates the grid acceleration.

Usage:
  python3 channel_reference.py --bundle data/corpora/corpus_std \
      --out reports/ref/std.jsonl [--sample 20000 --seed 7]
"""
from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

import numpy as np


def read_tsv_rows(path: Path):
    rows = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n").rstrip("\r")
            if not line or line.startswith("#"):
                continue
            rows.append(line.split("\t"))
    return rows


def parse_vertices(field: str):
    verts = []
    for token in field.split(";"):
        if not token:
            continue
        x, y = token.split(",")
        verts.append((int(x), int(y)))
    return verts


def load_bundle(bundle_dir: Path):
    region_map = {}
    for row in read_tsv_rows(bundle_dir / "polygon_region.tsv"):
        region_map[int(row[0])] = int(row[1])
    polygons = []
    repeated = {}
    for row in read_tsv_rows(bundle_dir / "polygons.tsv"):
        pid = int(row[0])
        verts = parse_vertices(row[2])
        arr = np.asarray(verts, dtype=np.int64)
        counts: dict[tuple[int, int], int] = {}
        for x, y in verts:
            key = (x, y)
            counts[key] = counts.get(key, 0) + 1
        repeated[pid] = {k for k, c in counts.items() if c >= 2}
        polygons.append({"pid": pid, "rid": region_map[pid], "verts": arr, "n": len(verts)})
    point_rows = read_tsv_rows(bundle_dir / "points.tsv")
    pids = np.asarray([int(r[0]) for r in point_rows], dtype=np.int64)
    px = np.asarray([int(r[1]) for r in point_rows], dtype=np.int64)
    py = np.asarray([int(r[2]) for r in point_rows], dtype=np.int64)
    return polygons, region_map, repeated, pids, px, py


def ray_crossing_edges(verts: np.ndarray, p: tuple[int, int]):
    """Scalar exact half-open ray cast; returns 0-based crossing edge ids."""
    px, py = p
    n = len(verts)
    hits = []
    for e in range(n):
        x1, y1 = int(verts[e][0]), int(verts[e][1])
        x2, y2 = int(verts[(e + 1) % n][0]), int(verts[(e + 1) % n][1])
        if (y1 > py) == (y2 > py):
            continue
        dx, dy = x2 - x1, y2 - y1
        cr = dx * (py - y1) - dy * (px - x1)
        if (cr > 0 and dy > 0) or (cr < 0 and dy < 0):
            hits.append(e)
    return hits


def decide(bundle_dir: Path, sample: int = 0, seed: int = 7):
    polygons, _region_map, repeated, pids, px, py = load_bundle(bundle_dir)
    total = len(pids)
    if sample and sample < total:
        idx = sorted(random.Random(seed).sample(range(total), sample))
        pids = pids[idx]
        px = px[idx]
        py = py[idx]
    npts = len(pids)

    contacts: list[list[tuple[int, int]]] = [[] for _ in range(npts)]
    inside_rids: list[list[int]] = [[] for _ in range(npts)]
    inside_poly: list[dict[int, bool]] = [dict() for _ in range(npts)]

    for poly in polygons:
        pid = poly["pid"]
        rid = poly["rid"]
        verts = poly["verts"]
        n = poly["n"]
        parity = np.zeros(npts, dtype=np.int8)
        for e in range(n):
            x1 = int(verts[e][0]); y1 = int(verts[e][1])
            x2 = int(verts[(e + 1) % n][0]); y2 = int(verts[(e + 1) % n][1])
            dx = np.int64(x2 - x1)
            dy = np.int64(y2 - y1)
            cr = dx * (py - np.int64(y1)) - dy * (px - np.int64(x1))
            minx, maxx = min(x1, x2), max(x1, x2)
            miny, maxy = min(y1, y2), max(y1, y2)
            onseg = (cr == 0) & (px >= minx) & (px <= maxx) & (py >= miny) & (py <= maxy)
            for i in np.flatnonzero(onseg):
                contacts[int(i)].append((pid, e))
            straddle = (np.asarray(y1 > py) != np.asarray(y2 > py))
            right = ((cr > 0) & (dy > 0)) | ((cr < 0) & (dy < 0))
            toggle = straddle & right
            parity ^= toggle.astype(np.int8)
        inside_idx = np.flatnonzero(parity == 1)
        for i in inside_idx:
            ii = int(i)
            inside_rids[ii].append(rid)
            inside_poly[ii][pid] = True

    decisions = []
    for i in range(npts):
        point_id = int(pids[i])
        p = (int(px[i]), int(py[i]))
        contact_by_poly: dict[int, list[int]] = {}
        for pid, e in contacts[i]:
            contact_by_poly.setdefault(pid, []).append(e)
        candidate_regions = set(inside_rids[i])
        for pid in contact_by_poly:
            candidate_regions.add(_region_of(polygons, pid))

        if not candidate_regions:
            decisions.append({
                "point_id": point_id, "region_id": 0, "review": 0,
                "reasons": [], "boundary_edges": [],
            })
            continue

        region_id = min(candidate_regions)
        reasons = []
        self_contact = False
        edge_objs = []
        if contact_by_poly:
            reasons.append("boundary")
            for pid in sorted(contact_by_poly):
                locals_ = sorted(contact_by_poly[pid])
                poly = _poly_by_pid(polygons, pid)
                n = poly["n"]
                if p in repeated[pid]:
                    self_contact = True
                if len(locals_) >= 3:
                    self_contact = True
                for a in range(len(locals_)):
                    for b in range(a + 1, len(locals_)):
                        ea, eb = locals_[a], locals_[b]
                        adjacent = (ea + 1) % n == eb or (eb + 1) % n == ea
                        if not adjacent:
                            self_contact = True
                for e in locals_:
                    edge_objs.append({"polygon_id": pid, "edge_index": e,
                                      "edge_no": e + 1, "role": "contact"})
            edge_objs.sort(key=lambda o: (o["polygon_id"], o["edge_index"]))
        if len(candidate_regions) >= 2:
            reasons.append("multi_region")
        if self_contact:
            reasons.insert(1 if "boundary" in reasons else 0, "self_contact")
        review = 1 if (contact_by_poly or len(candidate_regions) >= 2) else 0

        if not edge_objs and len(candidate_regions) >= 2:
            # Pure area-overlap conflict: ray-crossing edges are the evidence.
            ray_objs = []
            for pid, is_inside in inside_poly[i].items():
                if not is_inside:
                    continue
                poly = _poly_by_pid(polygons, pid)
                for e in ray_crossing_edges(poly["verts"], p):
                    ray_objs.append({"polygon_id": pid, "edge_index": e,
                                     "edge_no": e + 1, "role": "ray_cross"})
            ray_objs.sort(key=lambda o: (o["polygon_id"], o["edge_index"]))
            edge_objs = ray_objs

        decisions.append({
            "point_id": point_id,
            "region_id": region_id,
            "review": review,
            "reasons": reasons,
            "boundary_edges": edge_objs,
        })
    return decisions


def _region_of(polygons, pid):
    for p in polygons:
        if p["pid"] == pid:
            return p["rid"]
    raise KeyError(pid)


def _poly_by_pid(polygons, pid):
    for p in polygons:
        if p["pid"] == pid:
            return p
    raise KeyError(pid)


def write_jsonl(decisions, out_path: Path):
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8", newline="\n") as f:
        for d in decisions:
            f.write(json.dumps(d, ensure_ascii=False, separators=(",", ":")) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--sample", type=int, default=0)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()
    decisions = decide(Path(args.bundle), args.sample, args.seed)
    write_jsonl(decisions, Path(args.out))
    review_count = sum(d["review"] for d in decisions)
    print(f"[reference] bundle={args.bundle} points={len(decisions)} "
          f"review={review_count} out={args.out}")


if __name__ == "__main__":
    main()
