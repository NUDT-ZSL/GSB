"""Small deterministic astronomy helpers used by the synthetic sample."""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone
from typing import Any

from .mathutil import clamp


UTC = timezone.utc


def parse_utc(value: str) -> datetime:
    if not isinstance(value, str) or not value:
        raise ValueError("observation_time_utc must be a non-empty ISO-8601 string")
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def date_key(value: datetime | date) -> str:
    if isinstance(value, datetime):
        return value.astimezone(UTC).date().isoformat()
    return value.isoformat()


def parse_date(value: str) -> date:
    return date.fromisoformat(value)


def iter_dates(start: date, end: date) -> list[date]:
    result: list[date] = []
    cursor = start
    while cursor <= end:
        result.append(cursor)
        cursor += timedelta(days=1)
    return result


def julian_day(value: datetime) -> float:
    utc = value.astimezone(UTC)
    return utc.timestamp() / 86400.0 + 2440587.5


def local_sidereal_deg(value: datetime, longitude_deg: float) -> float:
    # Time-based GMST approximation is accurate enough for a synthetic exhibit.
    days = julian_day(value) - 2451545.0
    gmst = (280.46061837 + 360.98564736629 * days) % 360.0
    return (gmst + longitude_deg) % 360.0


def altitude_deg(
    ra_deg: float,
    dec_deg: float,
    latitude_deg: float,
    longitude_deg: float,
    value: datetime,
) -> float:
    lst = local_sidereal_deg(value, longitude_deg)
    hour_angle = math.radians((lst - ra_deg + 180.0) % 360.0 - 180.0)
    dec = math.radians(dec_deg)
    lat = math.radians(latitude_deg)
    sine_alt = (
        math.sin(dec) * math.sin(lat)
        + math.cos(dec) * math.cos(lat) * math.cos(hour_angle)
    )
    return math.degrees(math.asin(clamp(sine_alt, -1.0, 1.0)))


def make_body_position(
    *,
    body_id: str,
    period_days: float,
    phase_deg: float,
    dec_amplitude: float,
    dec_bias: float,
    magnitude: float,
    day_offset: int,
) -> dict[str, Any]:
    longitude = (phase_deg + 360.0 * day_offset / period_days) % 360.0
    dec = dec_bias + dec_amplitude * math.sin(
        math.radians(longitude * 1.9 + day_offset * 11.0)
    )
    # A simple equatorial projection keeps the generated table observable and
    # deterministic without pretending to be an ephemeris service.
    return {
        "ra_deg": round(longitude, 6),
        "dec_deg": round(clamp(dec, -75.0, 75.0), 6),
        "magnitude": round(magnitude, 3),
    }
