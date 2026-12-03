"""Discrimination metrics, perplexity distributions and rank volatility."""

from __future__ import annotations

import math


def _values(rows, label):
    return [row["perplexity"] for row in rows if row["label"] == label]


def distribution_stats(values: list[float]) -> dict:
    if not values:
        return {}
    ordered = sorted(values)

    def quantile(q):
        idx = min(len(ordered) - 1, int(round(q * (len(ordered) - 1))))
        return ordered[idx]

    mean = sum(ordered) / len(ordered)
    var = sum((v - mean) ** 2 for v in ordered) / len(ordered)
    return {
        "count": len(ordered),
        "min": ordered[0],
        "p25": quantile(0.25),
        "median": quantile(0.5),
        "p75": quantile(0.75),
        "max": ordered[-1],
        "mean": mean,
        "std": math.sqrt(var),
    }


def rank_auc(rows: list[dict]) -> float:
    """ROC AUC for 'anomaly' as the positive class, ranked by perplexity.

    Equivalent to the probability that a random anomaly outranks a random
    normal domain (with half credit for ties); computed without any library.
    """
    ordered = sorted(rows, key=lambda row: row["perplexity"])
    ranks = {}
    i = 0
    while i < len(ordered):
        j = i
        while j + 1 < len(ordered) and ordered[j + 1]["perplexity"] == ordered[i]["perplexity"]:
            j += 1
        avg_rank = (i + j) / 2.0 + 1
        for idx in range(i, j + 1):
            ranks[id(ordered[idx])] = avg_rank
        i = j + 1
    n_pos = sum(1 for row in rows if row["label"] == "anomaly")
    n_neg = len(rows) - n_pos
    if n_pos == 0 or n_neg == 0:
        return float("nan")
    rank_sum = sum(ranks[id(row)] for row in rows if row["label"] == "anomaly")
    return (rank_sum - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg)


def ks_separation(rows: list[dict]) -> float:
    """Maximum gap between normal/anomaly empirical CDFs over perplexity."""
    normals = sorted(_values(rows, "normal"))
    anomalies = sorted(_values(rows, "anomaly"))
    if not normals or not anomalies:
        return float("nan")
    points = sorted(set(normals) | set(anomalies))

    def cdf(values, x):
        lo, hi = 0, len(values)
        while lo < hi:
            mid = (lo + hi) // 2
            if values[mid] <= x:
                lo = mid + 1
            else:
                hi = mid
        return lo / len(values)

    return max(abs(cdf(anomalies, x) - cdf(normals, x)) for x in points)


def rank_volatility(per_experiment_rows: dict[str, list[dict]], top_n: int = 10) -> list[dict]:
    """Domains whose rank varies most across experiment configurations."""
    rank_table: dict[str, dict[str, int]] = {}
    for exp_name, rows in per_experiment_rows.items():
        for row in rows:
            rank_table.setdefault(row["domain"], {})[exp_name] = row["rank"]
    volatility = []
    for domain, ranks_by_exp in rank_table.items():
        ranks = list(ranks_by_exp.values())
        volatility.append({
            "domain": domain,
            "min_rank": min(ranks),
            "max_rank": max(ranks),
            "rank_range": max(ranks) - min(ranks),
            "std_rank": _std(ranks),
            "ranks": ranks_by_exp,
        })
    volatility.sort(key=lambda item: (-item["rank_range"], item["domain"]))
    return volatility[:top_n]


def _std(values: list[float]) -> float:
    mean = sum(values) / len(values)
    return math.sqrt(sum((v - mean) ** 2 for v in values) / len(values))


def summarize(rows: list[dict]) -> dict:
    normal_stats = distribution_stats(_values(rows, "normal"))
    anomaly_stats = distribution_stats(_values(rows, "anomaly"))
    return {
        "normal": normal_stats,
        "anomaly": anomaly_stats,
        "auc": rank_auc(rows),
        "ks": ks_separation(rows),
        "mean_pp_gap": anomaly_stats.get("mean", float("nan")) - normal_stats.get("mean", float("nan")),
        "median_pp_gap": anomaly_stats.get("median", float("nan")) - normal_stats.get("median", float("nan")),
    }

