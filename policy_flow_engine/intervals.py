"""Integer interval and five-dimensional match-box utilities."""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from typing import Iterable, Iterator

from .errors import ERROR_CODES, InputDataError

IPV4_MIN = 0
IPV4_MAX = 2**32
PORT_MIN = 0
PORT_MAX = 65536


@dataclass(frozen=True, order=True)
class Interval:
    start: int
    end: int

    def __post_init__(self) -> None:
        if self.start >= self.end:
            raise ValueError(f"empty interval: [{self.start}, {self.end})")

    @property
    def is_single(self) -> bool:
        return self.end - self.start == 1


def normalize_intervals(intervals: Iterable[Interval]) -> list[Interval]:
    ordered = sorted(intervals)
    merged: list[Interval] = []
    for current in ordered:
        if not merged or current.start > merged[-1].end:
            merged.append(current)
        else:
            previous = merged[-1]
            merged[-1] = Interval(previous.start, max(previous.end, current.end))
    return merged


def intersect_interval(left: Interval, right: Interval) -> Interval | None:
    start = max(left.start, right.start)
    end = min(left.end, right.end)
    if start >= end:
        return None
    return Interval(start, end)


def subtract_interval(target: Interval, hole: Interval) -> list[Interval]:
    overlap = intersect_interval(target, hole)
    if overlap is None:
        return [target]
    pieces: list[Interval] = []
    if target.start < overlap.start:
        pieces.append(Interval(target.start, overlap.start))
    if overlap.end < target.end:
        pieces.append(Interval(overlap.end, target.end))
    return pieces


def interval_contains(container: Interval, target: Interval) -> bool:
    return container.start <= target.start and target.end <= container.end


def interval_subtract_all(target: Interval, holes: Iterable[Interval]) -> list[Interval]:
    pieces = [target]
    for hole in holes:
        next_pieces: list[Interval] = []
        for piece in pieces:
            next_pieces.extend(subtract_interval(piece, hole))
        pieces = next_pieces
        if not pieces:
            break
    return pieces or []


def atomic_partition(intervals: Iterable[Interval]) -> list[Interval]:
    """Return the finest contiguous intervals bounded by every input boundary."""

    raw = sorted(intervals)
    if not raw:
        return []
    merged = normalize_intervals(raw)
    if not merged:
        return []
    boundaries: set[int] = set()
    for item in raw:
        boundaries.add(item.start)
        boundaries.add(item.end)
    ordered = sorted(boundaries)
    result: list[Interval] = []
    for left, right in zip(ordered, ordered[1:]):
        if left < right and any(item.start <= left < item.end for item in merged):
            result.append(Interval(left, right))
    return result


def subset_intervals(target: Iterable[Interval], universe: Iterable[Interval]) -> list[Interval]:
    target_norm = normalize_intervals(target)
    universe_norm = normalize_intervals(universe)
    result: list[Interval] = []
    for item in target_norm:
        pieces = interval_subtract_all(item, universe_norm)
        if not pieces:
            result.append(item)
        else:
            covered = []
            cursor = item.start
            for piece in pieces:
                if piece.start > cursor:
                    covered.append(Interval(cursor, piece.start))
                cursor = piece.end
            if cursor < item.end:
                covered.append(Interval(cursor, item.end))
            result.extend(covered)
    return result


def split_interval_by_breaks(target: Interval, breaks: Iterable[int]) -> list[Interval]:
    points = sorted({target.start, target.end, *breaks})
    points = [point for point in points if target.start <= point <= target.end]
    return [
        Interval(left, right)
        for left, right in zip(points, points[1:])
        if left < right
    ]


def ip_interval_to_text(interval: Interval) -> str:
    start = ipaddress.IPv4Address(interval.start)
    end = ipaddress.IPv4Address(interval.end - 1)
    if interval.start == interval.end - 1:
        return str(start)
    try:
        networks = list(ipaddress.summarize_address_range(start, end))
    except ValueError:
        return f"{start}-{end}"
    if len(networks) == 1:
        return str(networks[0])
    return f"{start}-{end}"


def port_interval_to_text(interval: Interval) -> str:
    if interval.start == 0 and interval.end == PORT_MAX:
        return "any"
    if interval.end - interval.start == 1:
        return str(interval.start)
    return f"{interval.start}-{interval.end - 1}"


def parse_ipv4_value(value: object) -> Interval:
    if isinstance(value, int):
        if not 0 <= value < IPV4_MAX:
            raise ValueError("IPv4 integer is out of range")
        return Interval(value, value + 1)
    if not isinstance(value, str):
        raise ValueError("address must be a string, CIDR, or range")
    text = value.strip()
    if text.lower() in {"any", "*", "0.0.0.0/0"}:
        return Interval(IPV4_MIN, IPV4_MAX)
    if "/" in text:
        network = ipaddress.ip_network(text, strict=False)
        if network.version != 4:
            raise ValueError("only IPv4 is supported")
        return Interval(int(network.network_address), int(network.broadcast_address) + 1)
    if "-" in text:
        left, right = (part.strip() for part in text.split("-", 1))
        start = int(ipaddress.IPv4Address(left))
        end = int(ipaddress.IPv4Address(right))
        if start > end:
            raise ValueError("address range start is greater than end")
        return Interval(start, end + 1)
    address = int(ipaddress.IPv4Address(text))
    return Interval(address, address + 1)


def parse_ipv4_values(value: object, *, entry_id: str, field: str) -> list[Interval]:
    values = value if isinstance(value, list) else [value]
    parsed: list[Interval] = []
    for item in values:
        if isinstance(item, dict):
            if "start" in item and "end" in item:
                start = parse_ipv4_value(item["start"]).start
                end = parse_ipv4_value(item["end"]).start
                if start > end:
                    raise InputDataError(
                        ERROR_CODES.ADDRESS_INVALID,
                        entry_id,
                        f"address range is reversed: {item}",
                        field,
                    )
                parsed.append(Interval(start, end + 1))
                continue
            if "cidr" in item:
                parsed.append(parse_ipv4_value(item["cidr"]))
                continue
            if "ip" in item:
                parsed.append(parse_ipv4_value(item["ip"]))
                continue
        try:
            parsed.append(parse_ipv4_value(item))
        except (ValueError, ipaddress.AddressValueError) as exc:
            raise InputDataError(
                ERROR_CODES.ADDRESS_INVALID,
                entry_id,
                f"invalid address value {item!r}: {exc}",
                field,
            ) from exc
    if not parsed:
        raise InputDataError(
            ERROR_CODES.ADDRESS_INVALID, entry_id, "address set is empty", field
        )
    return normalize_intervals(parsed)


def parse_port_value(value: object, *, entry_id: str, field: str) -> list[Interval]:
    values = value if isinstance(value, list) else [value]
    parsed: list[Interval] = []
    for item in values:
        try:
            if isinstance(item, int):
                if not PORT_MIN <= item < PORT_MAX:
                    raise ValueError("port is out of range")
                parsed.append(Interval(item, item + 1))
                continue
            if isinstance(item, dict):
                start = int(item["start"])
                end = int(item["end"])
                if start > end:
                    raise InputDataError(
                        ERROR_CODES.PORT_RANGE_REVERSED,
                        entry_id,
                        f"port range start {start} is greater than end {end}",
                        field,
                    )
                if start < PORT_MIN or end >= PORT_MAX:
                    raise ValueError("port is out of range")
                parsed.append(Interval(start, end + 1))
                continue
            if not isinstance(item, str):
                raise ValueError("port must be an integer, range, or any")
            text = item.strip().lower()
            if text in {"any", "*", "0-65535"}:
                parsed.append(Interval(PORT_MIN, PORT_MAX))
                continue
            if "-" in text:
                left, right = (part.strip() for part in text.split("-", 1))
                start, end = int(left), int(right)
                if start > end:
                    raise InputDataError(
                        ERROR_CODES.PORT_RANGE_REVERSED,
                        entry_id,
                        f"port range {item!r} has start greater than end",
                        field,
                    )
                if start < PORT_MIN or end >= PORT_MAX:
                    raise ValueError("port is out of range")
                parsed.append(Interval(start, end + 1))
                continue
            port = int(text)
            if not PORT_MIN <= port < PORT_MAX:
                raise ValueError("port is out of range")
            parsed.append(Interval(port, port + 1))
        except InputDataError:
            raise
        except (ValueError, KeyError, TypeError) as exc:
            raise InputDataError(
                ERROR_CODES.PORT_INVALID,
                entry_id,
                f"invalid port value {item!r}: {exc}",
                field,
            ) from exc
    if not parsed:
        raise InputDataError(
            ERROR_CODES.PORT_INVALID, entry_id, "port set is empty", field
        )
    return normalize_intervals(parsed)


@dataclass(frozen=True)
class MatchBox:
    src_ip: Interval
    dst_ip: Interval
    protocol: str
    src_port: Interval
    dst_port: Interval

    def intersect(self, other: "MatchBox") -> "MatchBox | None":
        if (
            self.protocol != other.protocol
            and self.protocol != "any"
            and other.protocol != "any"
        ):
            return None
        protocol = (
            other.protocol
            if self.protocol == "any" and other.protocol != "any"
            else self.protocol
        )
        src_ip = intersect_interval(self.src_ip, other.src_ip)
        dst_ip = intersect_interval(self.dst_ip, other.dst_ip)
        src_port = intersect_interval(self.src_port, other.src_port)
        dst_port = intersect_interval(self.dst_port, other.dst_port)
        if None in (src_ip, dst_ip, src_port, dst_port):
            return None
        return MatchBox(src_ip, dst_ip, protocol, src_port, dst_port)

    def contains(self, other: "MatchBox") -> bool:
        return (
            (self.protocol == "any" or self.protocol == other.protocol)
            and interval_contains(self.src_ip, other.src_ip)
            and interval_contains(self.dst_ip, other.dst_ip)
            and interval_contains(self.src_port, other.src_port)
            and interval_contains(self.dst_port, other.dst_port)
        )

    def equal_match(self, other: "MatchBox") -> bool:
        return self == other

    def to_dict(self) -> dict:
        return {
            "src_ip": ip_interval_to_text(self.src_ip),
            "dst_ip": ip_interval_to_text(self.dst_ip),
            "protocol": self.protocol,
            "src_port": port_interval_to_text(self.src_port),
            "dst_port": port_interval_to_text(self.dst_port),
        }

    def numeric_dict(self) -> dict:
        return {
            "src_ip": [self.src_ip.start, self.src_ip.end],
            "dst_ip": [self.dst_ip.start, self.dst_ip.end],
            "protocol": self.protocol,
            "src_port": [self.src_port.start, self.src_port.end],
            "dst_port": [self.dst_port.start, self.dst_port.end],
        }


def _interval_slice_dimension(
    box: MatchBox, dimension: str, interval: Interval
) -> MatchBox:
    values = box.numeric_dict()
    values[dimension] = [interval.start, interval.end]
    return MatchBox(
        src_ip=Interval(*values["src_ip"]),
        dst_ip=Interval(*values["dst_ip"]),
        protocol=values["protocol"],
        src_port=Interval(*values["src_port"]),
        dst_port=Interval(*values["dst_port"]),
    )


def subtract_box(target: MatchBox, hole: MatchBox) -> list[MatchBox]:
    """Return a disjoint rectangle decomposition of target minus hole."""

    overlap = target.intersect(hole)
    if overlap is None:
        return [target]
    dimensions = ("src_ip", "dst_ip", "src_port", "dst_port")
    pieces: list[MatchBox] = []
    for dimension in dimensions:
        target_interval = getattr(target, dimension)
        hole_interval = getattr(overlap, dimension)
        if target_interval.start < hole_interval.start:
            prefix = _interval_slice_dimension(
                target, dimension, Interval(target_interval.start, hole_interval.start)
            )
            for earlier in dimensions[: dimensions.index(dimension)]:
                prefix = _interval_slice_dimension(
                    prefix, earlier, getattr(overlap, earlier)
                )
            pieces.append(prefix)
        if hole_interval.end < target_interval.end:
            suffix = _interval_slice_dimension(
                target, dimension, Interval(hole_interval.end, target_interval.end)
            )
            for earlier in dimensions[: dimensions.index(dimension)]:
                suffix = _interval_slice_dimension(
                    suffix, earlier, getattr(overlap, earlier)
                )
            pieces.append(suffix)
    return pieces


def subtract_boxes(target: MatchBox, holes: Iterable[MatchBox]) -> list[MatchBox]:
    pieces = [target]
    for hole in holes:
        next_pieces: list[MatchBox] = []
        for piece in pieces:
            next_pieces.extend(subtract_box(piece, hole))
        pieces = next_pieces
        if not pieces:
            break
    return pieces


def iter_interval_points(interval: Interval, cuts: Iterable[int]) -> Iterator[int]:
    points = {interval.start, interval.end - 1, *cuts}
    for point in sorted(point for point in points if interval.start <= point < interval.end):
        yield point

