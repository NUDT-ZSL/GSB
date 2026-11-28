"""Job and scenario validation with stable error codes."""

from __future__ import annotations

from typing import Any


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _range_error(name: str, value: Any, width: int) -> str | None:
    if not isinstance(value, list) or len(value) != width:
        return f"{name} must be a closed range of {width} integers"
    if not all(_is_int(item) for item in value):
        return f"{name} must contain integers only"
    if width == 2 and value[0] > value[1]:
        return f"{name} start must not exceed end"
    if width == 4:
        x0, y0, x1, y1 = value
        if min(x0, y0, x1, y1) < 0:
            return f"{name} coordinates must be non-negative"
        if x0 > x1 or y0 > y1:
            return f"{name} lower bounds must not exceed upper bounds"
    return None


def _initial_regions(nodes: list[dict[str, Any]]) -> set[str]:
    return {
        str(node.get("region"))
        for node in nodes
        if node.get("joined_at", 0) <= 0 and node.get("online_initial", True)
    }


def validate_jobs(
    jobs: list[dict[str, Any]],
    nodes: list[dict[str, Any]],
) -> dict[str, Any]:
    """Validate jobs, returning accepted jobs and structured rejections."""

    valid: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    regions = _initial_regions(nodes)
    seen_ids: set[str] = set()

    for ordinal, job in enumerate(jobs):
        errors: list[dict[str, str]] = []
        job_id = job.get("id")
        if not isinstance(job_id, str) or not job_id:
            errors.append(
                {
                    "code": "INVALID_JOB_ID",
                    "message": "job id must be a non-empty string",
                }
            )
            job_id = f"<job-index-{ordinal}>"
        elif job_id in seen_ids:
            errors.append(
                {
                    "code": "DUPLICATE_JOB_ID",
                    "message": f"duplicate job id {job_id}",
                }
            )
        seen_ids.add(str(job_id))

        road_error = _range_error("road_range", job.get("road_range"), 2)
        if road_error:
            errors.append({"code": "INVALID_ROAD_RANGE", "message": road_error})

        tile_error = _range_error("tile_range", job.get("tile_range"), 4)
        if tile_error:
            errors.append({"code": "INVALID_TILE_RANGE", "message": tile_error})

        scan_rows = job.get("scan_rows")
        if not _is_int(scan_rows) or scan_rows <= 0:
            errors.append(
                {
                    "code": "INVALID_SCAN_ROWS",
                    "message": "scan_rows must be a positive integer",
                }
            )

        deadline = job.get("deadline")
        arrival = job.get("arrival", 0)
        if not _is_number(deadline) or deadline <= 0:
            errors.append(
                {
                    "code": "INVALID_DEADLINE",
                    "message": "deadline must be positive",
                }
            )
        elif not _is_number(arrival) or arrival < 0:
            errors.append(
                {
                    "code": "INVALID_ARRIVAL",
                    "message": "arrival must be a non-negative number",
                }
            )
        elif deadline <= arrival:
            errors.append(
                {
                    "code": "DEADLINE_NOT_AFTER_ARRIVAL",
                    "message": "deadline must be later than arrival",
                }
            )

        region = job.get("region")
        if not isinstance(region, str) or region not in regions:
            errors.append(
                {
                    "code": "NO_AVAILABLE_NODE",
                    "message": f"target region {region!r} has no initially available node",
                }
            )

        if not isinstance(job.get("kind"), str) or job.get("kind") not in {
            "route_lookup",
            "tile_scan",
        }:
            errors.append(
                {
                    "code": "INVALID_JOB_KIND",
                    "message": "kind must be route_lookup or tile_scan",
                }
            )

        if errors:
            rejected.append(
                {
                    "job_id": str(job_id),
                    "errors": errors,
                    "job": job,
                }
            )
        else:
            valid.append(job)

    return {
        "valid_jobs": valid,
        "unschedulable_jobs": rejected,
        "valid_job_count": len(valid),
        "invalid_job_count": len(rejected),
    }
