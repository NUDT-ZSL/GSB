from __future__ import annotations

import os
import struct
from dataclasses import dataclass
from pathlib import Path

from PIL import ImageFont

from .model import Style


class FontResolutionError(RuntimeError):
    pass


_KNOWN_FAMILIES: dict[str, tuple[str, ...]] = {
    "dejavusans": (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/local/share/fonts/DejaVuSans.ttf",
    ),
    "dejavusansmono": (
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/local/share/fonts/DejaVuSansMono.ttf",
    ),
    "ubuntu": (
        "/usr/share/fonts/truetype/ubuntu/UbuntuSans[wdth,wght].ttf",
        "/usr/share/fonts/truetype/ubuntu/Ubuntu[wdth,wght].ttf",
    ),
    "ubuntumono": (
        "/usr/share/fonts/truetype/ubuntu/UbuntuSansMono[wght].ttf",
        "/usr/share/fonts/truetype/ubuntu/UbuntuMono[wght].ttf",
    ),
}


def _normalise_family(family: str) -> str:
    return "".join(character for character in family.lower() if character.isalnum())


def _font_roots() -> tuple[Path, ...]:
    roots = [
        Path("/usr/share/fonts"),
        Path("/usr/local/share/fonts"),
        Path.home() / ".fonts",
        Path.home() / ".local/share/fonts",
    ]
    configured = os.environ.get("BROADCAST_FONT_DIR")
    if configured:
        roots.insert(0, Path(configured))
    return tuple(root for root in roots if root.exists())


def resolve_font_path(style: Style) -> Path:
    if style.font_path:
        candidate = Path(style.font_path).expanduser()
        if candidate.is_file():
            return candidate.resolve()
        raise FontResolutionError(f"font file not found: {style.font_path}")

    family = _normalise_family(style.font_family)
    for candidate in _KNOWN_FAMILIES.get(family, ()):
        path = Path(candidate)
        if path.is_file():
            return path.resolve()

    wanted = "".join(character for character in style.font_family.lower() if character.isalnum())
    for root in _font_roots():
        for path in sorted(root.rglob("*")):
            if path.suffix.lower() not in {".ttf", ".otf"}:
                continue
            stem = "".join(character for character in path.stem.lower() if character.isalnum())
            if wanted and wanted in stem:
                return path.resolve()

    for candidate in _KNOWN_FAMILIES["dejavusans"]:
        path = Path(candidate)
        if path.is_file():
            return path.resolve()
    raise FontResolutionError(
        f"unable to resolve font family {style.font_family!r}; install DejaVu Sans "
        "or set style.font_path"
    )


class TrueTypeCMap:
    """Small cmap reader used only to identify missing glyphs deterministically.

    Pillow does not expose a stable glyph ID lookup.  Reading cmap directly also
    avoids rendering a .notdef box and then guessing whether it was intentional.
    """

    def __init__(self, path: Path):
        self.path = path
        self._ranges: list[tuple[int, int, int]] = []
        self._format4: tuple[bytes, int] | None = None
        self._read(path)

    def _read(self, path: Path) -> None:
        data = path.read_bytes()
        if len(data) < 12:
            raise FontResolutionError(f"invalid TrueType font: {path}")
        sfnt_version = data[:4]
        if sfnt_version == b"ttcf":
            raise FontResolutionError("TrueType collections are not supported")
        table_count = struct.unpack_from(">H", data, 4)[0]
        cmap_offset = cmap_length = None
        for index in range(table_count):
            record = 12 + index * 16
            if record + 16 > len(data):
                break
            tag = data[record : record + 4]
            offset, length = struct.unpack_from(">II", data, record + 8)
            if tag == b"cmap":
                cmap_offset, cmap_length = offset, length
                break
        if cmap_offset is None or cmap_length is None:
            raise FontResolutionError(f"font has no cmap table: {path}")
        if cmap_offset + cmap_length > len(data):
            raise FontResolutionError(f"truncated cmap table: {path}")
        cmap = data[cmap_offset : cmap_offset + cmap_length]
        version, count = struct.unpack_from(">HH", cmap, 0)
        if version != 0:
            raise FontResolutionError(f"unsupported cmap version in {path}")
        records: dict[tuple[int, int], int] = {}
        for index in range(count):
            platform, encoding, offset = struct.unpack_from(">HHI", cmap, 4 + index * 8)
            records[(platform, encoding)] = offset

        selected = None
        for key in ((3, 10), (0, 4), (0, 6), (3, 1), (0, 3), (0, 2), (0, 1), (0, 0)):
            if key in records:
                selected = records[key]
                break
        if selected is None:
            raise FontResolutionError(f"font has no Unicode cmap subtable: {path}")
        if selected + 2 > len(cmap):
            raise FontResolutionError(f"invalid cmap subtable offset: {path}")
        fmt = struct.unpack_from(">H", cmap, selected)[0]
        if fmt == 12:
            self._read_format12(cmap, selected)
        elif fmt == 4:
            self._read_format4(cmap, selected)
        elif fmt == 6:
            self._read_format6(cmap, selected)
        else:
            raise FontResolutionError(f"unsupported cmap format {fmt} in {path}")

    def _read_format12(self, cmap: bytes, offset: int) -> None:
        if offset + 16 > len(cmap):
            return
        _, _, _, _, groups = struct.unpack_from(">HHIII", cmap, offset)
        for index in range(groups):
            position = offset + 16 + index * 12
            if position + 12 > len(cmap):
                break
            start, end, glyph = struct.unpack_from(">III", cmap, position)
            self._ranges.append((start, end, glyph))

    def _read_format4(self, cmap: bytes, offset: int) -> None:
        if offset + 14 > len(cmap):
            return
        length = struct.unpack_from(">H", cmap, offset + 2)[0]
        self._format4 = (cmap[offset : offset + length], offset)
        segment_count_half = struct.unpack_from(">H", cmap, offset + 6)[0]
        segment_count = segment_count_half // 2
        end_position = offset + 14
        start_position = end_position + segment_count_half + 2
        delta_position = start_position + segment_count_half
        range_position = delta_position + segment_count_half
        for index in range(segment_count):
            end_code = struct.unpack_from(">H", cmap, end_position + index * 2)[0]
            start_code = struct.unpack_from(">H", cmap, start_position + index * 2)[0]
            delta = struct.unpack_from(">h", cmap, delta_position + index * 2)[0]
            range_offset = struct.unpack_from(">H", cmap, range_position + index * 2)[0]
            if start_code == 0xFFFF and end_code == 0xFFFF:
                continue
            # A compact range is enough for a "does a glyph exist?" query.  The
            # per-glyph array adjustment is handled in glyph_for.
            self._ranges.append(
                (
                    start_code,
                    min(end_code, 0xFFFF),
                    (delta << 16) | range_offset,
                )
            )

    def _read_format6(self, cmap: bytes, offset: int) -> None:
        if offset + 10 > len(cmap):
            return
        _, _, first, count = struct.unpack_from(">HHHH", cmap, offset)
        glyph_position = offset + 10
        for index in range(count):
            position = glyph_position + index * 2
            if position + 2 > len(cmap):
                break
            glyph = struct.unpack_from(">H", cmap, position)[0]
            self._ranges.append((first + index, first + index, glyph))

    def glyph_for(self, codepoint: int) -> int:
        if self._format4 is not None:
            table, base = self._format4
            if 0 <= codepoint <= 0xFFFF:
                glyph = self._glyph_for_format4(table, base, codepoint)
                if glyph is not None:
                    return glyph
        for start, end, payload in self._ranges:
            if start <= codepoint <= end:
                if self._format4 is not None:
                    # Format-4 ranges are stored as packed delta+offset only as
                    # a fast prefilter; use the authoritative lookup above.
                    continue
                return payload + codepoint - start
        return 0

    @staticmethod
    def _glyph_for_format4(cmap: bytes, offset: int, codepoint: int) -> int | None:
        segment_count = struct.unpack_from(">H", cmap, offset + 6)[0] // 2
        end_position = offset + 14
        start_position = end_position + segment_count * 2 + 2
        delta_position = start_position + segment_count * 2
        range_position = delta_position + segment_count * 2
        for index in range(segment_count):
            end_code = struct.unpack_from(">H", cmap, end_position + index * 2)[0]
            if codepoint > end_code:
                continue
            start_code = struct.unpack_from(">H", cmap, start_position + index * 2)[0]
            if codepoint < start_code:
                return None
            delta = struct.unpack_from(">h", cmap, delta_position + index * 2)[0]
            range_offset = struct.unpack_from(">H", cmap, range_position + index * 2)[0]
            if range_offset == 0:
                return (codepoint + delta) & 0xFFFF
            glyph_position = (
                range_position
                + index * 2
                + range_offset
                + (codepoint - start_code) * 2
            )
            if glyph_position + 2 > len(cmap):
                return 0
            glyph = struct.unpack_from(">H", cmap, glyph_position)[0]
            if glyph == 0:
                return 0
            return (glyph + delta) & 0xFFFF
        return None

    def has_glyph(self, character: str) -> bool:
        return self.glyph_for(ord(character)) != 0


@dataclass
class Face:
    path: Path
    size: int
    font: ImageFont.FreeTypeFont
    cmap: TrueTypeCMap

    @property
    def ascent(self) -> int:
        return int(self.font.getmetrics()[0])

    @property
    def descent(self) -> int:
        return int(self.font.getmetrics()[1])

    def has_glyph(self, character: str) -> bool:
        return self.cmap.has_glyph(character)

    def advance(self, character: str) -> float:
        return max(0.0, float(self.font.getlength(character)))

    def ink_bbox(self, character: str) -> tuple[int, int, int, int] | None:
        bbox = self.font.getbbox(character, anchor="ls")
        if bbox is None:
            return None
        x0, y0, x1, y1 = (int(round(value)) for value in bbox)
        if x0 == x1 or y0 == y1:
            return None
        return x0, y0, x1, y1


class FontBook:
    def __init__(self) -> None:
        self._faces: dict[tuple[str, int], Face] = {}
        self._cmaps: dict[str, TrueTypeCMap] = {}

    def face(self, style: Style) -> Face:
        path = resolve_font_path(style)
        key = (str(path), style.font_size)
        if key not in self._faces:
            font = ImageFont.truetype(str(path), style.font_size)
            cmap = self._cmaps.get(str(path))
            if cmap is None:
                cmap = TrueTypeCMap(path)
                self._cmaps[str(path)] = cmap
            self._faces[key] = Face(path=path, size=style.font_size, font=font, cmap=cmap)
        return self._faces[key]
