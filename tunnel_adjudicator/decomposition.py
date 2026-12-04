"""三段时延分解、区间校验与窗口切分。"""

from .config import Config
from .models import AnomalyRecord, DecomposedRequest, RequestRecord


def union_intervals(intervals):
    """对左闭右开区间求并集，返回合并后的区间列表。"""
    if not intervals:
        return []
    ordered = sorted(intervals, key=lambda item: (item[0], item[1]))
    merged = [list(ordered[0])]
    for start, end in ordered[1:]:
        if start <= merged[-1][1]:
            if end > merged[-1][1]:
                merged[-1][1] = end
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


def _validate(record: RequestRecord):
    if record.arrival_ms < 0:
        return "NEGATIVE_ARRIVAL", "到达时刻为负"
    if record.process_start_ms < record.arrival_ms:
        return "PROCESS_BEFORE_ARRIVAL", "开始处理时刻早于到达时刻"
    if record.process_end_ms < record.process_start_ms:
        return "REVERSED_PROCESS", "处理结束时刻早于开始时刻，存在时刻倒序"
    if record.bytes_count <= 0:
        return "NON_POSITIVE_BYTES", "资料字节数必须为正数"
    for dep in record.dependencies:
        if dep.end <= dep.start:
            return "INVALID_DEPENDENCY_INTERVAL", f"依赖 {dep.resource} 区间长度非正或时刻倒序"
        if dep.start < record.process_start_ms or dep.end > record.process_end_ms:
            return "DEPENDENCY_OUT_OF_PROCESS", f"依赖 {dep.resource} 区间超出处理区间"
    return None


def split_dependency_resources(dependencies):
    """按依赖资源拆分占用毫秒。

    多个资源在同一毫秒重叠时，该毫秒由涉及的资源等权分摊，
    保证所有资源分摊之和恰好等于依赖并集长度（自洽）。
    """
    if not dependencies:
        return {}, []
    events = []
    for dep in dependencies:
        events.append((dep.start, 1, dep.resource))
        events.append((dep.end, -1, dep.resource))
    events.sort(key=lambda item: (item[0], item[1]))

    active = set()
    previous = events[0][0]
    split = {}
    union_segments = []
    for position, event_type, resource in events:
        if position > previous and active:
            length = position - previous
            union_segments.append((previous, position))
            share = length / len(active)
            for name in active:
                split[name] = split.get(name, 0.0) + share
        if event_type == 1:
            active.add(resource)
        else:
            active.discard(resource)
        previous = position
    return split, union_segments


def _window_index(arrival_ms: int, config: Config):
    index = arrival_ms // config.window_ms
    if index >= config.window_count:
        index = config.window_count - 1
    start = index * config.window_ms
    return index, start, min(config.period_ms, start + config.window_ms)


def decompose_records(records, config: Config):
    """返回 ``(可入账分解结果, 异常清单)``，并对每条入账记录做三段求和校验。"""
    decomposed = []
    anomalies = []
    thresholds = {spec.name: spec.slo.threshold_ms for spec in config.interfaces}

    for record in records:
        error = _validate(record)
        if error is not None:
            code, reason = error
            anomalies.append(
                AnomalyRecord(
                    request_id=record.request_id,
                    interface=record.interface,
                    reason_code=code,
                    reason=reason,
                    record=record.to_dict(),
                )
            )
            continue

        intervals = [(dep.start, dep.end) for dep in record.dependencies]
        merged = union_intervals(intervals)
        dependency_ms = sum(end - start for start, end in merged)
        process_span = record.process_end_ms - record.process_start_ms
        queue_ms = record.process_start_ms - record.arrival_ms
        exec_ms = process_span - dependency_ms
        end_to_end_ms = record.process_end_ms - record.arrival_ms

        if exec_ms < 0:
            anomalies.append(
                AnomalyRecord(
                    request_id=record.request_id,
                    interface=record.interface,
                    reason_code="EXEC_NEGATIVE",
                    reason="执行时延为负，依赖并集超出处理时长",
                    record=record.to_dict(),
                )
            )
            continue
        if queue_ms + exec_ms + dependency_ms != end_to_end_ms:
            anomalies.append(
                AnomalyRecord(
                    request_id=record.request_id,
                    interface=record.interface,
                    reason_code="SEGMENT_SUM_MISMATCH",
                    reason="排队+执行+依赖之和不等于端到端时延",
                    record=record.to_dict(),
                )
            )
            continue

        resource_split, _ = split_dependency_resources(record.dependencies)
        window_index, window_start, window_end = _window_index(record.arrival_ms, config)
        threshold = thresholds[record.interface]
        overshoot = max(0, end_to_end_ms - threshold)
        decomposed.append(
            DecomposedRequest(
                request_id=record.request_id,
                interface=record.interface,
                bytes_count=record.bytes_count,
                window_index=window_index,
                window_start_ms=window_start,
                window_end_ms=window_end,
                arrival_ms=record.arrival_ms,
                process_start_ms=record.process_start_ms,
                process_end_ms=record.process_end_ms,
                end_to_end_ms=end_to_end_ms,
                queue_ms=queue_ms,
                exec_ms=exec_ms,
                dependency_ms=dependency_ms,
                union_dependency_ms=dependency_ms,
                is_timeout=end_to_end_ms > threshold,
                slo_threshold_ms=threshold,
                overshoot_ms=overshoot,
                crafted=record.crafted,
                crafted_kind=record.crafted_kind,
                dependencies=[dep.to_dict() for dep in record.dependencies],
                resource_split={key: round(value, 6) for key, value in sorted(resource_split.items())},
            )
        )
    return decomposed, anomalies
