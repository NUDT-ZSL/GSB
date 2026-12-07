"""Fixed-seed synthetic flow-series generator.

Running the generator twice with the same seed yields byte-identical input
observations, because every random draw goes through one NumPy
``default_rng(seed)`` and every structural choice is deterministic.

Each series embeds a known ground-truth schedule of mean/variance regimes,
gradual drifts, single-month bursts and holiday spikes, which lets the
acceptance tests compare detected segments against embedded truth.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .monthutil import month_range, shift_month

START_MONTH = 201901
END_MONTH = 202412

STATIONS = ("ST01", "ST02", "ST03", "ST04")
DIRECTIONS = ("inflow", "outflow")

# Lunar new year / national holiday months that recur every year.
HOLIDAY_MONTHS = {
    201902, 202001, 202102, 202202, 202301, 202402,  # spring festival travel
    201910, 202010, 202110, 202210, 202310, 202410,  # national day
}

# Caliber version changes. month -> (version, additive inflow shift).
CALIBER_SCHEDULE = {
    "ST01": [(201901, "v1", 0.0), (202106, "v2", 260.0), (202309, "v3", 0.0)],
    "ST02": [(201901, "v1", 0.0), (202106, "v2", 200.0)],
    "ST03": [(201901, "v1", 0.0), (202309, "v2", -220.0)],
    "ST04": [(201901, "v1", 0.0), (202106, "v2", 160.0), (202309, "v3", 0.0)],
}

# Deterministically dropped observations (imputation test).
MISSING_MONTHS = {
    ("ST02", "inflow", 202005),
    ("ST03", "outflow", 202211),
}

# Deterministic duplicated months (deduplication test). The second row carries
# a different value and a later load order.
DUPLICATE_MONTHS = {
    ("ST01", "outflow", 202108): -150.0,
    ("ST04", "inflow", 202303): 180.0,
}


@dataclass
class SeriesSpec:
    station: str
    direction: str
    base_level: float
    base_sigma: float
    season_amp: float
    # (start_month, end_month, slope per month) gradual linear drift.
    drifts: list[tuple[int, int, float]] = field(default_factory=list)
    # (month, delta) deterministic single-month burst on top of the signal.
    bursts: list[tuple[int, float]] = field(default_factory=list)
    # (start_month, sigma multiplier) variance regimes from start_month on.
    variance_regimes: list[tuple[int, float]] = field(default_factory=list)
    # (month, delta) permanent mean-level shifts unrelated to caliber.
    level_shifts: list[tuple[int, float]] = field(default_factory=list)


def _build_specs() -> dict[tuple[str, str], SeriesSpec]:
    specs: dict[tuple[str, str], SeriesSpec] = {}
    # ST01: long drift containing an interior caliber change, plus a level
    # shift sitting right on the second caliber boundary.
    specs[("ST01", "inflow")] = SeriesSpec(
        "ST01", "inflow", 5000, 120, 260,
        drifts=[(202101, 202212, -95.0)],
        variance_regimes=[(201901, 1.0), (202309, 1.8)],
        level_shifts=[(202309, 320.0)],
        bursts=[(202202, 520.0), (202404, 480.0)],
    )
    specs[("ST01", "outflow")] = SeriesSpec(
        "ST01", "outflow", 4700, 110, 230,
        drifts=[(202101, 202212, -80.0)],
        variance_regimes=[(201901, 1.0), (202309, 1.7)],
        level_shifts=[(202309, 280.0)],
    )
    # ST02: clear level shift near a caliber boundary and a later variance
    # regime whose mean barely moves.
    specs[("ST02", "inflow")] = SeriesSpec(
        "ST02", "inflow", 4200, 100, 210,
        variance_regimes=[(201901, 1.0), (202302, 2.1)],
        level_shifts=[(202106, 300.0)],
        bursts=[(202403, -620.0)],
    )
    specs[("ST02", "outflow")] = SeriesSpec(
        "ST02", "outflow", 4000, 95, 190,
        variance_regimes=[(201901, 1.0), (202302, 2.0)],
        level_shifts=[(202106, 250.0)],
    )
    # ST03: pure gradual drift, mean nearly constant but variance changes.
    specs[("ST03", "inflow")] = SeriesSpec(
        "ST03", "inflow", 3800, 90, 180,
        drifts=[(202006, 202206, 70.0)],
        variance_regimes=[(201901, 1.0), (202207, 2.3)],
    )
    specs[("ST03", "outflow")] = SeriesSpec(
        "ST03", "outflow", 3600, 85, 170,
        drifts=[(202006, 202206, 60.0)],
        variance_regimes=[(201901, 1.0), (202207, 2.2)],
    )
    # ST04: stable series with one isolated burst (outlier guard) and an
    # interior caliber change.
    specs[("ST04", "inflow")] = SeriesSpec(
        "ST04", "inflow", 3300, 80, 150,
        variance_regimes=[(201901, 1.0)],
        bursts=[(202008, 470.0)],
        level_shifts=[(202106, 200.0)],
    )
    specs[("ST04", "outflow")] = SeriesSpec(
        "ST04", "outflow", 3100, 75, 140,
        variance_regimes=[(201901, 1.0)],
        bursts=[(202008, 420.0)],
        level_shifts=[(202106, 170.0)],
    )
    return specs


class SampleGenerator:
    """Generate observations, caliber rows and embedded truth for a seed."""

    def __init__(self, seed: int = 20240607,
                 start_month: int = START_MONTH,
                 end_month: int = END_MONTH):
        self.seed = seed
        self.start_month = start_month
        self.end_month = end_month
        self.months = month_range(start_month, end_month)
        self.specs = _build_specs()

    def generate(self) -> dict:
        rng = np.random.default_rng(self.seed)
        observations: list[dict] = []
        caliber_rows: list[dict] = []
        truth_segments: list[dict] = []
        truth_bursts: list[dict] = []

        for station in STATIONS:
            for change_month, version, shift in CALIBER_SCHEDULE[station]:
                caliber_rows.append({
                    "station": station,
                    "effective_month": change_month,
                    "version": version,
                    "inflow_shift": shift,
                })

        for (station, direction), spec in self.specs.items():
            values, segment_index = self._render_series(spec, direction, rng)
            for seg_idx in segment_index:
                truth_segments.append(self._truth_segment(
                    station, direction, spec, seg_idx))
            for month, delta in spec.bursts:
                truth_bursts.append({
                    "station": station,
                    "direction": direction,
                    "month": month,
                    "delta": float(delta),
                    "kind": "burst",
                })
            for idx, month in enumerate(self.months):
                key = (station, direction, month)
                if key in MISSING_MONTHS:
                    continue
                observations.append({
                    "station": station,
                    "direction": direction,
                    "month": month,
                    "value": round(float(values[idx]), 3),
                    "load_order": 1,
                })
                if key in DUPLICATE_MONTHS:
                    observations.append({
                        "station": station,
                        "direction": direction,
                        "month": month,
                        "value": round(float(values[idx])
                                       + DUPLICATE_MONTHS[key], 3),
                        "load_order": 2,
                    })

        return {
            "seed": self.seed,
            "start_month": self.start_month,
            "end_month": self.end_month,
            "months": list(self.months),
            "observations": observations,
            "caliber": caliber_rows,
            "truth_segments": truth_segments,
            "truth_bursts": truth_bursts,
            "holiday_months": sorted(HOLIDAY_MONTHS),
        }

    # ------------------------------------------------------------------
    def _render_series(self, spec: SeriesSpec, direction: str,
                       rng: np.random.Generator):
        n = len(self.months)
        mean = np.full(n, spec.base_level, dtype=float)
        sigma_mult = np.ones(n)

        for start, end, slope in spec.drifts:
            i0 = self.months.index(start)
            i1 = self.months.index(end)
            mean[i0:i1 + 1] += slope * np.arange(i1 - i0 + 1)
        for month, delta in spec.level_shifts:
            i0 = self.months.index(month)
            mean[i0:] += delta
        for start, mult in spec.variance_regimes[1:]:
            i0 = self.months.index(start)
            sigma_mult[i0:] = mult

        # Caliber changes are real measurement offsets, applied to inflow.
        if direction == "inflow":
            for change_month, _version, shift in CALIBER_SCHEDULE[spec.station]:
                if shift:
                    i0 = self.months.index(change_month)
                    mean[i0:] += shift

        noise = rng.normal(0.0, spec.base_sigma, size=n) * sigma_mult
        seasonal = spec.season_amp * np.sin(
            2 * np.pi * np.arange(n) / 12.0)
        values = mean + seasonal + noise

        for month, delta in spec.bursts:
            values[self.months.index(month)] += delta
        for month in HOLIDAY_MONTHS:
            if month in self.months:
                values[self.months.index(month)] += spec.season_amp * 0.9

        segment_index = self._truth_segment_index(spec)
        return values, segment_index

    def _truth_segment_index(self, spec: SeriesSpec) -> list[int]:
        """Collapse drift / shift / variance events into regime segments."""
        events: dict[int, dict] = {}
        for start, _end, slope in spec.drifts:
            events.setdefault(start, {})["drift_on"] = slope
            events.setdefault(shift_month_safe(_end), {})["drift_off"] = 1
        for month, delta in spec.level_shifts:
            events.setdefault(month, {})["shift"] = delta
        for start, mult in spec.variance_regimes[1:]:
            events.setdefault(start, {})["variance"] = mult
        if spec.station in CALIBER_SCHEDULE:
            for change_month, _v, shift in CALIBER_SCHEDULE[spec.station]:
                if change_month != self.start_month and shift:
                    events.setdefault(change_month, {})["caliber"] = shift
        boundaries = sorted(m for m in events if m in self.months)
        starts = [self.start_month] + boundaries
        return [self.months.index(m) for m in starts]

    def _truth_segment(self, station, direction, spec, seg_start_idx):
        starts = self._truth_segment_index(spec)
        order = starts.index(seg_start_idx)
        end_idx = (starts[order + 1] - 1
                   if order + 1 < len(starts) else len(self.months) - 1)
        month0 = self.months[seg_start_idx]
        month1 = self.months[end_idx]

        drift_slope = 0.0
        for start, end, slope in spec.drifts:
            if start <= month0 <= end:
                drift_slope = slope
        variance_mult = 1.0
        for start, mult in spec.variance_regimes:
            if month0 >= start:
                variance_mult = mult
        if drift_slope:
            mode = "drift"
        elif variance_mult > 1.5:
            mode = "variance"
        else:
            mode = "level"
        return {
            "station": station,
            "direction": direction,
            "start_month": month0,
            "end_month": month1,
            "mode": mode,
            "drift_slope": float(drift_slope),
            "variance_mult": float(variance_mult),
        }


def shift_month_safe(month: int) -> int:
    return shift_month(month, 1)
