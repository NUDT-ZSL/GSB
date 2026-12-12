"""词条集与规则声明的数据模型、加载与目录自动发现。

输入契约（版本 yinhe-input/v1，生成器与核算内核共同遵守）：

<input-dir>/
  entries.jsonl        每行一个词条（也支持 entries.json 数组）
  rules.json           变调与轻声判定规则声明
  standard.jsonl       词条库独立标准读音标注（核算/验收用；run 不依赖它出期望）
  timeline_truth.jsonl 生成器留下的字位时间轴与录音真值（仅 check 使用）
  generation_manifest.json
  audio/<entry_id>.wav 单声道 16 kHz 整数 PCM（也支持 audio/<id>/<id>.wav 或
                        直接放在 audio/ 下以 <id>.wav / <id>.wav 命名）

词条字段：
  entry_id, title, author, text（含标点）,
  chars: [汉字,...]（按字切分正文，仅汉字；缺省时由 text 抽取）,
  pauses: [在第 i 个汉字之后停顿的字位序号,...]（0-based，可缺省=无停顿标记）,
  initial: [{"char","pinyin","tone"} | "xiao3", ...] 与 chars 对齐的初始标注,
  rhyme_positions: [字位序号,...], entering_positions: [字位序号,...],
  polyphonic: [{"pos":i,"char":..,"context":..,"candidates":[...]}, ...],
  neutral_hints: [字位序号,...]（可选，词条库提示的轻声候字位置）,
  boundary: "single_char" | "all_monosyllabic" | "no_pause_marker" | None,
  phenomena: {pos: ["yi_bu", ...]}（可选，生成器/资料方标注的现象子集）。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from .phonology import Reading, parse_syllable, normalize_pinyin

HAN_RE = re.compile(r"[\u4e00-\u9fff]")


def han_chars(text: str) -> list[str]:
    return HAN_RE.findall(text or "")


def clause_spans(text: str, chars: Optional[list[str]] = None) -> list[tuple[int, int]]:
    """按标点切分小句，返回每个小句覆盖的汉字字位区间 [start,end)。"""
    chars = chars if chars is not None else han_chars(text)
    spans: list[tuple[int, int]] = []
    idx = 0
    # 用标点遍历原文，统计其间汉字数
    buf = 0
    for ch in text or "":
        if HAN_RE.match(ch):
            buf += 1
        elif ch in "，。！？；：、,…—,.!?;:":
            if buf:
                spans.append((idx, idx + buf))
                idx += buf
                buf = 0
    if buf:
        spans.append((idx, idx + buf))
    if not spans and chars:
        spans.append((0, len(chars)))
    return spans


def _as_reading(item: Any, char: str) -> Reading:
    if isinstance(item, str):
        pinyin, tone = parse_syllable(item)
        return Reading(pinyin=pinyin or normalize_pinyin(char), tone=tone)
    if isinstance(item, dict):
        pinyin = item.get("pinyin", "")
        tone = item.get("tone", item.get("tone_mark", 0))
        if isinstance(tone, str):
            _, tone = parse_syllable(pinyin or tone)
        return Reading(pinyin=normalize_pinyin(pinyin) or normalize_pinyin(char),
                       tone=int(tone or 0),
                       short=bool(item.get("short", False)),
                       neutral=bool(item.get("neutral", False)) or int(tone or 0) == 0)
    return Reading(normalize_pinyin(char), 0)


@dataclass
class CharItem:
    pos: int
    char: str
    initial: Reading
    role: Optional[str] = None
    context: Optional[str] = None
    tags: list[str] = field(default_factory=list)


@dataclass
class PolyphoneHint:
    pos: int
    char: str
    context: str = ""
    candidates: list[str] = field(default_factory=list)


@dataclass
class Entry:
    entry_id: str
    title: str = ""
    author: str = ""
    text: str = ""
    chars: list[str] = field(default_factory=list)
    pauses: list[int] = field(default_factory=list)
    items: list[CharItem] = field(default_factory=list)
    rhyme_positions: list[int] = field(default_factory=list)
    entering_positions: list[int] = field(default_factory=list)
    polyphonic: list[PolyphoneHint] = field(default_factory=list)
    neutral_hints: list[int] = field(default_factory=list)
    boundary: Optional[str] = None
    phenomena: dict[int, list[str]] = field(default_factory=dict)
    audio_path: Optional[str] = None
    source_file: Optional[str] = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def n(self) -> int:
        return len(self.items)

    def clause_of(self, pos: int) -> tuple[int, int]:
        for a, b in clause_spans(self.text, self.chars):
            if a <= pos < b:
                return a, b
        return 0, self.n

    def next_in_clause(self, pos: int) -> Optional[CharItem]:
        a, b = self.clause_of(pos)
        j = pos + 1
        if j < b and j < self.n:
            return self.items[j]
        return None

    def prev_in_clause(self, pos: int) -> Optional[CharItem]:
        a, _ = self.clause_of(pos)
        j = pos - 1
        if j >= a:
            return self.items[j]
        return None


def _read_json_or_jsonl(path: Path) -> list[dict]:
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    obj = json.loads(text)
    if isinstance(obj, list):
        return obj
    for key in ("entries", "items", "records", "data"):
        if isinstance(obj.get(key), list):
            return obj[key]
    return [obj]


def find_audio(audio_dir: Path, entry_id: str) -> Optional[Path]:
    candidates = [
        audio_dir / f"{entry_id}.wav",
        audio_dir / entry_id / f"{entry_id}.wav",
        audio_dir / f"{entry_id}.WAV",
        audio_dir / f"{entry_id}.flac",
    ]
    for c in candidates:
        if c.is_file():
            return c
    if audio_dir.is_dir():
        for p in audio_dir.rglob("*.wav"):
            if p.stem == entry_id or p.parent.name == entry_id:
                return p
    return None


def parse_entry(obj: dict, input_dir: Path) -> Entry:
    entry_id = str(obj.get("entry_id") or obj.get("id") or obj.get("编号") or "")
    text = str(obj.get("text") or obj.get("正文") or "")
    chars = list(obj.get("chars") or obj.get("hanzi") or han_chars(text))
    initial_raw = obj.get("initial") or obj.get("annotations") or obj.get("initial_annotations") or []
    items: list[CharItem] = []
    for i, ch in enumerate(chars):
        raw = initial_raw[i] if i < len(initial_raw) else {"char": ch, "pinyin": ch}
        if isinstance(raw, dict):
            if not raw.get("char"):
                raw = {**raw, "char": ch}
        reading = _as_reading(raw, ch)
        role = raw.get("role") if isinstance(raw, dict) else None
        context = raw.get("context") if isinstance(raw, dict) else None
        tags = list(raw.get("tags", [])) if isinstance(raw, dict) else []
        items.append(CharItem(pos=i, char=ch, initial=reading, role=role,
                              context=context, tags=tags))

    def pos_list(key: str) -> list[int]:
        val = obj.get(key, []) or []
        out = []
        for x in val:
            if isinstance(x, int):
                out.append(x)
            elif isinstance(x, dict) and "pos" in x:
                out.append(int(x["pos"]))
            elif isinstance(x, str) and x.isdigit():
                out.append(int(x))
        return out

    poly = []
    for h in obj.get("polyphonic", []) or obj.get("polyphone_list", []) or []:
        if isinstance(h, dict):
            poly.append(PolyphoneHint(
                pos=int(h.get("pos", -1)), char=str(h.get("char", "")),
                context=str(h.get("context", "")),
                candidates=list(h.get("candidates", []) or [])))
        elif isinstance(h, (list, tuple)) and len(h) >= 2:
            poly.append(PolyphoneHint(pos=int(h[0]), char=str(h[1])))

    phen = {}
    for k, v in (obj.get("phenomena") or {}).items():
        try:
            phen[int(k)] = list(v)
        except (TypeError, ValueError):
            continue

    audio_rel = obj.get("audio") or obj.get("audio_path")
    audio_path = None
    if audio_rel:
        ap = Path(audio_rel)
        audio_path = str(ap if ap.is_absolute() else input_dir / ap)
    else:
        found = find_audio(input_dir / "audio", entry_id)
        if found is None:
            found = find_audio(input_dir, entry_id)
        if found is not None:
            audio_path = str(found)

    return Entry(
        entry_id=entry_id,
        title=str(obj.get("title") or obj.get("题目") or ""),
        author=str(obj.get("author") or obj.get("作者") or ""),
        text=text, chars=chars,
        pauses=pos_list("pauses") + [int(x) for x in obj.get("pause_positions", []) or []],
        items=items,
        rhyme_positions=pos_list("rhyme_positions") or pos_list("rhyme"),
        entering_positions=pos_list("entering_positions") or pos_list("entering"),
        polyphonic=poly,
        neutral_hints=pos_list("neutral_hints"),
        boundary=obj.get("boundary"),
        phenomena=phen,
        audio_path=audio_path,
        source_file=obj.get("_source_file"),
        extra={k: v for k, v in obj.items() if k not in {
            "entry_id", "id", "text", "chars", "initial", "pauses",
            "rhyme_positions", "rhyme", "entering_positions", "entering",
            "polyphonic", "polyphone_list", "neutral_hints", "boundary",
            "phenomena", "audio", "audio_path", "title", "author"}},
    )


def discover_input_dir(start: Path | str | None = None) -> Path:
    """在显式目录、当前目录或常见子目录中发现包含 entries 与 rules 的输入目录。"""
    candidates: list[Path] = []
    if start:
        p = Path(start)
        candidates.append(p)
    cwd = Path.cwd()
    candidates.extend([cwd, cwd / "input", cwd / "data", cwd / "dataset"])
    for d in candidates:
        if d.is_dir() and _has_contract(d):
            return d.resolve()
    # 宽松：只要求 entries 文件
    for d in candidates:
        if d.is_dir() and (list(d.glob("entries.jsonl")) or list(d.glob("entries.json"))):
            return d.resolve()
    raise FileNotFoundError(
        "未找到输入目录：需要 entries.jsonl/entries.json 与 rules.json；"
        "可用 `python3 main.py generate --out <dir>` 先生成一套可复现资料。")


def _has_contract(d: Path) -> bool:
    has_entries = (d / "entries.jsonl").is_file() or (d / "entries.json").is_file()
    has_rules = (d / "rules.json").is_file()
    return has_entries and has_rules


def load_rules(input_dir: Path | str) -> dict[str, Any]:
    p = Path(input_dir) / "rules.json"
    return json.loads(p.read_text(encoding="utf-8"))


def load_entries(input_dir: Path | str) -> list[Entry]:
    d = Path(input_dir)
    entries_path = d / "entries.jsonl"
    if not entries_path.is_file():
        entries_path = d / "entries.json"
    raw = _read_json_or_jsonl(entries_path)
    entries = [parse_entry(o, d) for o in raw]
    entries = [e for e in entries if e.entry_id and e.n > 0]
    return entries


def load_standard(input_dir: Path | str) -> dict[tuple[str, int], Reading]:
    """加载独立标准读音标注，返回 {(entry_id,pos): Reading}。"""
    d = Path(input_dir)
    p = d / "standard.jsonl"
    if not p.is_file():
        p = d / "standard.json"
    if not p.is_file():
        return {}
    out: dict[tuple[str, int], Reading] = {}
    for o in _read_json_or_jsonl(p):
        eid = str(o.get("entry_id") or o.get("id") or "")
        rows = o.get("readings") or o.get("chars") or o.get("standard") or []
        if isinstance(rows, dict):
            rows = [{"pos": int(k), **(v if isinstance(v, dict) else {"pinyin": v})}
                    for k, v in rows.items()]
        for r in rows:
            pos = int(r.get("pos", r.get("index", -1)))
            if pos < 0:
                continue
            if isinstance(r, str):
                rd = Reading(*parse_syllable(r))  # type: ignore[misc]
            else:
                tone = r.get("tone", 0)
                if isinstance(tone, str):
                    _, tone = parse_syllable(r.get("pinyin", "") or tone)
                rd = Reading(pinyin=normalize_pinyin(r.get("pinyin", "")),
                             tone=int(tone or 0),
                             neutral=bool(r.get("neutral", False)) or int(tone or 0) == 0,
                             short=bool(r.get("short", False)))
            out[(eid, pos)] = rd
    return out


def load_truth_timeline(input_dir: Path | str) -> dict[tuple[str, int], dict]:
    """加载生成器保存的时间轴与录音真值（仅验收复算使用）。"""
    d = Path(input_dir)
    p = d / "timeline_truth.jsonl"
    if not p.is_file():
        return {}
    out: dict[tuple[str, int], dict] = {}
    for line in p.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        o = json.loads(line)
        out[(str(o["entry_id"]), int(o["pos"]))] = o
    return out


def load_manifest(input_dir: Path | str) -> dict:
    p = Path(input_dir) / "generation_manifest.json"
    if p.is_file():
        return json.loads(p.read_text(encoding="utf-8"))
    return {}
