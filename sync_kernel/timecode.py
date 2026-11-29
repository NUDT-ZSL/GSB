"""Frame-rate, drop-frame and timecode conversions.

All conversions are exact rational operations.  Floating point values only
appear at the presentation boundary, where milliseconds are rounded.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import math
import re
from typing import Any


class TimecodeError(ValueError):
    """Raised when a rate marker or timecode label cannot be interpreted."""


@dataclass(frozen=True)
class Rate:
    marker: str
    nominal_fps: int
    actual_fps: Fraction
    drop_frame: bool

    @property
    def frame_duration_ms(self) -> Fraction:
        return Fraction(1000, 1) / self.actual_fps

    @property
    def nominal_frame_ms(self) -> Fraction:
        return Fraction(1000, self.nominal_fps)

    def to_dict(self) -> dict[str, Any]:
        return {
            "marker": self.marker,
            "nominal_fps": self.nominal_fps,
            "actual_fps": _fraction_text(self.actual_fps),
            "frame_duration_ms": round(float(self.frame_duration_ms), 6),
            "drop_frame": self.drop_frame,
        }


@dataclass(frozen=True)
class ParsedTimecode:
    text: str
    rate: Rate
    hours: int
    minutes: int
    seconds: int
    frames: int
    frame_number: int
    elapsed_seconds: Fraction
    encoding: str

    @property
    def elapsed_ms(self) -> Fraction:
        return self.elapsed_seconds * 1000

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "rate": self.rate.marker,
            "encoding": self.encoding,
            "frame_number": self.frame_number,
            "elapsed_seconds": round(float(self.elapsed_seconds), 6),
            "elapsed_ms": round(float(self.elapsed_ms), 3),
        }


_RATE_ALIASES: dict[str, tuple[str, int, Fraction, bool]] = {
    # 24 fps family
    "24": ("24", 24, Fraction(24, 1), False),
    "24fps": ("24", 24, Fraction(24, 1), False),
    "smpte24": ("24", 24, Fraction(24, 1), False),
    "24ndf": ("24ndf", 24, Fraction(24, 1), False),
    "2398": ("23.976ndf", 24, Fraction(24000, 1001), False),
    "23976": ("23.976ndf", 24, Fraction(24000, 1001), False),
    "23.976": ("23.976ndf", 24, Fraction(24000, 1001), False),
    "23.976ndf": ("23.976ndf", 24, Fraction(24000, 1001), False),
    "23.98": ("23.976ndf", 24, Fraction(24000, 1001), False),
    "23.98ndf": ("23.976ndf", 24, Fraction(24000, 1001), False),
    "24000/1001": ("23.976ndf", 24, Fraction(24000, 1001), False),
    "24000/1001ndf": ("23.976ndf", 24, Fraction(24000, 1001), False),
    # 25 fps
    "25": ("25", 25, Fraction(25, 1), False),
    "25fps": ("25", 25, Fraction(25, 1), False),
    "smpte25": ("25", 25, Fraction(25, 1), False),
    "25ndf": ("25", 25, Fraction(25, 1), False),
    # 29.97 family
    "29.97": ("29.97ndf", 30, Fraction(30000, 1001), False),
    "2997": ("29.97ndf", 30, Fraction(30000, 1001), False),
    "29.97ndf": ("29.97ndf", 30, Fraction(30000, 1001), False),
    "2997ndf": ("29.97ndf", 30, Fraction(30000, 1001), False),
    "30000/1001": ("29.97ndf", 30, Fraction(30000, 1001), False),
    "30000/1001ndf": ("29.97ndf", 30, Fraction(30000, 1001), False),
    "29.97df": ("29.97df", 30, Fraction(30000, 1001), True),
    "2997df": ("29.97df", 30, Fraction(30000, 1001), True),
    "30000/1001df": ("29.97df", 30, Fraction(30000, 1001), True),
    "29.97drop": ("29.97df", 30, Fraction(30000, 1001), True),
    "2997drop": ("29.97df", 30, Fraction(30000, 1001), True),
    # 30 fps
    "30": ("30", 30, Fraction(30, 1), False),
    "30fps": ("30", 30, Fraction(30, 1), False),
    "smpte30": ("30", 30, Fraction(30, 1), False),
    "30ndf": ("30ndf", 30, Fraction(30, 1), False),
    # 50 fps
    "50": ("50", 50, Fraction(50, 1), False),
    "50fps": ("50", 50, Fraction(50, 1), False),
    "50ndf": ("50ndf", 50, Fraction(50, 1), False),
    # 59.94 family
    "59.94": ("59.94ndf", 60, Fraction(60000, 1001), False),
    "5994": ("59.94ndf", 60, Fraction(60000, 1001), False),
    "59.94ndf": ("59.94ndf", 60, Fraction(60000, 1001), False),
    "5994ndf": ("59.94ndf", 60, Fraction(60000, 1001), False),
    "60000/1001": ("59.94ndf", 60, Fraction(60000, 1001), False),
    "60000/1001ndf": ("59.94ndf", 60, Fraction(60000, 1001), False),
    "59.94df": ("59.94df", 60, Fraction(60000, 1001), True),
    "5994df": ("59.94df", 60, Fraction(60000, 1001), True),
    "60000/1001df": ("59.94df", 60, Fraction(60000, 1001), True),
    # 60 fps
    "60": ("60", 60, Fraction(60, 1), False),
    "60fps": ("60", 60, Fraction(60, 1), False),
    "60ndf": ("60ndf", 60, Fraction(60, 1), False),
}


def _compact_marker(value: str) -> str:
    compact = value.strip().lower()
    compact = compact.replace("frame", "")
    compact = compact.replace("fps", "fps")
    compact = compact.replace("drop-frame", "df")
    compact = compact.replace("drop_frame", "df")
    compact = compact.replace("drop frame", "df")
    compact = compact.replace("dropframe", "df")
    compact = re.sub(r"[\s_\-()]+", "", compact)
    compact = compact.removeprefix("smpte")
    return compact


def resolve_rate(marker: Any) -> tuple[Rate, list[str]]:
    """Return a normalized rate and human-readable normalization notes."""

    notes: list[str] = []
    if isinstance(marker, dict):
        raw_fps = marker.get("fps", marker.get("nominal_fps"))
        drop = bool(marker.get("drop_frame", False))
        if raw_fps is None:
            raise TimecodeError("frame-rate object has no fps/nominal_fps")
        text = f"{raw_fps}{'df' if drop else 'ndf'}"
        notes.append("frame-rate object converted to marker text")
    else:
        text = str(marker) if marker is not None else ""
    if not text.strip():
        raise TimecodeError("empty frame-rate marker")

    compact = _compact_marker(text)
    # Common verbose vendor spellings after punctuation normalization.
    replacements = {
        "23.976df": "23.976ndf",
        "23.98df": "23.976ndf",
        "23.976drop": "23.976ndf",
    }
    compact = replacements.get(compact, compact)
    entry = _RATE_ALIASES.get(compact)
    if entry is None:
        # Accept a bare decimal followed by DF/NDF with harmless casing or
        # punctuation, but do not guess truly unsupported rates.
        normalized = compact.replace("non-drop", "ndf").replace("nondrop", "ndf")
        entry = _RATE_ALIASES.get(normalized)
        compact = normalized
    if entry is None:
        raise TimecodeError(f"unsupported frame-rate marker: {text!r}")

    canonical, nominal, actual, drop = entry
    rate = Rate(canonical, nominal, actual, drop)
    if compact != canonical:
        notes.append(f"frame-rate marker {text!r} normalized to {canonical!r}")
    if drop:
        notes.append("drop-frame numbering enabled")
    return rate, notes


def resolve_rate_with_encoding(
    marker: Any, encoding: Any = None
) -> tuple[Rate, list[str]]:
    """Resolve a rate marker and an optional explicit timecode encoding."""

    rate, notes = resolve_rate(marker)
    if encoding is None:
        return rate, notes
    encoding_text = str(encoding).strip().lower().replace("-", "_").replace(" ", "_")
    drop_values = {
        "drop",
        "df",
        "drop_frame",
        "dropframe",
        "semicolon",
        ";",
        "smpte_drop",
    }
    non_drop_values = {
        "non_drop",
        "non_drop_frame",
        "nondrop",
        "ndf",
        "colon",
        ":",
        "smpte_non_drop",
    }
    if encoding_text in drop_values:
        if rate.actual_fps not in {Fraction(30000, 1001), Fraction(60000, 1001)}:
            raise TimecodeError(
                f"drop-frame encoding is invalid for rate {rate.marker}"
            )
        target = "29.97df" if rate.nominal_fps == 30 else "59.94df"
        resolved, resolve_notes = resolve_rate(target)
        notes.extend(resolve_notes)
        if not rate.drop_frame:
            notes.append(
                f"explicit encoding {encoding!r} converted {rate.marker} "
                f"to {resolved.marker}"
            )
        return resolved, notes
    if encoding_text in non_drop_values:
        if rate.drop_frame:
            target = "29.97ndf" if rate.nominal_fps == 30 else "59.94ndf"
            resolved, resolve_notes = resolve_rate(target)
            notes.extend(resolve_notes)
            notes.append(
                f"explicit encoding {encoding!r} converted {rate.marker} "
                f"to {resolved.marker}"
            )
            return resolved, notes
        return rate, notes
    raise TimecodeError(f"unsupported timecode encoding: {encoding!r}")


_TC_RE = re.compile(r"^(\d{1,2}):(\d{2}):(\d{2})([:;.])(\d{2,3})$")


def _split_timecode(text: str) -> tuple[int, int, int, int, str]:
    if not isinstance(text, str):
        raise TimecodeError("timecode must be a string")
    match = _TC_RE.match(text.strip())
    if not match:
        raise TimecodeError(f"invalid timecode label: {text!r}")
    hours, minutes, seconds, separator, frames_text = match.groups()
    frames = int(frames_text)
    return int(hours), int(minutes), int(seconds), frames, separator


def parse_timecode(text: str, rate: Rate, encoding: str | None = None) -> ParsedTimecode:
    """Parse a timecode label into an elapsed-time value.

    A semicolon is the canonical drop-frame separator.  For drop-frame rates a
    colon is accepted as an explicitly tagged non-drop label only when the
    resulting label does not fall in a dropped-number gap.  This catches real
    vendor format mismatches without breaking consoles that emit colon labels.
    """

    hours, minutes, seconds, frames, separator = _split_timecode(text)
    if hours > 23 or minutes > 59 or seconds > 59:
        raise TimecodeError(f"timecode field out of range: {text!r}")
    if frames >= rate.nominal_fps:
        raise TimecodeError(
            f"frame field {frames} exceeds nominal rate {rate.nominal_fps}: {text!r}"
        )

    nominal_total = (
        ((hours * 60 + minutes) * 60 + seconds) * rate.nominal_fps + frames
    )
    encoding_key = encoding.strip().lower() if isinstance(encoding, str) else None
    explicit_drop = encoding_key in {"drop_frame", "drop", "df", "semicolon", ";"}
    explicit_non_drop = encoding_key in {
        "non_drop",
        "non_drop_frame",
        "ndf",
        "colon",
        ":",
    }
    is_drop_label = separator == ";" or explicit_drop
    if explicit_drop and not rate.drop_frame:
        raise TimecodeError(
            f"drop-frame encoding used with non-drop rate {rate.marker}: {text!r}"
        )
    if is_drop_label and not rate.drop_frame:
        raise TimecodeError(
            f"drop-frame separator used with non-drop rate {rate.marker}: {text!r}"
        )
    if rate.drop_frame and not is_drop_label and not explicit_non_drop:
        # Treat a colon as a legacy non-drop encoding, but only if the frame
        # number is representable (i.e. not one of the skipped labels).
        drop = _drop_count(rate)
        total_minutes = hours * 60 + minutes
        dropped = drop * (total_minutes - total_minutes // 10)
        frame_number = nominal_total - dropped
        if _label_for_frame_number(frame_number, rate) != (
            hours,
            minutes,
            seconds,
            frames,
        ):
            raise TimecodeError(
                f"non-drop encoding used for a dropped frame label: {text!r}"
            )
        encoding = "non_drop_legacy"
    elif rate.drop_frame and not explicit_non_drop:
        drop = _drop_count(rate)
        total_minutes = hours * 60 + minutes
        if minutes % 10 != 0 and seconds == 0 and frames < drop:
            raise TimecodeError(f"timecode label names a dropped frame: {text!r}")
        dropped = drop * (total_minutes - total_minutes // 10)
        frame_number = nominal_total - dropped
        encoding = "drop_frame"
    else:
        frame_number = nominal_total
        encoding = "non_drop"
    if frame_number < 0:
        raise TimecodeError(f"timecode precedes zero: {text!r}")

    elapsed = Fraction(frame_number, 1) / rate.actual_fps
    return ParsedTimecode(
        text=text.strip(),
        rate=rate,
        hours=hours,
        minutes=minutes,
        seconds=seconds,
        frames=frames,
        frame_number=frame_number,
        elapsed_seconds=elapsed,
        encoding=encoding,
    )


def parse_timecode_value(
    value: Any, rate: Rate, encoding: str | None = None
) -> ParsedTimecode:
    """Parse a label, integer frame number, or object carrying either."""

    if isinstance(value, dict):
        frame_value = value.get("frame_number", value.get("frames"))
        if frame_value is not None:
            value = frame_value
        else:
            value = value.get("value", value.get("timecode"))
    if isinstance(value, int) and not isinstance(value, bool):
        if value < 0:
            raise TimecodeError("negative frame number")
        return timecode_from_seconds(Fraction(value) / rate.actual_fps, rate)
    if isinstance(value, str) and value.strip().isdigit():
        frame_number = int(value.strip())
        return timecode_from_seconds(Fraction(frame_number) / rate.actual_fps, rate)
    return parse_timecode(str(value), rate, encoding=encoding)


def _drop_count(rate: Rate) -> int:
    if not rate.drop_frame:
        return 0
    if rate.nominal_fps == 30:
        return 2
    if rate.nominal_fps == 60:
        return 4
    raise TimecodeError(f"drop-frame unsupported at {rate.marker}")


def _frame_number_for_label(
    hours: int, minutes: int, seconds: int, frames: int, rate: Rate
) -> int:
    nominal_total = (
        ((hours * 60 + minutes) * 60 + seconds) * rate.nominal_fps + frames
    )
    if rate.drop_frame:
        total_minutes = hours * 60 + minutes
        nominal_total -= _drop_count(rate) * (total_minutes - total_minutes // 10)
    return nominal_total


def _label_for_frame_number(
    frame_number: int, rate: Rate
) -> tuple[int, int, int, int]:
    """Map an actual frame count back to a possibly drop-frame label."""

    if frame_number < 0:
        raise TimecodeError("negative frame number")
    label_frames = frame_number
    if rate.drop_frame:
        drop = _drop_count(rate)
        frames_per_ten_minutes = rate.nominal_fps * 600 - drop * 9
        frames_per_minute = rate.nominal_fps * 60 - drop
        ten_minute_blocks, remainder = divmod(frame_number, frames_per_ten_minutes)
        if remainder < drop:
            skipped = drop * 9 * ten_minute_blocks
        else:
            skipped = (
                drop * 9 * ten_minute_blocks
                + drop * ((remainder - drop) // frames_per_minute)
            )
        label_frames += skipped
    nominal = rate.nominal_fps
    frames = label_frames % nominal
    total_seconds = label_frames // nominal
    seconds = total_seconds % 60
    total_minutes = total_seconds // 60
    minutes = total_minutes % 60
    hours = total_minutes // 60
    if hours > 23:
        raise TimecodeError("elapsed time exceeds 24-hour timecode range")
    return hours, minutes, seconds, frames


def timecode_from_seconds(
    elapsed_seconds: Fraction | int | float, rate: Rate
) -> ParsedTimecode:
    """Create the nearest frame label for an elapsed duration."""

    if isinstance(elapsed_seconds, float):
        seconds_fraction = Fraction(str(elapsed_seconds))
    else:
        seconds_fraction = Fraction(elapsed_seconds)
    if seconds_fraction < 0:
        raise TimecodeError("negative elapsed time")
    frame_number = math.floor(seconds_fraction * rate.actual_fps)
    hours, minutes, seconds, frames = _label_for_frame_number(frame_number, rate)
    separator = ";" if rate.drop_frame else ":"
    text = (
        f"{hours:02d}:{minutes:02d}:{seconds:02d}{separator}{frames:02d}"
    )
    return parse_timecode(text, rate)


def seconds_to_ms(value: Fraction | int | float, digits: int = 3) -> float:
    return round(float(Fraction(value) * 1000), digits)


def ms_to_seconds(value: Fraction | int | float) -> Fraction:
    return Fraction(value) / 1000


def _fraction_text(value: Fraction) -> str:
    if value.denominator == 1:
        return str(value.numerator)
    return f"{value.numerator}/{value.denominator}"


def rate_from_dict(data: dict[str, Any]) -> Rate:
    marker = data.get("marker")
    if marker is None:
        raise TimecodeError("rate object has no marker")
    rate, _ = resolve_rate(marker)
    return rate
