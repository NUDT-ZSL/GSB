"""按观测季与天区范围汇总归档分片合并进度账目，并与样本声明独立对账。"""
from __future__ import annotations


def _bucket():
    return {
        "completed": {"jobs": 0, "size_gb": 0.0},
        "queued": {"jobs": 0, "size_gb": 0.0},
        "reallocating": {"jobs": 0, "size_gb": 0.0},
        "total": {"jobs": 0, "size_gb": 0.0},
    }


def _add(bucket, category, size_gb):
    bucket[category]["jobs"] += 1
    bucket[category]["size_gb"] = round(bucket[category]["size_gb"] + size_gb, 3)
    bucket["total"]["jobs"] += 1
    bucket["total"]["size_gb"] = round(bucket["total"]["size_gb"] + size_gb, 3)


def progress_report(jobs, final_status, open_realloc_ids, shard_records):
    """汇总进度并与分片声明总量独立对账。"""
    groups = {}
    for job in jobs:
        key = f"{job.season} {job.sky_key}"
        bucket = groups.setdefault(key, _bucket())
        if final_status[job.job_id] == "completed":
            category = "completed"
        elif job.job_id in open_realloc_ids:
            category = "reallocating"
        else:
            category = "queued"
        _add(bucket, category, job.size_gb)

    declared = {}
    for rec in shard_records:
        sky = (
            f"RA[{rec['ra_min']:g},{rec['ra_max']:g}]"
            f" DEC[{rec['dec_min']:g},{rec['dec_max']:g}]"
        )
        key = f"{rec['season']} {sky}"
        bucket = declared.setdefault(key, {"jobs": 0, "size_gb": 0.0})
        bucket["jobs"] += 1
        bucket["size_gb"] = round(bucket["size_gb"] + rec["size_gb"], 3)

    discrepancies = []
    for key in sorted(declared):
        got = groups.get(key, _bucket())["total"]
        want = declared[key]
        if got["jobs"] != want["jobs"] or abs(got["size_gb"] - want["size_gb"]) > 1e-6:
            discrepancies.append({"group": key, "declared": want, "accounted": got})
    for key in sorted(groups):
        if key not in declared:
            discrepancies.append(
                {"group": key, "declared": None, "accounted": groups[key]["total"]}
            )

    declared_total_jobs = sum(b["jobs"] for b in declared.values())
    declared_total_size = round(sum(b["size_gb"] for b in declared.values()), 3)
    accounted_total_jobs = sum(b["total"]["jobs"] for b in groups.values())
    accounted_total_size = round(sum(b["total"]["size_gb"] for b in groups.values()), 3)
    if (
        declared_total_jobs != accounted_total_jobs
        or abs(declared_total_size - accounted_total_size) > 1e-6
    ):
        discrepancies.append(
            {
                "group": "__total__",
                "declared": {
                    "jobs": declared_total_jobs,
                    "size_gb": declared_total_size,
                },
                "accounted": {
                    "jobs": accounted_total_jobs,
                    "size_gb": accounted_total_size,
                },
            }
        )

    return {
        "groups": [{"group": key, **groups[key]} for key in sorted(groups)],
        "reconciliation": {
            "declared_total": {
                "jobs": declared_total_jobs,
                "size_gb": declared_total_size,
            },
            "accounted_total": {
                "jobs": accounted_total_jobs,
                "size_gb": accounted_total_size,
            },
            "reconciled": not discrepancies,
            "discrepancies": discrepancies,
        },
    }
