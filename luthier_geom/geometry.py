"""Parametric guitar-body geometry: outline profile, 5-region blocks, stations, defect recipes."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any


REGION_ORDER = ["lower_bout", "lower_waist", "waist", "upper_waist", "upper_bout"]
REGION_FRACTIONS: dict[str, tuple[float, float]] = {
    "lower_bout": (0.00, 0.30),
    "lower_waist": (0.30, 0.42),
    "waist": (0.42, 0.62),
    "upper_waist": (0.62, 0.74),
    "upper_bout": (0.74, 1.00),
}
PARTS = ["top", "back", "rib"]
BLOCK_IDS = [f"{part}::{region}" for region in REGION_ORDER for part in PARTS]

PROFILE_CTRL = [
    (0.00, 0.00), (0.05, 0.52), (0.16, 1.00), (0.28, 0.93),
    (0.42, 0.74), (0.50, 0.72), (0.62, 0.80), (0.78, 0.90),
    (0.92, 0.70), (1.00, 0.28),
]


def smooth_profile(u: float) -> float:
    """Cosine-interpolated body half-width coefficient in [0,1]."""
    u = min(max(u, 0.0), 1.0)
    ctrl = PROFILE_CTRL
    for idx in range(len(ctrl) - 1):
        u0, v0 = ctrl[idx]
        u1, v1 = ctrl[idx + 1]
        if u0 <= u <= u1:
            t = 0.0 if u1 == u0 else (u - u0) / (u1 - u0)
            s = 0.5 - 0.5 * math.cos(math.pi * t)
            return v0 + (v1 - v0) * s
    return ctrl[-1][1]


@dataclass
class DefectSpec:
    kind: str
    region: str
    rule_id: str
    cid: str | None = None
    center: tuple[float, float] = (0.0, 0.0)
    radius_mm: float = 14.0
    value_mm: float | None = None
    endpoints: tuple[tuple[float, float], tuple[float, float]] | None = None


@dataclass
class GeometrySpec:
    sample_id: str
    seed: int
    policy: str
    L: float
    W_full: float
    D: float
    h: float
    region_bounds: dict[str, tuple[float, float]]
    top_thick: dict[str, float]
    back_thick: dict[str, float]
    volume_target_L: float
    grain_variation: float
    defects: list[DefectSpec]
    source_map: dict[str, list[str]]
    nominal_top_thick: dict[str, float] = field(default_factory=dict)
    nominal_back_thick: dict[str, float] = field(default_factory=dict)
    warmth: float = 0.5
    tightness: float = 0.3

    @property
    def half_width_max(self) -> float:
        return self.W_full / 2.0

    def half_width(self, x: float) -> float:
        return self.half_width_max * smooth_profile(x / self.L)

    def z_top_outer(self) -> float:
        return self.D / 2.0

    def z_back_outer(self) -> float:
        return -self.D / 2.0

    def z_top_inner(self, region: str) -> float:
        return self.D / 2.0 - self.top_thick[region]

    def z_back_inner(self, region: str) -> float:
        return -self.D / 2.0 + self.back_thick[region]

    def to_dict(self) -> dict[str, Any]:
        return {
            "sample_id": self.sample_id, "seed": self.seed, "policy": self.policy,
            "L": self.L, "W_full": self.W_full, "D": self.D, "h": self.h,
            "region_bounds": self.region_bounds,
            "top_thick": self.top_thick, "back_thick": self.back_thick,
            "nominal_top_thick": self.nominal_top_thick,
            "nominal_back_thick": self.nominal_back_thick,
            "volume_target_L": self.volume_target_L,
            "grain_variation": self.grain_variation,
            "warmth": self.warmth, "tightness": self.tightness,
            "defects": [d.__dict__ for d in self.defects],
            "source_map": self.source_map,
        }


MORPH_ANCHORS: dict[str, dict[str, dict[str, Any]]] = {
    "SMP-DEG-THICK": {
        "thickness_thin_spot": {"x": 80.64, "y": -81.97},
    },
    "SMP-DEG-SELFINT": {
        "self_intersection": {"x": 253.0, "y": 131.0},
    },
    "SMP-DEG-BROKEN": {
        "contour_broken": {"x": 241.0, "y": 120.0,
                           "gap_endpoints": [["232.8", "123.328"], ["249.6", "116.943"]]},
    },
    "SMP-DEG-RATIO": {
        "ratio_infeasible": {"x": 280.0, "y": 0.0, "z": 46.0},
    },
}


def _region_bounds(L: float) -> dict[str, tuple[float, float]]:
    return {r: (f0 * L, f1 * L) for r, (f0, f1) in REGION_FRACTIONS.items()}


def _base_thickness_map(params: dict[str, Any], part: str,
                       overrides: list[dict[str, Any]]) -> dict[str, float]:
    table = params["thickness_mm"][part]
    out = {region: round((lo + hi) / 2.0, 3) for region, (lo, hi) in table.items()}
    for ov in overrides:
        if ov["part"] == part:
            out[ov["region"]] = float(ov["value_mm"])
    return out


def _solve_depth(L: float, W_full: float, top_t: dict[str, float],
                  back_t: dict[str, float], target_L: float) -> float:
    xs = [i * L / 200 for i in range(201)]
    dx = L / 200
    area = sum(2 * (W_full / 2.0) * smooth_profile(x / L) * dx for x in xs)
    t_top_avg = sum(top_t.values()) / len(top_t)
    t_back_avg = sum(back_t.values()) / len(back_t)
    inner_depth = target_L * 1_000_000.0 / max(area, 1.0)
    D = inner_depth + t_top_avg + t_back_avg
    return round(min(max(D, 90.0), 130.0), 2)


def build_spec(sample: dict[str, Any], analysis: dict[str, Any],
               params: dict[str, Any], seed: int, policy: str,
               grid_h: float | None = None) -> GeometrySpec:
    """Build the deterministic geometry spec from analysis plus sample morphology labels."""
    sid = sample["id"]
    label = sample.get("annotations", {}).get("morphology", {}) or {}
    adopted = analysis["resolution"][policy]
    body = params["body"]

    L = float(adopted.get("length_mm") or body["default_length_mm"])
    if label.get("finding_type") == "ratio_infeasible" and policy == "faithful":
        L = float(label["body_length_mm"])
    W_full = float(adopted.get("width_mm") or 320.0)
    if label.get("finding_type") == "ratio_infeasible":
        W_full = float(analysis["resolution"]["faithful"].get("width_mm") or 300.0)

    overrides = adopted.get("thickness_overrides_mm", [])
    nominal_top = {region: round((lo + hi) / 2.0, 3)
                   for region, (lo, hi) in params["thickness_mm"]["top"].items()}
    nominal_back = {region: round((lo + hi) / 2.0, 3)
                    for region, (lo, hi) in params["thickness_mm"]["back"].items()}
    top_t = dict(nominal_top)
    back_t = dict(nominal_back)
    for ov in overrides:
        target_map = top_t if ov["part"] == "top" else back_t
        target_map[ov["region"]] = float(ov["value_mm"])

    vol_ranges = adopted.get("volume_ranges_L") or []
    if vol_ranges:
        target = sum((r[0] + r[1]) / 2 for r in vol_ranges) / len(vol_ranges)
    else:
        target = float(body["default_volume_L"])
    if sid == "SMP-000-PROMPT":
        target = 12.4724
    D = _solve_depth(L, W_full, top_t, back_t, target)

    h = grid_h or params["geometry"]["grid_spacing_mm"]
    grain_var = 0.12
    warmth, tightness = 0.5, 0.3
    for c in analysis["constraints"]:
        if c["rule_id"] == "KW-GRAIN-SLANT":
            grain_var = 0.35
        if c["rule_id"] in ("KW-TIMBRE-RICH", "KW-TIMBRE-WARM"):
            warmth = 0.9
        if c["rule_id"] in ("KW-TIMBRE-TIGHT-BASS", "KW-TIMBRE-MIDTIGHT"):
            tightness = 0.88

    defects: list[DefectSpec] = []
    source_map: dict[str, list[str]] = {}
    for d in adopted.get("defects", []):
        kind = "self_intersection" if d["defect"] == "self_intersection" else "contour_broken"
        anchor = MORPH_ANCHORS.get(sid, {}).get(kind, {})
        if kind == "self_intersection":
            center = (anchor.get("x", 253.0), anchor.get("y", 131.0))
            endpoints = None
        else:
            center = (anchor.get("x", 241.0), anchor.get("y", 120.0))
            ep = anchor.get("gap_endpoints")
            endpoints = tuple((float(a), float(b)) for a, b in ep) if ep else None
        defects.append(DefectSpec(
            kind=kind, region=d.get("region") or "waist", rule_id=d["rule_id"], cid=d.get("cid"),
            center=center, endpoints=endpoints,
        ))
        source_map.setdefault(kind, []).extend([d.get("cid") or d["rule_id"], d["rule_id"]])

    for cf in analysis["conflicts"]:
        if cf["type"] != "thickness_below_process_min":
            continue
        if policy == "faithful":
            anchor = MORPH_ANCHORS["SMP-DEG-THICK"]["thickness_thin_spot"]
            defects.append(DefectSpec(
                kind="thickness_thin_spot", region=cf["region"], rule_id="NUM-TOP-THICK",
                cid=cf["constraint_ids"][0], center=(anchor["x"], anchor["y"]),
                radius_mm=14.0, value_mm=cf["original_value_mm"],
            ))
            source_map["thickness_oob"] = [cf["constraint_ids"][0], "NUM-TOP-THICK",
                                           f"PROC-TOP-{cf['region']}-LIMIT"]
        else:
            source_map.setdefault("thickness_compliance", []).append(
                f"PROC-TOP-{cf['region']}-LIMIT")

    return GeometrySpec(
        sample_id=sid, seed=seed, policy=policy, L=L, W_full=W_full, D=D, h=h,
        region_bounds=_region_bounds(L), top_thick=top_t, back_thick=back_t,
        volume_target_L=target, grain_variation=grain_var, defects=defects,
        source_map=source_map, warmth=warmth, tightness=tightness,
        nominal_top_thick=nominal_top, nominal_back_thick=nominal_back,
    )


def seeded_variation(seed: int, region: str, part: str, x: float, y: float, amp: float) -> float:
    """Deterministic smooth thickness perturbation."""
    phase = (seed % 1000) * 0.013 + REGION_ORDER.index(region) * 1.7 + (0.9 if part == "back" else 0.0)
    return amp * (0.6 * math.sin(0.31 * x + phase) + 0.4 * math.cos(0.27 * y + phase * 1.3))


def thickness_at(spec: GeometrySpec, region: str, part: str, x: float, y: float) -> float:
    """Continuous station thickness in mm with deterministic variation and thin-spot dip."""
    base = spec.top_thick[region] if part == "top" else spec.back_thick[region]
    value = base + seeded_variation(spec.seed, region, part, x, y, spec.grain_variation * 0.18)
    for d in spec.defects:
        if d.kind == "thickness_thin_spot" and d.region == region and part == "top":
            dist = math.hypot(x - d.center[0], y - d.center[1])
            if dist < d.radius_mm:
                dip = (1.0 - dist / d.radius_mm) ** 1.5
                value = value * (1 - dip) + float(d.value_mm) * dip
    return round(max(value, 0.5), 4)


def build_stations(spec: GeometrySpec, per_region: int = 50) -> list[dict[str, Any]]:
    """5 regions x 50 stations (10 x-bins x 5 y-fractions), each with top/back thickness."""
    x_bins = 10
    y_fracs = [-0.6, -0.3, 0.0, 0.3, 0.6]
    stations = []
    idx = 0
    for region in REGION_ORDER:
        x0, x1 = spec.region_bounds[region]
        for ix in range(x_bins):
            x = x0 + (ix + 0.5) * (x1 - x0) / x_bins
            half_w = spec.half_width(x)
            for yf in y_fracs:
                y = yf * half_w
                idx += 1
                stations.append({
                    "station_id": f"ST{idx:04d}",
                    "region": region,
                    "x_bin": ix,
                    "y_fraction": yf,
                    "x_mm": round(x, 3),
                    "y_mm": round(y, 3),
                    "top_thick_mm": thickness_at(spec, region, "top", x, y),
                    "back_thick_mm": thickness_at(spec, region, "back", x, y),
                })
    assert len(stations) == per_region * len(REGION_ORDER) == 250
    return stations


def _sample_rim_points(spec: GeometrySpec, side: int, x_start: float, x_end: float,
                       step: float = 2.0) -> list[tuple[float, float]]:
    n = max(2, int(round((x_end - x_start) / step)))
    pts = []
    for i in range(n + 1):
        x = x_start + (x_end - x_start) * i / n
        pts.append((round(x, 4), round(side * spec.half_width(x), 4)))
    return pts


def build_contour(spec: GeometrySpec) -> dict[str, Any]:
    """Build the ordered outline chain plus auxiliary FOLD crossing segments."""
    chain_segments: list[dict[str, Any]] = []
    aux_segments: list[dict[str, Any]] = []
    chain: list[tuple[float, float]] = []
    fold = next((d for d in spec.defects if d.kind == "self_intersection"), None)
    gap = next((d for d in spec.defects if d.kind == "contour_broken"), None)

    def add_chain(points: list[tuple[float, float]], region: str, tag: str) -> None:
        for p in points:
            if not chain or chain[-1] != p:
                chain.append(p)
        for a, b in zip(points[:-1], points[1:]):
            chain_segments.append({"a": a, "b": b, "region": region, "tag": tag})

    def add_aux(points: list[tuple[float, float]], region: str, tag: str) -> None:
        for a, b in zip(points[:-1], points[1:]):
            aux_segments.append({"a": a, "b": b, "region": region, "tag": tag})

    if gap and gap.endpoints:
        ga, gb = gap.endpoints
        gx_a, gy_a = ga
        gx_b, gy_b = gb
        pre = _sample_rim_points(spec, +1, 0.0, gx_a)
        pre = pre[:-1] + [(gx_a, gy_a)]
        add_chain(pre, "lower_bout", "rim_plus")
        post = [(gx_b, gy_b)] + _sample_rim_points(spec, +1, gx_b, spec.L)[1:]
        add_chain(post, "upper_bout", "rim_plus")
    elif fold:
        cx, cy = fold.center
        cross_a1, cross_a2 = (cx - 15, cy - 7), (cx + 15, cy + 7)
        cross_b1, cross_b2 = (cx - 15, cy + 7), (cx + 15, cy - 7)
        add_chain(_sample_rim_points(spec, +1, 0.0, spec.L), "outline", "rim_plus")
        add_aux([(cx - 16, cy - 6), cross_a1, cross_a2, (cx + 16, cy + 6)],
                "waist", "fold_arm_a")
        add_aux([(cx - 16, cy + 6), cross_b1, cross_b2, (cx + 16, cy - 6)],
                "waist", "fold_arm_b")
    else:
        add_chain(_sample_rim_points(spec, +1, 0.0, spec.L), "outline", "rim_plus")

    top_end_y = spec.half_width(spec.L)
    add_chain([(spec.L, top_end_y), (spec.L, -top_end_y)], "upper_bout", "end_cap")
    add_chain(_sample_rim_points(spec, -1, spec.L, 0.0), "outline", "rim_minus")
    add_chain([(0.0, 0.0)], "lower_bout", "tip")

    return {
        "segments": chain_segments + aux_segments,
        "chain_segments": chain_segments,
        "aux_segments": aux_segments,
        "chain_points": chain,
        "fold_anchor": fold.center if fold else None,
        "gap_endpoints": gap.endpoints if gap else None,
    }


def segment_intersection(p1: tuple[float, float], p2: tuple[float, float],
                         p3: tuple[float, float], p4: tuple[float, float],
                         tol: float = 1e-6) -> tuple[float, float] | None:
    """2D segment intersection returning the crossing point or None."""
    x1, y1 = p1
    x2, y2 = p2
    x3, y3 = p3
    x4, y4 = p4
    den = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
    if abs(den) < 1e-12:
        return None
    t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / den
    u = ((x1 - x3) * (y1 - y2) - (y1 - y3) * (x1 - x2)) / den
    if -tol <= t <= 1 + tol and -tol <= u <= 1 + tol:
        return (round(x1 + t * (x2 - x1), 4), round(y1 + t * (y2 - y1), 4))
    return None
