"""铅条宽度补偿、亮度账目与共享缝亮度跳变核验（业务要求 6）。"""

from __future__ import annotations

from dataclasses import dataclass

from .models import AreaAccount, PieceColor, SeamJump, SharedSeam
from .topology import TopologyResult


@dataclass
class CompensationReport:
    """一轮铅条宽度下的补偿账目。"""

    lead_width: float
    accounts: dict[str, AreaAccount]
    seam_jumps: list[SeamJump]
    total_flux_pre: float
    total_flux_post: float
    total_compensation: float


def settle_accounts(
    topology: TopologyResult,
    colors: dict[str, PieceColor],
    seam_jump_threshold: float,
) -> CompensationReport:
    """把光谱亮度与面积分解合并为补偿前后亮度账目。"""
    accounts: dict[str, AreaAccount] = {}
    total_pre = 0.0
    total_post = 0.0
    for pid in sorted(topology.areas):
        account = topology.areas[pid]
        luminance = colors[pid].luminance0
        flux_pre = account.effective_area_pre * luminance
        flux_post = account.effective_area * luminance
        account.intrinsic_luminance = luminance
        account.flux_pre = flux_pre
        account.flux_post = flux_post
        account.lead_compensation = flux_pre - flux_post
        accounts[pid] = account
        total_pre += flux_pre
        total_post += flux_post

    seam_jumps = _seam_jumps(topology.seams, colors, seam_jump_threshold)
    return CompensationReport(
        lead_width=topology.lead_width,
        accounts=accounts,
        seam_jumps=seam_jumps,
        total_flux_pre=total_pre,
        total_flux_post=total_post,
        total_compensation=total_pre - total_post,
    )


def _seam_jumps(
    seams: list[SharedSeam],
    colors: dict[str, PieceColor],
    threshold: float,
) -> list[SeamJump]:
    jumps: list[SeamJump] = []
    for seam in sorted(seams, key=lambda s: s.seam_id):
        lum_a = colors[seam.piece_a].luminance0
        lum_b = colors[seam.piece_b].luminance0
        denom = max(lum_a, lum_b, 1e-12)
        jump = abs(lum_a - lum_b) / denom
        jumps.append(
            SeamJump(
                seam_id=seam.seam_id,
                piece_a=seam.piece_a,
                piece_b=seam.piece_b,
                luminance_a=lum_a,
                luminance_b=lum_b,
                jump=round(jump, 9),
                exceeds=jump > threshold,
            )
        )
    return jumps


def compare_rounds(pre: CompensationReport, post: CompensationReport) -> list[dict]:
    """两轮（不同铅条宽度）逐色片补偿对照表。"""
    rows: list[dict] = []
    for pid in sorted(pre.accounts):
        before = pre.accounts[pid]
        after = post.accounts[pid]
        rows.append(
            {
                "piece_id": pid,
                "lead_width_pre": pre.lead_width,
                "lead_width_post": post.lead_width,
                "effective_area_pre": before.effective_area,
                "effective_area_post": after.effective_area,
                "flux_pre": before.flux_post,
                "flux_post": after.flux_post,
                "compensation_delta": before.flux_post - after.flux_post,
            }
        )
    return rows
