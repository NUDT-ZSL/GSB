"""把每个训练步切分为计算、通信、空等三类区间并核对恒等式。"""

from collections import defaultdict

from .models import (
    SUM_TOLERANCE,
    Contradiction,
    DeviceStep,
    Event,
    StepWindow,
    rounded,
)


def _contradiction_keys(
    contradictions: list[Contradiction],
) -> set[tuple[str, str, str]]:
    return {
        (item.group_id, item.step_id, item.device_id)
        for item in contradictions
    }


def reconcile(
    index: dict[tuple[str, str], list[Event]],
    contradictions: list[Contradiction],
) -> tuple[list[StepWindow], list[DeviceStep], list[Contradiction]]:
    """逐训练步、逐设备输出计算/通信/空等时长。

    训练步总时长取该并行组在本步的同步屏障窗口（最早开始到最晚结束），
    因此设备在屏障前的启动等待与组内同步等待均计入空等区间。
    """
    bad_keys = _contradiction_keys(contradictions)
    windows: list[StepWindow] = []
    breakdowns: list[DeviceStep] = []
    extra_contradictions: list[Contradiction] = []

    for group_id, step_id in sorted(index, key=lambda key: (key[0], key[1])):
        step_events = index[(group_id, step_id)]
        window_start = min(event.start for event in step_events)
        window_end = max(event.end for event in step_events)
        total_sec = rounded(window_end - window_start)
        windows.append(
            StepWindow(
                step_id=step_id,
                group_id=group_id,
                start=window_start,
                end=window_end,
                total_sec=total_sec,
            )
        )

        by_device: dict[str, list[Event]] = defaultdict(list)
        for event in step_events:
            by_device[event.device_id].append(event)

        for device_id in sorted(by_device):
            device_events = sorted(
                by_device[device_id],
                key=lambda item: (item.start, item.event_id),
            )
            compute_sec = rounded(
                sum(
                    event.duration
                    for event in device_events
                    if event.event_type == "compute"
                )
            )
            comm_sec = rounded(
                sum(
                    event.duration
                    for event in device_events
                    if event.event_type == "communication"
                )
            )
            idle_sec = rounded(
                max(0.0, total_sec - compute_sec - comm_sec)
            )
            key = (group_id, step_id, device_id)
            structurally_invalid = key in bad_keys
            sum_ok = (
                abs((compute_sec + comm_sec + idle_sec) - total_sec)
                <= SUM_TOLERANCE
            )
            valid = sum_ok and not structurally_invalid

            if not sum_ok:
                extra_contradictions.append(
                    Contradiction(
                        code="sum_mismatch",
                        message=(
                            "计算、通信与空等时长之和不等于训练步总时长"
                        ),
                        step_id=step_id,
                        group_id=group_id,
                        device_id=device_id,
                        event_ids=[event.event_id for event in device_events],
                        evidence=[event.to_dict() for event in device_events],
                    )
                )

            breakdowns.append(
                DeviceStep(
                    step_id=step_id,
                    group_id=group_id,
                    device_id=device_id,
                    compute_sec=compute_sec,
                    comm_sec=comm_sec,
                    idle_sec=idle_sec,
                    total_sec=total_sec,
                    valid=valid,
                    event_ids=[event.event_id for event in device_events],
                    evidence=[event.to_dict() for event in device_events],
                )
            )

    all_contradictions = contradictions + extra_contradictions
    all_contradictions.sort(
        key=lambda item: (
            item.group_id,
            item.step_id,
            item.device_id,
            item.code,
        )
    )
    breakdowns.sort(
        key=lambda item: (item.group_id, item.step_id, item.device_id)
    )
    return windows, breakdowns, all_contradictions
