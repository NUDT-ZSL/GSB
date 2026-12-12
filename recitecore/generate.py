"""生成符合输入契约的可复现校本诗词吟诵数据集。

产物目录：
  rules.json / entries.jsonl / standard.jsonl / timeline_truth.jsonl /
  generation_manifest.json / audio/<entry_id>.wav

生成器内置与规则声明一致的真值策略：先用规则引擎在“正确初始标注”上得到独立
标准读音，再按种子设计注入两类扰动——词条库初始标注缺陷（驱动回库修订清单）
与合成录音缺陷（驱动字位不符比对），并渲染真实可分析的 16k PCM。
"""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any, Optional

import numpy as np

from . import __version__
from .audio import write_wav
from .corpus import SEEDS, CITATION_READINGS
from .phonology import Reading, normalize_pinyin
from .rules import evaluate_entry
from .rules_spec import RULES_DECLARATION
from .schema import Entry, CharItem, PolyphoneHint, han_chars
from .synth import RenderToken, synthesize_entry

DATA_DIR = Path(__file__).resolve().parent / "data"

PRESETS = {"small": len(SEEDS), "medium": 400, "full": 2000}


def load_base_table() -> dict[str, list]:
    p = DATA_DIR / "base_pinyin.json"
    return json.loads(p.read_text(encoding="utf-8"))


def _clause_offsets(seed: dict) -> list[int]:
    offsets: list[int] = []
    cur = 0
    for clause in seed["clauses"]:
        offsets.append(cur)
        cur += len(han_chars(clause))
    return offsets


def resolve_annotations(seed: dict) -> dict[int, dict]:
    """把锚点标注解析为全局字位 -> 聚合标注。"""
    offsets = _clause_offsets(seed)
    flat = "".join(seed["clauses"])
    marks: dict[int, dict] = {}

    def bucket(pos: int) -> dict:
        return marks.setdefault(pos, {"rhyme": False, "entering": False,
                                      "neutral_hint": False, "mask": False,
                                      "conflict": False, "poly": None,
                                      "rev": None, "synth": None})

    for ann in seed.get("ann", []):
        kind = ann["k"]
        c = ann.get("c")
        anchor = ann["a"]
        off = int(ann.get("off", 0))
        if c is not None:
            scope = seed["clauses"][c]
            base = offsets[c]
            starts = [m.start() for m in re.finditer(re.escape(anchor), scope)]
            if not starts:
                raise ValueError(f"{seed['eid']}: 锚点 {anchor!r} 不在小句 {c} {scope!r}")
            target_starts = starts if ann.get("all") else starts[:1]
            for st in target_starts:
                pos = base + st + off
                _apply_ann(bucket(pos), kind, ann)
        else:
            starts = [m.start() for m in re.finditer(re.escape(anchor), flat)]
            if not starts:
                raise ValueError(f"{seed['eid']}: 锚点 {anchor!r} 不在全文 {flat!r}")
            target_starts = starts if ann.get("all") else starts[:1]
            for st in target_starts:
                pos = st + off
                _apply_ann(bucket(pos), kind, ann)
    return marks


def _apply_ann(b: dict, kind: str, ann: dict) -> None:
    if kind == "rhyme":
        b["rhyme"] = True
    elif kind == "entering":
        b["entering"] = True
    elif kind == "neutral":
        b["neutral_hint"] = True
    elif kind == "mask":
        b["mask"] = True
    elif kind == "conflict":
        b["conflict"] = True
    elif kind == "poly":
        b["poly"] = ann
    elif kind == "rev":
        b["rev"] = ann
    elif kind == "synth":
        b["synth"] = ann
    elif kind == "sandhi_note":
        pass


def build_rules_for_corpus() -> dict:
    rules = copy.deepcopy(RULES_DECLARATION)
    table = rules["polyphone_context"]
    for seed in SEEDS:
        marks = resolve_annotations(seed)
        chars = han_chars("".join(seed["clauses"]))
        for pos, b in marks.items():
            poly = b["poly"]
            if poly:
                ch = chars[pos]
                ctx = poly["ctx"]
                table[f"{ch}:{ctx}"] = {
                    "pinyin": poly["std"][0], "tone": int(poly["std"][1]),
                    "rule_id": f"polyphone_context:{ch}:{ctx}",
                    "description": f"多音字“{ch}”在语境 {ctx} 中读 {poly['std'][0]}{poly['std'][1]}"}
    return rules


def _duration_for(reading: Reading, rhyme: bool, boundary: Optional[str]) -> float:
    if boundary == "single_char":
        return 1.7
    if reading.neutral or reading.tone == 0:
        d = 0.13
    elif reading.short:
        d = 0.17
    elif reading.tone == 3:
        d = 0.42
    elif reading.tone == 1:
        d = 0.34
    elif reading.tone == 2:
        d = 0.32
    else:
        d = 0.30
    if rhyme:
        d *= 1.28
    return d


def generate_dataset(out_dir: str | Path, entries: int = 40, seed: int = 20261212,
                     preset: str = "custom") -> dict:
    out = Path(out_dir)
    audio_dir = out / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    base_table = load_base_table()
    rules = build_rules_for_corpus()
    (out / "rules.json").write_text(json.dumps(rules, ensure_ascii=False, indent=2), encoding="utf-8")

    n_seeds = len(SEEDS)
    n_entries = max(1, int(entries))
    entry_records: list[dict] = []
    standard_records: list[dict] = []
    truth_lines: list[dict] = []
    total_audio_seconds = 0.0
    phen_counts: dict[str, int] = {}
    conflict_positions = 0
    mismatch_designed = 0
    revision_entries = 0

    for k in range(n_entries):
        seed_spec = SEEDS[k % n_seeds]
        rep = k // n_seeds
        canonical = k < n_seeds
        eid = seed_spec["eid"] if canonical else f"{seed_spec['eid']}-R{rep:03d}"
        rng = np.random.default_rng(seed + k * 7919 + 17)

        clauses = seed_spec["clauses"]
        flat_chars = han_chars("".join(clauses))
        offsets = _clause_offsets(seed_spec)
        clause_ends = [o + len(han_chars(c)) - 1 for o, c in zip(offsets, clauses)]
        marks = resolve_annotations(seed_spec)
        boundary = seed_spec.get("boundary")
        no_pause = boundary in ("no_pause_marker",) or seed_spec["eid"] == "BND-MASK-01"
        pauses = [] if no_pause else list(clause_ends)

        # ---- 构造“正确初始标注”的临时词条并由规则引擎产出独立标准读音 ----
        items: list[CharItem] = []
        poly_hints: list[PolyphoneHint] = []
        rhyme_pos: list[int] = []
        entering_pos: list[int] = []
        neutral_hints: list[int] = []
        phen_map: dict[int, list[str]] = {}
        for i, ch in enumerate(flat_chars):
            b = marks.get(i, {})
            py, tone = base_table.get(ch, [normalize_pinyin(ch), 0])
            item = CharItem(pos=i, char=ch, initial=Reading(py, int(tone)))
            if b.get("poly"):
                p = b["poly"]
                item.context = p["ctx"]
                poly_hints.append(PolyphoneHint(
                    pos=i, char=ch, context=p["ctx"],
                    candidates=[f"{p['std'][0]}{p['std'][1]}", f"{p['def'][0]}{p['def'][1]}"]))
            items.append(item)
            if b.get("rhyme"):
                rhyme_pos.append(i)
            if b.get("entering"):
                entering_pos.append(i)
            if b.get("neutral_hint"):
                neutral_hints.append(i)
        perfect = Entry(entry_id=eid, title=seed_spec["title"], author=seed_spec["author"],
                        text="，".join(clauses) + "。", chars=flat_chars, pauses=pauses,
                        items=items, rhyme_positions=sorted(set(rhyme_pos)),
                        entering_positions=sorted(set(entering_pos)),
                        polyphonic=poly_hints, neutral_hints=sorted(set(neutral_hints)),
                        boundary=boundary)
        expected = evaluate_entry(perfect, rules)
        std_by_pos = {ec.pos: ec for ec in expected}
        for ec in expected:
            for tag in ec.phenomena:
                phen_counts[tag] = phen_counts.get(tag, 0) + 1
            if ec.conflict:
                conflict_positions += 1
            phen_map[ec.pos] = ec.phenomena

        # ---- 交付给词条库的初始标注（在 rev 设计位注入标注缺陷）----
        initial_out: list[dict] = []
        rev_here = False
        for i, ch in enumerate(flat_chars):
            std_rd = std_by_pos[i].expected
            init_rd = std_rd
            b = marks.get(i, {})
            rev = b.get("rev")
            if rev:
                rev_here = True
                if rev.get("d") == "neutral":
                    py, tone = CITATION_READINGS.get(ch, [std_rd.pinyin, 0])
                    init_rd = Reading(py, int(tone))
                elif rev.get("d") == "poly" and b.get("poly"):
                    d = b["poly"]["def"]
                    init_rd = Reading(d[0], int(d[1]))
                else:  # sandhi：退回单字原调
                    py, tone = base_table.get(ch, [ch, 1])
                    init_rd = Reading(py, int(tone))
            initial_out.append({"char": ch, "pinyin": init_rd.pinyin, "tone": init_rd.tone})
        if rev_here:
            revision_entries += 1

        # ---- 录音实际读音（标准 + 合成缺陷；rev 位由错误初始驱动）----
        tokens: list[RenderToken] = []
        truth_readings: dict[int, Reading] = {}
        for i, ch in enumerate(flat_chars):
            std_rd = std_by_pos[i].expected
            b = marks.get(i, {})
            audio_rd = std_rd
            defect = None
            rev = b.get("rev")
            synth = b.get("synth")
            if rev:
                if rev.get("d") == "neutral":
                    py, tone = CITATION_READINGS.get(ch, [std_rd.pinyin, 0])
                    audio_rd = Reading(py, int(tone))
                    defect = "annotation_neutral_full_tone"
                elif rev.get("d") == "poly" and b.get("poly"):
                    d = b["poly"]["def"]
                    audio_rd = Reading(d[0], int(d[1]))
                    defect = "annotation_poly_default"
                else:
                    py, tone = base_table.get(ch, [ch, 1])
                    audio_rd = Reading(py, int(tone))
                    defect = "annotation_sandhi_reverted"
            elif synth:
                dkind = synth.get("d")
                if dkind == "revert_tone":
                    py, tone = base_table.get(ch, [std_rd.pinyin, std_rd.tone])
                    audio_rd = Reading(py, int(tone))
                    defect = "synth_sandhi_reverted"
                elif dkind == "full_neutral":
                    py, tone = CITATION_READINGS.get(ch, [std_rd.pinyin, 1])
                    audio_rd = Reading(py, int(tone))
                    defect = "synth_neutral_full_tone"
                elif dkind == "default_poly":
                    p = synth.get("payload") or (b.get("poly") or {}).get("def")
                    if p:
                        audio_rd = Reading(p[0], int(p[1]))
                        defect = "synth_poly_default"
                elif dkind == "long_entering":
                    audio_rd = Reading(std_rd.pinyin, std_rd.tone, short=False)
                    defect = "synth_entering_long"
            truth_readings[i] = audio_rd
            if audio_rd.key != std_rd.key or audio_rd.short != std_rd.short or \
                    audio_rd.neutral != std_rd.neutral:
                mismatch_designed += 1
            dur = _duration_for(audio_rd, i in rhyme_pos, boundary)
            tokens.append(RenderToken(pos=i, reading=audio_rd, duration=dur,
                                      rhyme=i in rhyme_pos, defect=defect,
                                      masked=bool(b.get("mask"))))

        audio, timeline = synthesize_entry(tokens, set(pauses), boundary, rng,
                                           rate=float(rng.uniform(0.96, 1.05)))
        wav_path = audio_dir / f"{eid}.wav"
        write_wav(wav_path, audio)
        total_audio_seconds += len(audio) / 16000.0

        entry_records.append({
            "entry_id": eid, "title": seed_spec["title"], "author": seed_spec["author"],
            "text": perfect.text, "chars": flat_chars, "pauses": pauses,
            "initial": initial_out,
            "rhyme_positions": rhyme_pos, "entering_positions": entering_pos,
            "polyphonic": [{"pos": h.pos, "char": h.char, "context": h.context,
                           "candidates": h.candidates} for h in poly_hints],
            "neutral_hints": sorted(set(neutral_hints)),
            "boundary": boundary,
            "phenomena": {str(i): tags for i, tags in phen_map.items() if tags},
            "audio": f"audio/{eid}.wav",
        })
        standard_records.append({
            "entry_id": eid,
            "readings": [{"pos": i, **std_by_pos[i].expected.to_dict(),
                          "phenomena": phen_map.get(i, [])} for i in range(len(flat_chars))],
        })
        for tl in timeline:
            pos = tl["pos"]
            truth_lines.append({
                "entry_id": eid, "pos": pos, "char": flat_chars[pos],
                "start": tl["start"], "end": tl["end"],
                "voiced_start": tl["voiced_start"], "voiced_end": tl["voiced_end"],
                "standard": std_by_pos[pos].expected.to_dict(),
                "audio_reading": truth_readings[pos].to_dict(),
                "defect": tl["defect"], "masked": tl["masked"],
            })

    (out / "entries.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in entry_records) + "\n", encoding="utf-8")
    (out / "standard.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in standard_records) + "\n", encoding="utf-8")
    (out / "timeline_truth.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in truth_lines) + "\n", encoding="utf-8")

    manifest = {
        "schema": "yinhe-input/v1", "generator_version": __version__,
        "seed": seed, "preset": preset, "entries": n_entries,
        "distinct_seeds": n_seeds,
        "total_audio_seconds": round(total_audio_seconds, 2),
        "total_audio_hours": round(total_audio_seconds / 3600.0, 3),
        "char_positions": sum(len(r["chars"]) for r in entry_records),
        "phenomena_counts": phen_counts,
        "conflict_positions": conflict_positions,
        "designed_mismatch_positions": mismatch_designed,
        "designed_revision_entries": revision_entries,
        "rules_version": RULES_DECLARATION["version"],
    }
    (out / "generation_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def preset_entries(preset: str) -> int:
    if preset in PRESETS:
        return PRESETS[preset]
    raise ValueError(f"未知 preset {preset}，可选 small/medium/full 或用 --entries")
