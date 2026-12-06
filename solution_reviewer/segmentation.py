# 按行内公式定界符把解答文本切分为公式区与叙述区。
# 每个区域保留原文起止字符偏移（半开区间 [start, end)），供后续标注定位。
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Region:
    kind: str  # "formula" | "narrative"
    text: str
    start: int
    end: int
    index: int  # 同类区域内的序号，公式区即公式标识 F{index}

    @property
    def ref(self) -> str:
        return f"F{self.index}" if self.kind == "formula" else f"N{self.index}"


@dataclass
class Segmentation:
    source: str
    regions: list[Region] = field(default_factory=list)

    @property
    def formulas(self) -> list[Region]:
        return [r for r in self.regions if r.kind == "formula"]

    @property
    def narratives(self) -> list[Region]:
        return [r for r in self.regions if r.kind == "narrative"]

    def to_dict(self) -> dict[str, Any]:
        return {
            "regions": [
                {"kind": r.kind, "ref": r.ref, "text": r.text, "start": r.start, "end": r.end}
                for r in self.regions
            ]
        }


def segment(text: str, delimiters: list[list[str]] | None = None) -> Segmentation:
    pairs = delimiters or [["$", "$"]]
    open_to_close = {p[0]: p[1] for p in pairs}
    opens = sorted(open_to_close, key=len, reverse=True)
    seg = Segmentation(source=text)
    pos = 0
    formula_idx = 0
    narrative_idx = 0
    length = len(text)
    while pos < length:
        matched = None
        for opener in opens:
            if text.startswith(opener, pos):
                matched = opener
                break
        if matched is None:
            start = pos
            while pos < length and not any(text.startswith(o, pos) for o in opens):
                pos += 1
            chunk = text[start:pos]
            if chunk:
                narrative_idx += 1
                seg.regions.append(Region("narrative", chunk, start, pos, narrative_idx))
            continue
        closer = open_to_close[matched]
        content_start = pos + len(matched)
        close_at = text.find(closer, content_start)
        if close_at < 0:
          # 定界符未闭合：剩余文本整体作为叙述区，交由复核清单记录歧义
            narrative_idx += 1
            seg.regions.append(Region("narrative", text[pos:], pos, length, narrative_idx))
            pos = length
            break
        formula_idx += 1
        seg.regions.append(Region("formula", text[content_start:close_at], content_start, close_at, formula_idx))
        pos = close_at + len(closer)
    return seg
