"""预测残差统计与回滚重放一致性报告。

- 残差 = 客户端预测轨迹角度 - 服务端权威快照角度，**只在存在权威对照的
  确认时刻**（权威快照 tick）统计；输出逐步残差、每学员最大残差及其时刻、
  残差超过关卡 ``residual_limit_deg`` 的连续对照时段。
- 一致性 = 回滚重演轨迹与权威轨迹在每个确认时刻逐关节比对，偏差超过
  ``replay_tol_deg`` 即不一致；给出首个不一致时刻与字段（``angles.<joint>``）。
"""

from __future__ import annotations

from typing import Any

from .geometry import max_abs_diff


def _ordered_auth(auth_snapshots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        auth_snapshots,
        key=lambda snap: (int(snap["tick"]), str(snap["id"])),
    )


def compute_residuals(
    level: dict[str, Any],
    prediction_trajectory: list[dict[str, Any]],
    auth_snapshots: list[dict[str, Any]],
) -> dict[str, Any]:
    """汇总预测-权威残差序列、最大值与超限时段。"""
    joint_ids = [joint["id"] for joint in level["joints"]]
    limit = float(level["residual_limit_deg"])
    pred_by_tick = {int(snap["tick"]): snap for snap in prediction_trajectory}

    series: list[dict[str, Any]] = []
    for snapshot in _ordered_auth(auth_snapshots):
        tick = int(snapshot["tick"])
        predicted = pred_by_tick.get(tick)
        if predicted is None:
            continue
        residuals = {
            joint_id: round(
                float(predicted["angles"][joint_id])
                - float(snapshot["angles"][joint_id]),
                12,
            )
            for joint_id in joint_ids
        }
        abs_residuals = {
            joint_id: abs(residuals[joint_id]) for joint_id in joint_ids
        }
        max_joint = joint_ids[0]
        max_abs = -1.0
        for joint_id in joint_ids:
            if abs_residuals[joint_id] > max_abs:
                max_abs = abs_residuals[joint_id]
                max_joint = joint_id
        series.append(
            {
                "tick": tick,
                "residuals": residuals,
                "max_abs_residual_deg": round(max_abs, 12),
                "max_joint": max_joint,
            }
        )

    max_residual: dict[str, Any] | None = None
    for entry in series:
        value = float(entry["max_abs_residual_deg"])
        if max_residual is None or value > float(max_residual["value_deg"]):
            max_residual = {
                "tick": entry["tick"],
                "joint": entry["max_joint"],
                "value_deg": value,
            }

    exceed_periods: list[dict[str, Any]] = []
    run: list[dict[str, Any]] = []

    def flush() -> None:
        if not run:
            return
        peak = max(run, key=lambda entry: float(entry["max_abs_residual_deg"]))
        exceed_periods.append(
            {
                "start_tick": int(run[0]["tick"]),
                "end_tick": int(run[-1]["tick"]),
                "confirmation_ticks": [int(entry["tick"]) for entry in run],
                "peak_tick": int(peak["tick"]),
                "peak_joint": peak["max_joint"],
                "peak_value_deg": round(float(peak["max_abs_residual_deg"]), 12),
            }
        )

    for entry in series:
        if float(entry["max_abs_residual_deg"]) > limit:
            run.append(entry)
        else:
            flush()
            run = []
    flush()

    return {
        "limit_deg": limit,
        "comparison_ticks": [int(entry["tick"]) for entry in series],
        "series": series,
        "max_residual": max_residual,
        "exceed_periods": exceed_periods,
    }


def compare_replay_consistency(
    level: dict[str, Any],
    replay_trajectory: list[dict[str, Any]],
    auth_snapshots: list[dict[str, Any]],
) -> dict[str, Any]:
    """重演轨迹 vs 权威轨迹在每个确认时刻的一致性报告。"""
    joint_ids = [joint["id"] for joint in level["joints"]]
    tol = float(level["replay_tol_deg"])
    replay_by_tick = {int(snap["tick"]): snap for snap in replay_trajectory}

    checks: list[dict[str, Any]] = []
    first_inconsistency: dict[str, Any] | None = None
    worst: dict[str, Any] | None = None
    inconsistent_count = 0

    for snapshot in _ordered_auth(auth_snapshots):
        tick = int(snapshot["tick"])
        replayed = replay_by_tick.get(tick)
        if replayed is None:
            continue
        signed_deltas = {
            joint_id: round(
                float(replayed["angles"][joint_id])
                - float(snapshot["angles"][joint_id]),
                12,
            )
            for joint_id in joint_ids
        }
        max_abs, max_joint = max_abs_diff(
            replayed["angles"], snapshot["angles"], joint_ids
        )
        max_abs = round(max_abs, 12)
        consistent = max_abs <= tol
        check = {
            "tick": tick,
            "replay_angles": {
                joint_id: round(float(replayed["angles"][joint_id]), 12)
                for joint_id in joint_ids
            },
            "authoritative_angles": {
                joint_id: round(float(snapshot["angles"][joint_id]), 12)
                for joint_id in joint_ids
            },
            "joint_deltas_signed": signed_deltas,
            "max_abs_delta_deg": max_abs,
            "max_joint": max_joint,
            "consistent": consistent,
        }
        checks.append(check)
        if not consistent:
            inconsistent_count += 1
            if first_inconsistency is None:
                first_inconsistency = {
                    "tick": tick,
                    "field": f"angles.{max_joint}",
                    "joint_id": max_joint,
                    "replay_angle_deg": check["replay_angles"][max_joint],
                    "authoritative_angle_deg": check["authoritative_angles"][max_joint],
                    "signed_delta_deg": signed_deltas[max_joint],
                    "abs_delta_deg": max_abs,
                    "limit_deg": tol,
                }
            if worst is None or max_abs > float(worst["delta_deg"]):
                worst = {
                    "tick": tick,
                    "joint": max_joint,
                    "delta_deg": max_abs,
                }

    return {
        "replay_tol_deg": tol,
        "confirmation_count": len(checks),
        "inconsistent_count": inconsistent_count,
        "all_consistent": inconsistent_count == 0,
        "checks": checks,
        "first_inconsistency": first_inconsistency,
        "worst": worst,
    }
