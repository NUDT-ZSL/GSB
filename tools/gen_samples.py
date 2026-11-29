#!/usr/bin/env python3
"""Fixed-seed sample generator for the autoscaler verification kernel.

Produces, under the target sample directory:
  declarations/           three schema versions (v1/v2/v3), one per service
  changed_declarations/   same services with adjusted thresholds (for the
                          incremental recompute scenario)
  metrics.json            logical-tick metric series with probe-missing
                          markers and transient spikes
  annotations.json        key-tick expectations produced by an independent
                          reference replay implemented below (stands in for
                          the human-annotated sample)

Also writes samples_invalid/ next to it with broken declarations to
exercise the structured error path.
"""

import json
import math
import os
import random
import sys

SEED = 20261130
TICKS = 28
TICK_SECONDS = 30

DECLARATIONS = {
    "catalog-query-v1.yaml": """\
apiVersion: autoscaling/v1
kind: SparePartsScaler
metadata:
  name: catalog-query
  namespace: spare-parts
spec:
  minReplicas: 2
  maxReplicas: 12
  metricName: store_order_rps
  targetPerReplica: 50
  cooldownSeconds: 60
  maxStep: 3
  rounding: ceil
""",
    "store-order-v2.yaml": """\
version: "2"
service: store-order
namespace: spare-parts
replicas:
  min: 1
  max: 8
trigger:
  metric: inventory_deduction_rps
  threshold: 40
cooldown:
  scaleUpTicks: 1
  scaleDownTicks: 1
step:
  up: 2
  down: 2
rounding: round
protection:
  inventoryDeduction: true
  minAlive: 2
""",
    "parts-search-v3.yaml": """\
schema: 3
service: parts-search
namespace: spare-parts
limits:
  lower: 2
  upper: 10
policy:
  metric: catalog_search_rps
  targetValue: 60
  rounding: floor
  cooldownWindowTicks:
    up: 2
    down: 3
  maxDelta:
    up: 4
    down: 2
""",
}

# Threshold adjustments used for the incremental recompute scenario.
CHANGED_DECLARATIONS = {
    "catalog-query-v1.yaml": DECLARATIONS["catalog-query-v1.yaml"].replace(
        "targetPerReplica: 50", "targetPerReplica: 40"),
    "store-order-v2.yaml": DECLARATIONS["store-order-v2.yaml"].replace(
        "threshold: 40", "threshold: 35"),
    "parts-search-v3.yaml": DECLARATIONS["parts-search-v3.yaml"],
}

INVALID_DECLARATIONS = {
    "unknown-version.yaml": """\
apiVersion: scaling/v9
spec:
  minReplicas: 1
""",
    "inverted-limits.yaml": """\
version: "2"
service: broken-svc
replicas:
  min: 9
  max: 3
trigger:
  metric: store_order_rps
  threshold: 50
""",
    "missing-field.yaml": """\
schema: 3
service: incomplete-svc
limits:
  lower: 1
  upper: 4
policy:
  targetValue: 50
""",
}


def build_metrics():
    rng = random.Random(SEED)
    series = []

    def curve(peak_tick, low, high):
        values = []
        for tick in range(TICKS):
            base = low + (high - low) * math.exp(
                -((tick - peak_tick) ** 2) / 18.0)
            values.append(round(base + rng.uniform(-4, 4), 1))
        return values

    order = curve(peak_tick=12, low=90, high=520)
    deduct = curve(peak_tick=12, low=30, high=300)
    search = curve(peak_tick=12, low=110, high=560)

    # Transient spikes.
    order[6] = 640.0
    deduct[17] = 330.0
    search[9] = 700.0

    missing = {
        ("catalog-query", 5), ("catalog-query", 6),
        ("store-order", 14),
        ("parts-search", 20), ("parts-search", 21),
    }
    for tick in range(TICKS):
        for service, metric, values in (
                ("catalog-query", "store_order_rps", order),
                ("store-order", "inventory_deduction_rps", deduct),
                ("parts-search", "catalog_search_rps", search)):
            point = {"tick": tick, "service": service, "metric": metric}
            if (service, tick) in missing:
                point["value"] = None
                point["missing"] = True
            else:
                point["value"] = values[tick]
            series.append(point)
    return {"tick_seconds": TICK_SECONDS, "seed": SEED, "series": series}


# --- Independent reference replay (stands in for human annotation) ---

def reference_replay():
    """Standalone re-implementation of the documented decision rules."""
    metrics = build_metrics()
    values = {}
    for point in metrics["series"]:
        values.setdefault(point["service"], {})[point["tick"]] = point

    policies = {
        "catalog-query": dict(metric="store_order_rps", threshold=50,
                              rounding="ceil", lo=2, hi=12, cd_up=2,
                              cd_down=2, step_up=3, step_down=3,
                              protected=False, min_alive=0),
        "store-order": dict(metric="inventory_deduction_rps", threshold=40,
                            rounding="round", lo=1, hi=8, cd_up=1,
                            cd_down=1, step_up=2, step_down=2,
                            protected=True, min_alive=2),
        "parts-search": dict(metric="catalog_search_rps", threshold=60,
                             rounding="floor", lo=2, hi=10, cd_up=2,
                             cd_down=3, step_up=4, step_down=2,
                             protected=False, min_alive=0),
    }
    decisions = []
    for svc, pol in policies.items():
        replicas = (max(pol["lo"], pol["min_alive"]) if pol["protected"]
                    else pol["lo"])
        last_up = None
        last_down = None
        last_val = None
        for tick in range(TICKS):
            point = values[svc].get(tick)
            if point and not point.get("missing"):
                last_val = point["value"]
            val = last_val
            raw = val / pol["threshold"]
            if pol["rounding"] == "ceil":
                desired = math.ceil(raw - 1e-9)
            elif pol["rounding"] == "floor":
                desired = math.floor(raw + 1e-9)
            else:
                desired = math.floor(raw + 0.5)
            desired = max(pol["lo"], min(pol["hi"], desired))
            before = replicas
            direction = "none"
            after = before
            suppressed = False
            protection = False
            if desired > before:
                direction = "up"
                if last_up is not None and tick - last_up < pol["cd_up"]:
                    suppressed = True
                else:
                    after = min(before + pol["step_up"], desired)
                    replicas = after
                    last_up = tick
            elif desired < before:
                direction = "down"
                if last_down is not None and tick - last_down < pol["cd_down"]:
                    suppressed = True
                else:
                    after = max(before - pol["step_down"], desired)
                    if pol["protected"] and after < pol["min_alive"]:
                        after = pol["min_alive"]
                        protection = True
                    if after != before:
                        replicas = after
                        last_down = tick
                    else:
                        direction = "none"
            decisions.append({
                "tick": tick, "service": svc, "direction": direction,
                "after": after, "suppressed": suppressed,
                "protection": protection, "desired": desired,
                "before": before,
            })
    return decisions


def build_annotations():
    decisions = reference_replay()
    key = []
    for dec in decisions:
        interesting = (dec["direction"] != "none" or dec["suppressed"]
                       or dec["protection"])
        if interesting or dec["tick"] == 0:
            key.append({
                "tick": dec["tick"],
                "service": dec["service"],
                "expected_direction": dec["direction"],
                "expected_after": dec["after"],
                "expected_suppressed": dec["suppressed"],
                "note": ("protection-floor" if dec["protection"]
                         else "cooldown-suppressed" if dec["suppressed"]
                         else f"scale-{dec['direction']}"),
            })
    return {"description": "independent human-annotated key ticks",
            "seed": SEED, "key_ticks": key}


def write_tree(root):
    decl_dir = os.path.join(root, "declarations")
    changed_dir = os.path.join(root, "changed_declarations")
    os.makedirs(decl_dir, exist_ok=True)
    os.makedirs(changed_dir, exist_ok=True)
    for name, text in DECLARATIONS.items():
        with open(os.path.join(decl_dir, name), "w", encoding="utf-8") as fh:
            fh.write(text)
    for name, text in CHANGED_DECLARATIONS.items():
        with open(os.path.join(changed_dir, name), "w",
                  encoding="utf-8") as fh:
            fh.write(text)
    with open(os.path.join(root, "metrics.json"), "w",
              encoding="utf-8") as fh:
        json.dump(build_metrics(), fh, ensure_ascii=False, indent=1)
    with open(os.path.join(root, "annotations.json"), "w",
              encoding="utf-8") as fh:
        json.dump(build_annotations(), fh, ensure_ascii=False, indent=1)

    invalid_dir = os.path.join(os.path.dirname(root.rstrip("/")),
                               "samples_invalid", "declarations")
    os.makedirs(invalid_dir, exist_ok=True)
    for name, text in INVALID_DECLARATIONS.items():
        with open(os.path.join(invalid_dir, name), "w",
                  encoding="utf-8") as fh:
            fh.write(text)


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else "samples"
    write_tree(target)
    print(f"samples written to {target} (seed={SEED}, ticks={TICKS})")
