"""Per-cell / per-worker diagnostic views over stored round records.

Diagnostics read exclusively from the persisted round record, so the numbers
are guaranteed to share the same source as the issued orders.
"""

import json
import os


def load_round(store_dir, round_idx=None):
    if round_idx is not None:
        path = os.path.join(store_dir, f"round_{round_idx:03d}.json")
        if not os.path.exists(path):
            raise FileNotFoundError(f"no stored round record: {path}")
    else:
        files = sorted(f for f in os.listdir(store_dir)
                       if f.startswith("round_") and f.endswith(".json"))
        if not files:
            raise FileNotFoundError(f"no stored rounds in {store_dir}")
        path = os.path.join(store_dir, files[-1])
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def cell_detail(record, x, y):
    key = f"{x},{y}"
    return {
        "cell": [x, y],
        "score": record["scores"].get(key),
        "threats": record["occlusion"].get(key, {}),
    }


def worker_detail(record, wid):
    assignment = next((a for a in record["assignments"] if a["worker"] == wid),
                      None)
    reach = record["reachability"].get(wid,
                                       {"reachable": [], "unreachable": []})
    rejected = [r for r in record["rejected"] if r["worker"] == wid]
    return {
        "worker": wid,
        "assignment": assignment,
        "reachable": reach["reachable"],
        "unreachable": reach["unreachable"],
        "rejected": rejected,
        "adjacency": record["evidence"]["adjacency"].get(wid, []),
    }


def conflict_view(record):
    return {
        "conflicts": record["conflicts"],
        "arbitration": record["arbitration"],
        "rejected": record["rejected"],
    }
