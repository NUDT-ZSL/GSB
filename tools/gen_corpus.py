#!/usr/bin/env python3
"""Deterministic channel-survey corpus generator for gsb-channel.

Produces bundle directories conforming to docs/SPEC.md v1:
  regions.tsv, polygon_region.tsv, polygons.tsv, points.tsv, cuts.json,
  revisions.json and manifest.json.

The generator is independent of the C++ engine and of the NumPy reference;
it only constructs integer-coordinate geometry and point samples.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import shutil
from pathlib import Path

DOMAIN = {"xmin": 100_000, "ymin": 0, "xmax": 1_500_000, "ymax": 600_000}
ZONE_TYPES = ["禁航区", "限速区", "锚地"]


def gcd(a: int, b: int) -> int:
    return math.gcd(abs(a), abs(b))


def sample_edge_point(rng: random.Random, a, b):
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    g = gcd(dx, dy)
    if g == 0:
        return (ax, ay)
    sx, sy = dx // g, dy // g
    k = rng.randrange(0, g + 1)
    return (ax + k * sx, ay + k * sy)


def radial_polygon(rng: random.Random, cx: int, cy: int, radius: int,
                   n: int, concavity: float = 0.35):
    """Simple concave star-shaped integer ring with angular ordering."""
    pts = []
    phase = rng.uniform(0, 2 * math.pi)
    for i in range(n):
        ang = phase + 2 * math.pi * i / n + rng.uniform(-0.18, 0.18) * (2 * math.pi / n)
        r = radius * rng.uniform(1.0 - concavity, 1.0)
        x = int(round(cx + r * math.cos(ang)))
        y = int(round(cy + 0.8 * r * math.sin(ang)))
        pts.append((x, y))
    return pts


def rect_polygon(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def pinch_polygon(rng: random.Random, cx: int, cy: int, size: int):
    """Two lobes sharing exactly the contact vertex (cx, cy).

    The contact coordinate appears twice; the ring is self-touching and the
    pinch carries four incident edges.
    """
    lx = cx - rng.randint(size // 3, size)
    ly0 = cy - rng.randint(size // 4, size // 2)
    ly1 = cy + rng.randint(size // 4, size // 2)
    rx = cx + rng.randint(size // 3, size)
    return [
        (cx, cy),
        (lx, ly1),
        (lx, ly0),
        (cx - rng.randint(0, max(1, size // 8)), ly0),
        (cx, cy),
        (cx + rng.randint(0, max(1, size // 8)), ly0),
        (rx, ly0),
        (rx, ly1),
        (cx + rng.randint(0, max(1, size // 8)), ly1),
    ]


def inject_degenerate(verts, rng: random.Random, count: int):
    """Insert duplicate vertices (zero-length edges) into the ring."""
    out = list(verts)
    for _ in range(count):
        pos = rng.randrange(0, len(out) + 1)
        src = out[min(pos, len(out) - 1)]
        out.insert(pos, src)
    return out


def fit_ring_size(verts, rng: random.Random, target: int):
    """Grow a ring to exactly `target` vertices with duplicate vertices, or
    truncate it; the result always stays within the 3..4000 contract."""
    out = list(verts)
    if len(out) > target:
        return out[:target]
    while len(out) < target:
        pos = rng.randrange(0, len(out) + 1)
        src = out[min(pos, len(out) - 1)]
        out.insert(pos, src)
    return out


def make_cuts(domain: dict) -> list[dict]:
    x0, y0, x1, y1 = domain["xmin"], domain["ymin"], domain["xmax"], domain["ymax"]

    def grid(cid: str, cols: int, rows: int):
        xs = [x0 + (x1 - x0) * i // cols for i in range(cols + 1)]
        ys = [y0 + (y1 - y0) * i // rows for i in range(rows + 1)]
        sheets = []
        for r in range(rows):
            for c in range(cols):
                sheets.append({
                    "sheet_id": f"{cid}-R{r:02d}C{c:02d}",
                    "bounds": [xs[c], ys[r], xs[c + 1], ys[r + 1]],
                })
        return {"cut_id": cid, "sheets": sheets}

    return [grid("cut-grid-coarse", 4, 3), grid("cut-grid-fine", 8, 6),
            grid("cut-strips-5", 5, 1)]


class CorpusWriter:
    def __init__(self, root: Path, name: str, seed: int, domain=DOMAIN):
        self.dir = root / name
        self.dir.mkdir(parents=True, exist_ok=True)
        self.rng = random.Random(seed)
        self.domain = domain
        self.polygons: list[tuple[int, int, list[tuple[int, int]], str]] = []
        self.regions: dict[int, str] = {}
        self.points: list[tuple[int, int, int]] = []
        self._pid = 0
        self._point_id = 0
        self.adverse_edges = 0
        self.total_edges = 0
        self.contact_points: set[tuple[int, int]] = set()

    def add_region(self, rid: int, zone: str | None = None):
        self.regions[rid] = zone or ZONE_TYPES[rid % 3]

    def add_polygon(self, pid: int, rid: int, verts, note: str = "") -> int:
        if rid not in self.regions:
            self.add_region(rid)
        self.polygons.append((pid, rid, list(verts), note))
        self.total_edges += len(verts)
        if note == "degenerate":
            self.adverse_edges += max(0, len(verts) - 3)
        elif note == "self_contact":
            self.adverse_edges += len(verts)
        return pid

    def add_point(self, x: int, y: int) -> int:
        self._point_id += 1
        self.points.append((self._point_id, int(x), int(y)))
        return self._point_id

    def random_domain_point(self):
        d = self.domain
        return (self.rng.randint(d["xmin"], d["xmax"]),
                self.rng.randint(d["ymin"], d["ymax"]))

    def sample_boundary_points(self, per_edge_range=(1, 2)):
        for _pid, _rid, verts, _note in self.polygons:
            n = len(verts)
            for i in range(n):
                a = verts[i]
                b = verts[(i + 1) % n]
                if a == b:
                    self.add_point(*a)
                    self.contact_points.add(a)
                    continue
                for _ in range(self.rng.randint(*per_edge_range)):
                    self.add_point(*sample_edge_point(self.rng, a, b))
                if self.rng.random() < 0.5:
                    self.add_point(*a)

    def sample_polygon_bbox_points(self, count: int):
        if not self.polygons:
            return
        for _ in range(count):
            _pid, _rid, verts, _note = self.rng.choice(self.polygons)
            xs = [v[0] for v in verts]
            ys = [v[1] for v in verts]
            self.add_point(self.rng.randint(min(xs), max(xs)),
                           self.rng.randint(min(ys), max(ys)))

    def sample_uniform_points(self, count: int):
        for _ in range(count):
            self.add_point(*self.random_domain_point())

    def add_contact_targets(self, multiplicity=1):
        for pt in self.contact_points:
            for _ in range(multiplicity):
                self.add_point(*pt)

    def write_points(self, shuffle: bool = True):
        if shuffle and len(self.points) > 1:
            self.rng.shuffle(self.points)
        with (self.dir / "points.tsv").open("w", encoding="utf-8", newline="\n") as f:
            f.write("# point_id\tx\ty\n")
            chunk = []
            for pid, x, y in self.points:
                chunk.append(f"{pid}\t{x}\t{y}\n")
                if len(chunk) >= 20000:
                    f.write("".join(chunk))
                    chunk.clear()
            if chunk:
                f.write("".join(chunk))

    def write(self, dataset_version: str, extra_manifest: dict | None = None):
        self.dir.mkdir(parents=True, exist_ok=True)
        with (self.dir / "regions.tsv").open("w", encoding="utf-8", newline="\n") as f:
            f.write("# region_id\tzone_type\tname\n")
            for rid in sorted(self.regions):
                f.write(f"{rid}\t{self.regions[rid]}\t管制区-{rid}\n")
        with (self.dir / "polygon_region.tsv").open("w", encoding="utf-8", newline="\n") as f:
            f.write("# polygon_id\tregion_id\n")
            for pid, rid, _verts, _note in self.polygons:
                f.write(f"{pid}\t{rid}\n")
        with (self.dir / "polygons.tsv").open("w", encoding="utf-8", newline="\n") as f:
            f.write("# polygon_id\tvertex_count\tvertices\n")
            for pid, _rid, verts, _note in self.polygons:
                enc = ";".join(f"{x},{y}" for x, y in verts)
                f.write(f"{pid}\t{len(verts)}\t{enc}\n")
        self.write_points(shuffle=True)
        cuts = make_cuts(self.domain)
        (self.dir / "cuts.json").write_text(
            json.dumps({"cuts": cuts}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        files = ["regions.tsv", "polygon_region.tsv", "polygons.tsv", "points.tsv", "cuts.json"]
        hashes = {name: hashlib.sha256((self.dir / name).read_bytes()).hexdigest()
                  for name in files}
        manifest = {
            "dataset_version_id": dataset_version,
            "format": "gsb-channel-bundle/v1",
            "coordinate_unit": "1e-4 degree integer",
            "domain": self.domain,
            "counts": {
                "regions": len(self.regions),
                "polygons": len(self.polygons),
                "points": len(self.points),
                "edges": self.total_edges,
                "adverse_edges": self.adverse_edges,
                "adverse_edge_ratio": round(self.adverse_edges / max(1, self.total_edges), 4),
            },
            "files_sha256": hashes,
        }
        if extra_manifest:
            manifest.update(extra_manifest)
        (self.dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return manifest


def build_standard(root: Path, seed: int):
    w = CorpusWriter(root, "corpus_std", seed)
    for rid in range(1001, 1009):
        w.add_region(rid, ZONE_TYPES[(rid - 1001) % 3])
    rng = w.rng
    clusters = [(350_000, 250_000), (800_000, 300_000), (1_200_000, 420_000),
                (500_000, 480_000), (1_100_000, 150_000)]
    for i in range(18):
        cx, cy = clusters[i % len(clusters)]
        cx += rng.randint(-60_000, 60_000)
        cy += rng.randint(-40_000, 40_000)
        radius = rng.randint(12_000, 45_000)
        n = rng.randint(5, 26)
        verts = radial_polygon(rng, cx, cy, radius, n)
        if i % 7 == 0:
            verts = inject_degenerate(verts, rng, rng.randint(2, 6))
            w.add_polygon(1 + i, 1001 + (i % 8), verts, "degenerate")
        else:
            w.add_polygon(1 + i, 1001 + (i % 8), verts)
    w.add_polygon(19, 1002, pinch_polygon(rng, 300_000, 120_000, 40_000), "self_contact")
    w.add_polygon(20, 1005, pinch_polygon(rng, 1_350_000, 250_000, 55_000), "self_contact")
    shared = [(700_000, 120_000), (760_000, 120_000),
              (760_000, 200_000), (700_000, 200_000)]
    w.add_polygon(21, 1003, shared)
    neighbor = [(760_000, 120_000), (830_000, 120_000),
                (830_000, 200_000), (760_000, 200_000)]
    w.add_polygon(22, 1004, neighbor)
    w.add_polygon(23, 1006, rect_polygon(900_000, 380_000, 980_000, 460_000))
    w.add_polygon(24, 1007, rect_polygon(940_000, 420_000, 1_040_000, 500_000))
    w.sample_boundary_points(per_edge_range=(1, 2))
    w.add_contact_targets(multiplicity=3)
    w.sample_polygon_bbox_points(4000)
    w.sample_uniform_points(3000)
    for k in range(21):
        w.add_point(760_000, int(120_000 + k * 4_000))
    for k in range(11):
        w.add_point(940_000 + k * 4_000, 420_000 + k * 4_000)
    version = f"ds-std-seed{seed}-{hashlib.sha1(str(seed).encode()).hexdigest()[:8]}"
    return w.write(version, {"tier": "standard-correctness"})


def build_adverse(root: Path, seed: int):
    w = CorpusWriter(root, "corpus_adverse", seed)
    for rid in range(2001, 2041):
        w.add_region(rid, ZONE_TYPES[rid % 3])
    rng = w.rng
    big_specs = [(250_000, 180_000, 90_000), (650_000, 250_000, 110_000),
                 (1_150_000, 300_000, 120_000), (450_000, 500_000, 80_000),
                 (1_300_000, 520_000, 70_000), (850_000, 120_000, 95_000)]
    for idx, (cx, cy, radius) in enumerate(big_specs):
        base_n = rng.randint(2200, 3000)
        verts = radial_polygon(rng, cx, cy, radius, base_n, concavity=0.5)
        pinch = pinch_polygon(rng, cx + rng.randint(-20_000, 20_000),
                             cy + rng.randint(-20_000, 20_000), radius // 2)
        verts = inject_degenerate(verts, rng, rng.randint(400, 900))
        verts = verts + pinch[1:]
        verts = fit_ring_size(verts, rng, 4000)
        w.add_polygon(1001 + idx, 2001 + (idx % 40), verts, "self_contact")
        w.contact_points.add(pinch[0])
    for i in range(84):
        cx = rng.randint(150_000, 1_450_000)
        cy = rng.randint(40_000, 560_000)
        radius = rng.randint(8_000, 50_000)
        n = rng.randint(4, 220)
        verts = radial_polygon(rng, cx, cy, radius, n, concavity=0.45)
        roll = rng.random()
        if roll < 0.55:
            dup = rng.randint(2, max(2, len(verts) // 3))
            verts = inject_degenerate(verts, rng, min(dup, 4000 - len(verts)))
            w.add_polygon(200 + i, 2001 + (i % 40), verts, "degenerate")
        elif roll < 0.8:
            verts = pinch_polygon(rng, cx, cy, radius)
            w.add_polygon(200 + i, 2001 + (i % 40), verts, "self_contact")
        else:
            w.add_polygon(200 + i, 2001 + (i % 40), verts)
    w.sample_boundary_points(per_edge_range=(1, 2))
    w.add_contact_targets(multiplicity=4)
    w.sample_polygon_bbox_points(12000)
    w.sample_uniform_points(20000)
    return w.write(f"ds-adverse-seed{seed}", {"tier": "adverse-correctness"})


def build_perf(root: Path, seed: int, points_count: int, name: str, adverse: bool):
    w = CorpusWriter(root, name, seed)
    n_regions = 90 if adverse else 96
    for rid in range(3001, 3001 + n_regions):
        w.add_region(rid, ZONE_TYPES[rid % 3])
    rng = w.rng
    n_polys = 300 if adverse else 320
    centers = [(rng.randint(200_000, 1_400_000), rng.randint(80_000, 540_000))
               for _ in range(14)]
    for i in range(n_polys):
        cx, cy = rng.choice(centers)
        cx += rng.randint(-45_000, 45_000)
        cy += rng.randint(-30_000, 30_000)
        if adverse and i < 24:
            n = rng.randint(1600, 3600)
            radius = rng.randint(25_000, 90_000)
            verts = radial_polygon(rng, cx, cy, radius, n, concavity=0.5)
            dup = min(4000 - len(verts), rng.randint(500, 1300))
            verts = inject_degenerate(verts, rng, dup)
            if rng.random() < 0.7:
                pinch = pinch_polygon(rng, cx, cy, radius // 2)
                verts = (verts + pinch[1:])[:4000]
                w.contact_points.add(pinch[0])
            w.add_polygon(i + 1, 3001 + (i % n_regions), verts, "self_contact")
            continue
        roll = rng.random()
        if roll < 0.6:
            n = rng.randint(3, 40)
            radius = rng.randint(4_000, 22_000)
        elif roll < 0.9:
            n = rng.randint(40, 220)
            radius = rng.randint(15_000, 55_000)
        else:
            n = rng.randint(220, 900 if not adverse else 1400)
            radius = rng.randint(30_000, 90_000)
        verts = radial_polygon(rng, cx, cy, radius, n, concavity=0.4)
        if adverse and rng.random() < 0.6:
            verts = inject_degenerate(verts, rng, rng.randint(2, max(2, len(verts) // 2)))
            w.add_polygon(i + 1, 3001 + (i % n_regions), verts, "degenerate")
        elif (not adverse) and rng.random() < 0.05:
            verts = inject_degenerate(verts, rng, rng.randint(2, 8))
            w.add_polygon(i + 1, 3001 + (i % n_regions), verts, "degenerate")
        elif adverse and rng.random() < 0.2:
            verts = pinch_polygon(rng, cx, cy, radius)
            w.add_polygon(i + 1, 3001 + (i % n_regions), verts, "self_contact")
        else:
            w.add_polygon(i + 1, 3001 + (i % n_regions), verts)
    boundary_ratio = 0.15 if adverse else 0.10
    bbox_ratio = 0.20
    n_boundary = int(points_count * boundary_ratio)
    n_bbox = int(points_count * bbox_ratio)
    n_uniform = points_count - n_boundary - n_bbox
    all_edges = []
    for _pid, _rid, verts, _note in w.polygons:
        for i in range(len(verts)):
            all_edges.append((verts[i], verts[(i + 1) % len(verts)]))
    for _ in range(n_boundary):
        a, b = rng.choice(all_edges)
        w.add_point(*sample_edge_point(rng, a, b))
    w.sample_polygon_bbox_points(n_bbox)
    w.sample_uniform_points(n_uniform)
    return w.write(f"ds-{name}-seed{seed}",
                   {"tier": "perf-adverse" if adverse else "perf-baseline",
                    "point_target": points_count})


def build_revision(root: Path, seed: int):
    rev_root = root / "corpus_rev"
    base = rev_root / "base"
    w = CorpusWriter(rev_root, "base", seed)
    w.dir = base
    regions = {501: "禁航区", 502: "限速区", 503: "锚地", 504: "禁航区",
               505: "限速区", 506: "锚地", 507: "禁航区", 508: "锚地"}
    for rid, z in regions.items():
        w.add_region(rid, z)
    rng = w.rng
    w.add_polygon(101, 501, rect_polygon(200_000, 150_000, 320_000, 270_000))
    w.add_polygon(102, 501, radial_polygon(rng, 450_000, 200_000, 40_000, 12))
    w.add_polygon(201, 502, rect_polygon(700_000, 150_000, 820_000, 270_000))
    w.add_polygon(202, 502, radial_polygon(rng, 900_000, 220_000, 35_000, 10))
    w.add_polygon(301, 503, rect_polygon(300_000, 420_000, 420_000, 520_000))
    w.add_polygon(302, 503, pinch_polygon(rng, 600_000, 470_000, 30_000), "self_contact")
    w.add_polygon(401, 504, rect_polygon(1_150_000, 400_000, 1_270_000, 500_000))
    w.add_polygon(402, 504, radial_polygon(rng, 1_350_000, 200_000, 40_000, 14))
    w.add_polygon(501, 505, rect_polygon(150_000, 480_000, 230_000, 560_000))
    w.add_polygon(601, 506, rect_polygon(1_000_000, 100_000, 1_080_000, 180_000))
    w.add_polygon(701, 507, radial_polygon(rng, 780_000, 480_000, 30_000, 9))
    w.add_polygon(801, 508, rect_polygon(1_300_000, 480_000, 1_400_000, 560_000))
    w.sample_boundary_points(per_edge_range=(1, 2))
    w.add_contact_targets(multiplicity=2)
    w.sample_polygon_bbox_points(2500)
    w.sample_uniform_points(3500)
    for x in range(210_000, 320_001, 10_000):
        for y in (200_000, 260_000):
            w.add_point(x, y)
    base_manifest = w.write(f"ds-rev-base-seed{seed}", {"tier": "revision-base"})

    p101_new = rect_polygon(200_000, 150_000, 360_000, 300_000)
    p301_new = rect_polygon(300_000, 420_000, 460_000, 560_000)
    p901_new = rect_polygon(500_000, 300_000, 600_000, 380_000)
    p902_new = rect_polygon(1_200_000, 80_000, 1_300_000, 160_000)
    revisions = {"batches": [
        {"batch_id": "RB-001", "cut_config_id": "cut-grid-coarse", "ops": [
            {"op": "add_polygon", "polygon_id": 901, "region_id": 507,
             "zone_type": "禁航区", "vertices": [list(p) for p in p901_new]},
            {"op": "modify_vertices", "polygon_id": 101, "region_id": 501,
             "vertices": [list(p) for p in p101_new]},
        ]},
        {"batch_id": "RB-002", "cut_config_id": "cut-grid-coarse", "ops": [
            {"op": "delete_polygon", "polygon_id": 201, "region_id": 502},
            {"op": "modify_vertices", "polygon_id": 301, "region_id": 503,
             "vertices": [list(p) for p in p301_new]},
        ]},
        {"batch_id": "RB-003", "cut_config_id": "cut-grid-coarse", "ops": [
            {"op": "add_polygon", "polygon_id": 902, "region_id": 508,
             "zone_type": "锚地", "vertices": [list(p) for p in p902_new]},
            {"op": "delete_polygon", "polygon_id": 401, "region_id": 504},
        ]},
    ]}
    (rev_root / "revisions.json").write_text(
        json.dumps(revisions, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    current_polys = {pid: (rid, list(verts)) for pid, rid, verts, _note in w.polygons}
    current_map = {pid: rid for pid, rid, _v, _n in w.polygons}
    for bi, batch in enumerate(revisions["batches"], start=1):
        for op in batch["ops"]:
            pid = op["polygon_id"]
            if op["op"] == "add_polygon":
                current_polys[pid] = (op["region_id"], [tuple(v) for v in op["vertices"]])
                current_map[pid] = op["region_id"]
            elif op["op"] == "delete_polygon":
                current_polys.pop(pid, None)
                current_map.pop(pid, None)
            elif op["op"] == "modify_vertices":
                rid = current_map.get(pid, op.get("region_id"))
                current_polys[pid] = (rid, [tuple(v) for v in op["vertices"]])
                current_map[pid] = rid
        rd = rev_root / f"r{bi}"
        if rd.exists():
            shutil.rmtree(rd)
        shutil.copytree(base, rd)
        with (rd / "polygon_region.tsv").open("w", encoding="utf-8", newline="\n") as f:
            f.write("# polygon_id\tregion_id\n")
            for pid in sorted(current_map):
                f.write(f"{pid}\t{current_map[pid]}\n")
        with (rd / "polygons.tsv").open("w", encoding="utf-8", newline="\n") as f:
            f.write("# polygon_id\tvertex_count\tvertices\n")
            for pid in sorted(current_polys):
                _rid, verts = current_polys[pid]
                enc = ";".join(f"{x},{y}" for x, y in verts)
                f.write(f"{pid}\t{len(verts)}\t{enc}\n")
        mp = rd / "manifest.json"
        m = json.loads(mp.read_text(encoding="utf-8"))
        m["dataset_version_id"] = f"ds-rev-r{bi}-seed{seed}"
        m["revision_batch"] = batch["batch_id"]
        mp.write_text(json.dumps(m, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return base_manifest


def _emit_mix_points(w: CorpusWriter, rng: random.Random, all_edges,
                     total: int, boundary_frac: float, bbox_frac: float,
                     conflict_probes: list[tuple[int, int]]):
    n_conflict = len(conflict_probes)
    for pt in conflict_probes:
        for _ in range(3):
            w.add_point(*pt)
    n_boundary = int(total * boundary_frac)
    n_bbox = int(total * bbox_frac)
    n_uniform = total - n_boundary - n_bbox - n_conflict * 3
    for _ in range(n_boundary):
        a, b = rng.choice(all_edges)
        w.add_point(*sample_edge_point(rng, a, b))
    w.sample_polygon_bbox_points(max(0, n_bbox))
    w.sample_uniform_points(max(0, n_uniform))


def _edge_list_from_writer(w: CorpusWriter):
    edges = []
    for _pid, _rid, verts, _note in w.polygons:
        for i in range(len(verts)):
            edges.append((verts[i], verts[(i + 1) % len(verts)]))
    return edges


def _add_conflict_structures(w: CorpusWriter, rng: random.Random, positions,
                             start_pid: int, rid_a: int, rid_b: int, adverse: bool):
    """Add designed shared-edge pairs, area overlaps and pinch contacts."""
    probes = []
    pid = start_pid
    for idx, (cx, cy) in enumerate(positions):
        kind = idx % 4
        size = rng.randint(12_000, 20_000)
        if kind == 0:  # shared exact edge between two regions
            x0, y0 = cx - size, cy - size // 2
            x1, y1 = cx, cy + size // 2
            w.add_polygon(pid, rid_a, rect_polygon(x0, y0, x1, y1)); pid += 1
            w.add_polygon(pid, rid_b, rect_polygon(x1, y0, x1 + size, y1)); pid += 1
            for k in range(21):
                probes.append((x1, y0 + k * (y1 - y0) // 20))
        elif kind == 1:  # proper area overlap of two regions
            w.add_polygon(pid, rid_a, rect_polygon(cx - size, cy - size // 2,
                                                   cx + size // 2, cy + size // 2)); pid += 1
            w.add_polygon(pid, rid_b, rect_polygon(cx - size // 2, cy - size // 2,
                                                   cx + size, cy + size // 2)); pid += 1
            for k in range(40):
                probes.append((cx - size // 4 + rng.randint(0, size),
                               cy - size // 4 + rng.randint(0, size // 2)))
        elif kind == 2:  # self-touching pinch
            verts = pinch_polygon(rng, cx, cy, size)
            w.add_polygon(pid, rid_a, verts, "self_contact"); pid += 1
            probes.append(verts[0])
            w.contact_points.add(verts[0])
        else:  # duplicate-vertex heavy degenerate ring
            base = radial_polygon(rng, cx, cy, size, rng.randint(30, 80))
            verts = inject_degenerate(base, rng, rng.randint(20, 60))
            w.add_polygon(pid, rid_a, verts, "degenerate"); pid += 1
            for _ in range(20):
                probes.append(sample_edge_point(rng, verts[rng.randrange(len(verts)) - 1],
                                                verts[rng.randrange(len(verts))]))
    return pid, probes


def build_perf_v2(root: Path, seed: int, points_count: int, name: str, adverse: bool):
    w = CorpusWriter(root, name, seed)
    rng = w.rng
    n_regions = 90 if adverse else 96
    for rid in range(3001, 3001 + n_regions):
        w.add_region(rid, ZONE_TYPES[rid % 3])
    d = w.domain
    W = d["xmax"] - d["xmin"]
    H = d["ymax"] - d["ymin"]
    cols = 15 if adverse else 20
    rows = 20 if adverse else 16
    slots = cols * rows
    sx, sy = W / cols, H / rows
    giant_slots = set(rng.sample(range(slots), 6)) if adverse else set()
    for i in range(slots):
        c = i % cols
        r = i // cols
        cx = int(d["xmin"] + (c + 0.5) * sx + rng.randint(-6000, 6000))
        cy = int(d["ymin"] + (r + 0.5) * sy + rng.randint(-4000, 4000))
        rid = 3001 + (i % n_regions)
        pid = i + 1
        if i in giant_slots:
            n = rng.randint(2800, 3200)
            radius = rng.randint(12_000, 18_000)
            verts = radial_polygon(rng, cx, cy, radius, n, concavity=0.45)
            # Exactly 4000 vertices: dense concave ring plus controlled
            # duplicate/degenerate vertices (the 30% pathology knob).
            need = 4000 - len(verts)
            verts = inject_degenerate(verts, rng, need)
            w.add_polygon(pid, rid, verts, "self_contact")
            continue
        roll = rng.random()
        if roll < 0.62:
            n = rng.randint(3, 55)
            radius = rng.randint(3_500, 12_000)
        elif roll < 0.9:
            n = rng.randint(55, 220)
            radius = rng.randint(11_000, 20_000)
        else:
            n = rng.randint(220, 700)
            radius = rng.randint(20_000, min(28_000, int(sy * 0.7)))
        verts = radial_polygon(rng, cx, cy, radius, n, concavity=0.4)
        if adverse and rng.random() < 0.6:
            verts = inject_degenerate(verts, rng, rng.randint(5, 60))
            w.add_polygon(pid, rid, verts, "degenerate")
        elif adverse and rng.random() < 0.15:
            verts = pinch_polygon(rng, cx, cy, radius)
            w.add_polygon(pid, rid, verts, "self_contact")
        elif (not adverse) and rng.random() < 0.05:
            verts = inject_degenerate(verts, rng, rng.randint(2, 8))
            w.add_polygon(pid, rid, verts, "degenerate")
        else:
            w.add_polygon(pid, rid, verts)
    # Designed conflict clusters in open gaps (kept few: the prompt's
    # "个别点被判入两个相邻管制区" class).
    conflict_positions = [(130_000, 60_000), (1_420_000, 70_000), (130_000, 540_000),
                          (1_420_000, 540_000), (760_000, 300_000), (1_050_000, 300_000),
                          (400_000, 300_000), (1_250_000, 200_000), (250_000, 300_000),
                          (900_000, 520_000), (600_000, 80_000), (1_100_000, 90_000)]
    next_pid = slots + 1
    next_pid, probes = _add_conflict_structures(
        w, rng, conflict_positions, next_pid, 3001, 3002, adverse)
    all_edges = _edge_list_from_writer(w)
    _emit_mix_points(w, rng, all_edges, points_count,
                      boundary_frac=0.08,
                      bbox_frac=0.15, conflict_probes=probes)
    version = f"ds-{name}-seed{seed}-v3"
    return w.write(version, {"tier": "perf-adverse" if adverse else "perf-baseline",
                              "point_target": points_count, "layout": "sparse-slots"})


def build_scaled_perf(root: Path, seed: int, count: int = 4_000_000):
    """4x point tier reusing the exact baseline polygon set for clean memory
    scaling measurements."""
    import shutil as _sh
    src = root / "corpus_perf"
    dst = root / "corpus_perf4x"
    dst.mkdir(parents=True, exist_ok=True)
    for name in ("regions.tsv", "polygon_region.tsv", "polygons.tsv", "cuts.json"):
        _sh.copyfile(src / name, dst / name)
    w = CorpusWriter(root, "corpus_perf4x", seed)
    rng = w.rng
    # Re-register regions/polygons bookkeeping from copied geometry.
    for row in read_tsv_rows_simple(dst / "regions.tsv"):
        w.regions[int(row[0])] = row[1]
    rid_of = {int(r[0]): int(r[1]) for r in read_tsv_rows_simple(dst / "polygon_region.tsv")}
    edge_list = []
    for row in read_tsv_rows_simple(dst / "polygons.tsv"):
        pid = int(row[0]); verts = parse_vertices_simple(row[2])
        w.polygons.append((pid, rid_of[pid], verts, ""))
        for i in range(len(verts)):
            edge_list.append((verts[i], verts[(i + 1) % len(verts)]))
    _emit_mix_points(w, rng, edge_list, count, boundary_frac=0.08,
                     bbox_frac=0.15, conflict_probes=[])
    w.write_points(shuffle=True)
    manifest = {
        "dataset_version_id": f"ds-corpus_perf4x-seed{seed}",
        "format": "gsb-channel-bundle/v1",
        "coordinate_unit": "1e-4 degree integer",
        "domain": DOMAIN,
        "counts": {"points": len(w.points), "polygons": len(w.polygons),
                   "edges": len(edge_list), "regions": len(w.regions)},
        "derived_from": "corpus_perf",
    }
    (dst / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                                        encoding="utf-8")
    return manifest


def read_tsv_rows_simple(path: Path):
    rows = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n").rstrip("\r")
            if not line or line.startswith("#"):
                continue
            rows.append(line.split("\t"))
    return rows


def parse_vertices_simple(field: str):
    verts = []
    for token in field.split(";"):
        if token:
            x, y = token.split(",")
            verts.append((int(x), int(y)))
    return verts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent.parent / "data" / "corpora"))
    ap.add_argument("--seed", type=int, default=20261210)
    ap.add_argument("--only", default="all")
    ap.add_argument("--regen", action="store_true")
    args = ap.parse_args()
    root = Path(args.root)
    root.mkdir(parents=True, exist_ok=True)
    names = {"std": "corpus_std", "adverse": "corpus_adverse", "perf": "corpus_perf",
             "perf4x": "corpus_perf4x", "adverseperf": "corpus_adverse_perf", "rev": "corpus_rev"}
    selected = list(names) if args.only == "all" else args.only.split(",")
    builders = {
        "std": lambda: build_standard(root, args.seed),
        "adverse": lambda: build_adverse(root, args.seed + 1),
        "perf": lambda: build_perf_v2(root, args.seed + 2, 1_000_000, "corpus_perf", False),
        "perf4x": lambda: build_scaled_perf(root, args.seed + 3, 4_000_000),
        "adverseperf": lambda: build_perf_v2(root, args.seed + 4, 1_000_000,
                                             "corpus_adverse_perf", True),
        "rev": lambda: build_revision(root, args.seed + 5),
    }
    for key in selected:
        target = root / names[key]
        if target.exists() and args.regen:
            shutil.rmtree(target)
        print(f"[gen] building {key} ...", flush=True)
        m = builders[key]()
        print(f"[gen] {key}: {m['counts']}", flush=True)
    print("[gen] done ->", root)


if __name__ == "__main__":
    main()
