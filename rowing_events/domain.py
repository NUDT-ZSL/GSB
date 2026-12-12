from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable

from .model import Athlete, AthleteMention
from .textutil import clean_space, int_to_cn, normalize_digits, normalize_key


SEAT_LIKE_RE = re.compile(
    r"(?:左|右)(?:舷)?(?:[0-9]+|[零〇一二两三四五六七八九十百]+)(?:号位?)?"
    r"|(?:[0-9]+|[零〇一二两三四五六七八九十百]+)号位?"
    r"|第(?:[0-9]+|[零〇一二两三四五六七八九十百]+)位"
)


@dataclass
class AliasEntry:
    athlete_id: str | None
    athlete_name: str | None
    seat: str | None
    seat_id: str | None
    alias: str


def _add_alias(index: dict[str, list[AliasEntry]], alias: str, athlete: Athlete, seat_alias: bool = False) -> None:
    alias = clean_space(alias)
    if not alias:
        return
    key = normalize_key(alias)
    if not key:
        return
    # 纯数字或单字不进入自由文本匹配，避免把桨频/时间中的数字当成队员编号。
    if len(key) < 2 and not any(ch.isalpha() for ch in key):
        return
    entry = AliasEntry(
        athlete_id=athlete.athlete_id,
        athlete_name=athlete.name,
        seat=athlete.seat,
        seat_id=athlete.seat_id,
        alias=alias,
    )
    bucket = index.setdefault(key, [])
    marker = (entry.athlete_id, entry.alias)
    if not any((x.athlete_id, x.alias) == marker for x in bucket):
        bucket.append(entry)


def build_alias_index(athletes: Iterable[Athlete]) -> tuple[dict[str, list[AliasEntry]], dict[str, Athlete], dict[str, Athlete]]:
    index: dict[str, list[AliasEntry]] = {}
    by_id: dict[str, Athlete] = {}
    by_name: dict[str, Athlete] = {}
    for athlete in athletes:
        by_id[athlete.athlete_id] = athlete
        by_name[athlete.name] = athlete
        for alias in athlete.aliases:
            _add_alias(index, alias, athlete)
        for alias in athlete.seat_aliases:
            _add_alias(index, alias, athlete, seat_alias=True)
        if athlete.seat:
            _add_alias(index, athlete.seat, athlete, seat_alias=True)
        if athlete.seat_id:
            _add_alias(index, athlete.seat_id, athlete, seat_alias=True)
    return index, by_id, by_name


def resolve_alias(label: str, alias_index: dict[str, list[AliasEntry]]) -> AthleteMention | None:
    label = clean_space(label)
    if not label:
        return None
    entries = alias_index.get(normalize_key(label), [])
    if entries:
        resolved = sorted({(e.athlete_id, e.athlete_name, e.seat, e.seat_id) for e in entries})
        if len(resolved) == 1:
            aid, name, seat, seat_id = resolved[0]
            return AthleteMention(0, 0, label, aid, name, seat, seat_id, matched_alias=entries[0].alias)
    # 记录级提示可能带“三号位/阿海”之外的修饰词，做一次最长包含匹配。
    key = normalize_key(label)
    best = None
    for alias_key, bucket in alias_index.items():
        if alias_key and alias_key in key and (best is None or len(alias_key) > len(best[0])):
            best = (alias_key, bucket)
    if best is not None:
        bucket = best[1]
        resolved = sorted({(e.athlete_id, e.athlete_name, e.seat, e.seat_id) for e in bucket})
        if len(resolved) == 1:
            aid, name, seat, seat_id = resolved[0]
            return AthleteMention(0, 0, label, aid, name, seat, seat_id, matched_alias=best[0])
    return None


def find_unknown_seat_mentions(text: str, alias_index: dict[str, list[AliasEntry]],
                               known_mentions: Iterable[AthleteMention] = ()) -> list[AthleteMention]:
    known_spans = [(m.start, m.end) for m in known_mentions if m.start < m.end]
    out: list[AthleteMention] = []
    for match in SEAT_LIKE_RE.finditer(text):
        if any(a < match.end() and match.start() < b for a, b in known_spans):
            continue
        surface = match.group(0)
        key = normalize_key(surface)
        bucket = alias_index.get(key, [])
        if bucket:
            # 已知但存在多义时，保留为歧义，不猜测。
            resolved = sorted({(e.athlete_id, e.athlete_name, e.seat, e.seat_id) for e in bucket})
            if len(resolved) == 1:
                continue
        out.append(
            AthleteMention(
                start=match.start(),
                end=match.end(),
                surface=surface,
                athlete_id=None,
                athlete_name=None,
                seat=None,
                seat_id=None,
                unknown=True,
                matched_alias="",
            )
        )
    out.sort(key=lambda m: (m.start, -(m.end - m.start)))
    chosen: list[AthleteMention] = []
    for cand in out:
        if any(cand.start < x.end and x.start < cand.end for x in chosen):
            continue
        chosen.append(cand)
    return chosen


def seat_bucket(rate_level: str | None, rate_value: int | None) -> str:
    if rate_level == "drop":
        return "drop"
    if rate_value is None:
        return "unknown"
    if rate_value <= 24:
        return "low"
    if rate_value <= 31:
        return "mid"
    return "high"


def canonical_seat_from_phrase(phrase: str) -> str:
    """仅作展示与比较辅助；绑定始终以名册为准。"""
    text = normalize_digits(clean_space(phrase))
    return text.replace("舷", "")


def generic_seat_variants(seat: str) -> list[str]:
    out = [clean_space(seat)]
    norm = normalize_digits(clean_space(seat)).replace(" ", "")
    out.append(norm)
    m = re.fullmatch(r"(左|右)(\d+)(?:号位?)?", norm)
    if m:
        side, num_s = m.groups()
        num = int(num_s)
        cn = int_to_cn(num)
        out.extend([f"{side}{cn}", f"{side}{num_s}号位", f"{side}{cn}号位"])
    m = re.fullmatch(r"(\d+)(?:号位?)?", norm)
    if m:
        num = int(m.group(1))
        cn = int_to_cn(num)
        out.extend([f"{num}号位", f"{cn}号位", f"第{num}位"])
    return [x for x in dict.fromkeys(out) if x]
