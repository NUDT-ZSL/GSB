"""Per-member, per-priority token-bucket burst shaping.

Model (deterministic, integer policy parameters; byte accounting with a
fine sub-step fluid approximation):

* Each priority group on a member gets an integer token rate (bytes/s) and
  an integer bucket capacity (bytes). Auto allocation reserves the configured
  protected share of link capacity for priority 1 (high); priority 2 gets
  its demand up to the residual rate; priority 3 (low) receives only the
  leftover rate. Explicit integer overrides in config are honored.
* Traffic arrivals combine the sustained bandwidth spread evenly with the
  declared frame-burst features (``frame_size_bytes * burst_frames``) injected
  on a deterministic phase cycle.
* Token-bucket non-conforming bytes and queue-overflow bytes are counted as
  estimated drops. A strict-priority work-conserving link scheduler transmits
  at most the member capacity per period, so the shaped per-period send total
  never exceeds link capacity.
"""

from __future__ import annotations
import math
from dataclasses import dataclass, field
from typing import Mapping, Sequence

from .models import BYTES_PER_MBPS, PRIORITY_NAMES, AppConfig, Member, Stream


@dataclass
class ShapingResult:
    rows: list[dict[str, object]] = field(default_factory=list)
    totals: list[dict[str, object]] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return {"rows": self.rows, "member_totals": self.totals}


def _int_config_map(value: object) -> dict[int, int | None]:
    result: dict[int, int | None] = {1: None, 2: None, 3: None}
    if isinstance(value, dict):
        for key, val in value.items():
            try:
                priority = int(key)
            except (TypeError, ValueError):
                continue
            if val is None:
                result[priority] = None
            else:
                result[priority] = int(val)
    return result


def compute_shaping(
    streams: Sequence[Stream],
    members: Sequence[Member] | Mapping[str, Member],
    assignment: Mapping[str, str],
    config: AppConfig,
) -> ShapingResult:
    if isinstance(members, Mapping):
        members_by_id = dict(members)
        link_order = sorted(members_by_id)
    else:
        members_by_id = {member.link_id: member for member in members}
        link_order = [member.link_id for member in members]

    sc = config.shaping
    period_s = float(sc.get("period_s", 0.1))
    periods = int(sc.get("periods", 90))
    substeps = max(1, int(sc.get("substeps", 10)))
    cycle = max(1, int(sc.get("burst_cycle_periods", 10)))
    queue_limit = int(sc.get("queue_limit_bytes", 16 * 1024 * 1024))
    protected_share = float(sc.get("protected_share_high", 0.4))
    loss_cap = {int(k): float(v) for k, v in sc.get("loss_cap", {}).items()}
    rate_overrides = _int_config_map(sc.get("token_rate_mbps"))
    bucket_overrides = _int_config_map(sc.get("bucket_capacity_bytes"))

    step_s = period_s / substeps
    result = ShapingResult()
    streams_by_id = {stream.stream_id: stream for stream in streams}

    for link_id in link_order:
        member = members_by_id[link_id]
        capacity_mbps = float(member.capacity_mbps)
        cap_bps = int(round(capacity_mbps * BYTES_PER_MBPS))
        cap_per_period = cap_bps * period_s
        cap_per_sub = cap_bps * step_s
        protected_min_mbps = int(math.floor(capacity_mbps * protected_share))

        groups: dict[int, list[Stream]] = {1: [], 2: [], 3: []}
        for stream_id, owner in assignment.items():
            if owner != link_id:
                continue
            stream = streams_by_id.get(stream_id)
            if stream is not None and stream.priority in groups:
                groups[stream.priority].append(stream)
        for priority in groups:
            groups[priority].sort(key=lambda stream: stream.stream_id)

        # ---- integer token-rate / bucket allocation ---------------------
        params: dict[int, dict[str, int]] = {}
        allocated_rate = 0
        for priority in (1, 2, 3):
            group = groups[priority]
            offered_mbps = sum(stream.bandwidth_mbps for stream in group)
            burst_bytes = sum(stream.burst_bytes() for stream in group)
            offered_bps = int(math.floor(offered_mbps * BYTES_PER_MBPS))
            override_rate = rate_overrides.get(priority)
            if override_rate is not None and override_rate > 0:
                token_rate_bps = override_rate * BYTES_PER_MBPS
            elif priority == 1:
                floor_bps = int(math.floor(cap_bps * protected_share))
                token_rate_bps = max(floor_bps, min(cap_bps, offered_bps))
            elif priority == 2:
                residual = max(0, cap_bps - allocated_rate)
                token_rate_bps = min(residual, offered_bps) if offered_bps > 0 else 0
            else:
                # Low priority only consumes the leftover rate budget.
                token_rate_bps = max(0, cap_bps - allocated_rate)
            allocated_rate += token_rate_bps

            override_bucket = bucket_overrides.get(priority)
            if override_bucket is not None and override_bucket > 0:
                bucket_bytes = int(override_bucket)
            else:
                bucket_bytes = max(4096, int(burst_bytes))
            params[priority] = {
                "token_rate_bps": int(token_rate_bps),
                "bucket_capacity_bytes": int(bucket_bytes),
                "offered_bps": int(offered_bps),
                "burst_bytes": int(burst_bytes),
            }

        # ---- deterministic discrete simulation --------------------------
        state: dict[int, dict[str, float]] = {}
        counters: dict[int, dict[str, int]] = {}
        for priority in (1, 2, 3):
            params_p = params[priority]
            state[priority] = {
                "tokens": float(params_p["bucket_capacity_bytes"]),
                "queue": 0.0,
                "queue_max": 0.0,
            }
            counters[priority] = {
                "offered_bytes": 0,
                "accepted_bytes": 0,
                "sent_bytes": 0,
                "drop_tb_bytes": 0,
                "drop_q_bytes": 0,
                "base_carry": 0.0,
            }

        period_sent: list[float] = []
        for period in range(periods):
            sent_this_period = 0.0
            # Deterministic burst spikes for this period, per priority.
            spikes: dict[int, int] = {1: 0, 2: 0, 3: 0}
            for priority in (1, 2, 3):
                for index, stream in enumerate(groups[priority]):
                    phase = index % cycle
                    if period % cycle == phase:
                        spikes[priority] += stream.burst_bytes()

            for substep in range(substeps):
                # Arrivals + token bucket conformance + queueing.
                for priority in (1, 2, 3):
                    param = params[priority]
                    st = state[priority]
                    ct = counters[priority]
                    offered_bps = param["offered_bps"]
                    ct["base_carry"] += offered_bps * step_s
                    base_bytes = int(math.floor(ct["base_carry"]))
                    ct["base_carry"] -= base_bytes
                    arrival = base_bytes
                    if substep == 0:
                        arrival += spikes[priority]

                    ct["offered_bytes"] += arrival
                    st["tokens"] += param["token_rate_bps"] * step_s
                    if arrival <= st["tokens"]:
                        accepted = float(arrival)
                    else:
                        accepted = max(0.0, st["tokens"])
                        ct["drop_tb_bytes"] += int(round(arrival - accepted))
                    st["tokens"] -= accepted
                    if st["tokens"] > param["bucket_capacity_bytes"]:
                        st["tokens"] = float(param["bucket_capacity_bytes"])
                    if st["tokens"] < 0.0:
                        st["tokens"] = 0.0
                    ct["accepted_bytes"] += int(round(accepted))

                    st["queue"] += accepted
                    if st["queue"] > queue_limit:
                        overflow = st["queue"] - queue_limit
                        ct["drop_q_bytes"] += int(math.ceil(overflow))
                        st["queue"] = float(queue_limit)
                    if st["queue"] > st["queue_max"]:
                        st["queue_max"] = st["queue"]

                # Strict-priority work-conserving link scheduler. High is
                # served first and therefore receives its protected minimum
                # whenever traffic exists; low uses only residual service.
                service_budget = cap_per_sub
                for priority in (1, 2, 3):
                    st = state[priority]
                    ct = counters[priority]
                    served = min(st["queue"], service_budget)
                    st["queue"] -= served
                    service_budget -= served
                    ct["sent_bytes"] += int(round(served))
                    sent_this_period += served
                    if service_budget <= 1e-9:
                        break
            period_sent.append(sent_this_period)

        max_period_sent = max(period_sent) if period_sent else 0.0
        total_sent = sum(counters[p]["sent_bytes"] for p in (1, 2, 3))
        total_offered = sum(counters[p]["offered_bytes"] for p in (1, 2, 3))
        within_capacity = max_period_sent <= cap_per_period + 1e-6

        result.totals.append(
            {
                "link_id": link_id,
                "capacity_mbps": capacity_mbps,
                "cap_per_period_bytes": round(cap_per_period, 3),
                "max_period_sent_bytes": round(max_period_sent, 3),
                "sent_mbps_peak": round(max_period_sent / period_s / BYTES_PER_MBPS, 6),
                "total_sent_bytes": int(total_sent),
                "total_offered_bytes": int(total_offered),
                "within_capacity": bool(within_capacity),
                "detail": {
                    "period_s": period_s,
                    "periods": periods,
                    "substeps": substeps,
                    "burst_cycle_periods": cycle,
                    "protected_share_high": protected_share,
                    "queue_limit_bytes": queue_limit,
                },
            }
        )

        for priority in (1, 2, 3):
            group = groups[priority]
            param = params[priority]
            ct = counters[priority]
            st = state[priority]
            dropped = ct["drop_tb_bytes"] + ct["drop_q_bytes"]
            offered_total = ct["offered_bytes"]
            drop_rate = (dropped / offered_total) if offered_total > 0 else 0.0
            cap = loss_cap.get(priority)
            result.rows.append(
                {
                    "link_id": link_id,
                    "priority": priority,
                    "priority_name": PRIORITY_NAMES[priority],
                    "stream_count": len(group),
                    "offered_mbps": round(sum(s.bandwidth_mbps for s in group), 6),
                    "burst_bytes": param["burst_bytes"],
                    "token_rate_bps": param["token_rate_bps"],
                    "bucket_capacity_bytes": param["bucket_capacity_bytes"],
                    "queue_depth_bytes": int(round(st["queue"])),
                    "queue_depth_max_bytes": int(math.ceil(st["queue_max"])),
                    "offered_bytes": int(offered_total),
                    "sent_bytes": int(ct["sent_bytes"]),
                    "dropped_bytes": int(dropped),
                    "drop_rate": round(drop_rate, 9),
                    "loss_cap": cap,
                    "within_loss_cap": (cap is None or drop_rate <= cap + 1e-12),
                    "protected_min_share_mbps": float(protected_min_mbps) if priority == 1 else 0.0,
                    "detail": {
                        "drop_token_bucket_bytes": ct["drop_tb_bytes"],
                        "drop_queue_overflow_bytes": ct["drop_q_bytes"],
                        "accepted_bytes": ct["accepted_bytes"],
                    },
                }
            )

    return result
