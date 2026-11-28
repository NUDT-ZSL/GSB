"""Link-level bandwidth and latency calculations."""

from __future__ import annotations

from dataclasses import dataclass

from .models import Device, DeviceLedger


@dataclass(frozen=True)
class LinkMetrics:
    cross_device: bool
    cross_rack: bool
    transmitted_bytes: int
    bandwidth_bytes_per_second: int
    transfer_time_ms: float


def link_metrics(
    source: Device,
    target: Device,
    ledger: DeviceLedger,
    tensor_bytes: int,
) -> LinkMetrics:
    if source.device_id == target.device_id:
        return LinkMetrics(
            cross_device=False,
            cross_rack=False,
            transmitted_bytes=0,
            bandwidth_bytes_per_second=0,
            transfer_time_ms=0.0,
        )
    if source.rack_id == target.rack_id:
        bandwidth = min(
            source.bandwidth_bytes_per_second,
            target.bandwidth_bytes_per_second,
        )
        cross_rack = False
    else:
        source_rack = ledger.racks_by_id[source.rack_id]
        target_rack = ledger.racks_by_id[target.rack_id]
        bandwidth = min(
            source.bandwidth_bytes_per_second,
            target.bandwidth_bytes_per_second,
            source_rack.inter_rack_bandwidth_bytes_per_second,
            target_rack.inter_rack_bandwidth_bytes_per_second,
        )
        cross_rack = True
    transfer_time_ms = (tensor_bytes / bandwidth) * 1000.0
    return LinkMetrics(
        cross_device=True,
        cross_rack=cross_rack,
        transmitted_bytes=tensor_bytes,
        bandwidth_bytes_per_second=bandwidth,
        transfer_time_ms=transfer_time_ms,
    )
