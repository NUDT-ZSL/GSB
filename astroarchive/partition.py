"""分区归属、空间几何与跨季重复保留裁决。"""

import math

from . import config


def angular_delta_ra(value, boundary):
    """赤经方向到边界的最小角距离，正确处理 0/360 度接缝。"""
    delta = abs(value - boundary) % 360.0
    return min(delta, 360.0 - delta)


def primary_cell(ra, dec):
    ra_idx = int(ra // config.RA_BIN_WIDTH)
    dec_idx = int((dec - config.DEC_MIN) // config.DEC_BIN_WIDTH)
    ra_idx = min(ra_idx, int(config.RA_MAX // config.RA_BIN_WIDTH) - 1)
    dec_idx = min(dec_idx, int((config.DEC_MAX - config.DEC_MIN) // config.DEC_BIN_WIDTH) - 1)
    return ra_idx, dec_idx


def cell_bounds(ra_idx, dec_idx):
    ra_lo = ra_idx * config.RA_BIN_WIDTH
    ra_hi = min(ra_lo + config.RA_BIN_WIDTH, config.RA_MAX)
    dec_lo = config.DEC_MIN + dec_idx * config.DEC_BIN_WIDTH
    dec_hi = min(dec_lo + config.DEC_BIN_WIDTH, config.DEC_MAX)
    return ra_lo, ra_hi, dec_lo, dec_hi


def _distance_to_cell(ra, dec, ra_idx, dec_idx):
    ra_lo, ra_hi, dec_lo, dec_hi = cell_bounds(ra_idx, dec_idx)
    if ra_lo <= ra <= ra_hi:
        d_ra = 0.0
    else:
        d_ra = min(
            angular_delta_ra(ra, ra_lo),
            angular_delta_ra(ra, ra_hi),
        )
    if dec_lo <= dec <= dec_hi:
        d_dec = 0.0
    else:
        d_dec = min(abs(dec - dec_lo), abs(dec - dec_hi))
    return math.sqrt(d_ra * d_ra + d_dec * d_dec)


def candidate_cells(ra, dec):
    """主格 + 落在重叠裕量内的相邻格，顺序确定性输出。"""
    base_ra, base_dec = primary_cell(ra, dec)
    n_ra = int(config.RA_MAX // config.RA_BIN_WIDTH)
    n_dec = int((config.DEC_MAX - config.DEC_MIN) // config.DEC_BIN_WIDTH)
    cells = []
    for d_ra in (-1, 0, 1):
        ra_idx = (base_ra + d_ra) % n_ra
        for d_dec in (-1, 0, 1):
            dec_idx = base_dec + d_dec
            if dec_idx < 0 or dec_idx >= n_dec:
                continue
            distance = _distance_to_cell(ra, dec, ra_idx, dec_idx)
            if distance <= config.OVERLAP_MARGIN:
                cells.append((ra_idx, dec_idx, round(distance, 6)))
    return cells


def partition_id(season, ra_idx, dec_idx, generation=0):
    return f"g{generation}-s{season:02d}-r{ra_idx:02d}d{dec_idx:02d}"


def assign_partitions(rows):
    """为每条记录计算主分区与候选分区，返回归属明细。"""
    assignments = []
    for row in rows:
        cells = candidate_cells(row["ra"], row["dec"])
        primary = partition_id(row["season"], cells[0][0], cells[0][1])
        candidates = [
            {
                "partition_id": partition_id(row["season"], ra_idx, dec_idx),
                "ra_idx": ra_idx,
                "dec_idx": dec_idx,
                "distance_deg": distance,
                "is_primary": partition_id(row["season"], ra_idx, dec_idx) == primary,
            }
            for ra_idx, dec_idx, distance in cells
        ]
        assignments.append(
            {
                "record_id": row["record_id"],
                "season": row["season"],
                "ra": row["ra"],
                "dec": row["dec"],
                "primary_partition": primary,
                "n_candidates": len(candidates),
                "candidates": candidates,
            }
        )
    return assignments


def adjudicate_duplicates(rows):
    """按 (ra,dec,filter) 分组，依据来源季优先级/时间戳/记录ID可复算保留裁决。"""
    groups = {}
    for row in rows:
        key = (row["ra"], row["dec"], row["filter"])
        groups.setdefault(key, []).append(row)

    decisions = []
    retained = set()
    for key in sorted(groups):
        members = groups[key]
        if len(members) == 1:
            retained.add(members[0]["record_id"])
            continue
        ordered = sorted(
            members,
            key=lambda item: (
                -config.season_priority(item["season"]),
                item["obs_ts"],
                item["record_id"],
            ),
        )
        winner = ordered[0]
        retained.add(winner["record_id"])
        for loser in ordered[1:]:
            decisions.append(
                {
                    "dedup_key": f"ra={key[0]}|dec={key[1]}|filter={key[2]}",
                    "retained_record_id": winner["record_id"],
                    "retained_season": winner["season"],
                    "retained_obs_ts": winner["obs_ts"],
                    "superseded_record_id": loser["record_id"],
                    "superseded_season": loser["season"],
                    "superseded_obs_ts": loser["obs_ts"],
                    "reason": (
                        "来源季优先级更高"
                        if winner["season"] > loser["season"]
                        else "同季观测时间戳更早"
                        if winner["obs_ts"] < loser["obs_ts"]
                        else "同季同时间戳时记录ID字典序更小"
                    ),
                }
            )
    return sorted(decisions, key=lambda item: item["superseded_record_id"]), retained

