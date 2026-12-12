"""变调与轻声判定规则解释引擎。

引擎读取教研组持有的 ``rules.json`` 规则声明，对每个字位收集所有命中的规则，
在出现相互冲突的多个读音时给出冲突标记、涉及规则的来源说明，并按声明的
冲突优先级取唯一一个确定读音。引擎本身不读取独立标准标注，也不接触录音。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from .phonology import Reading, normalize_pinyin, syl_key, syllable_token
from .schema import Entry, CharItem


DEFAULT_NEUTRAL_CHARS = ["子", "的", "了", "着", "过", "吗", "吧", "呢", "啊", "们", "头", "里"]

# 冲突裁决默认优先级（数值越小越优先）。模式化轻声（A不A / V一V）优先于
# 一般的“一/不”连读变调；轻声后缀优先于上声连读；语境多音字表优先于默认。
DEFAULT_PRIORITY: dict[str, int] = {
    "pattern_neutral": 0,
    "neutral": 1,
    "yi_bu": 2,
    "yi_bu_pattern": 0,
    "yi_bu_before_tone": 2,
    "third_tone": 3,
    "polyphone": 4,
    "entering": 5,
    "initial": 9,
}


@dataclass
class RuleHit:
    rule_id: str
    family: str
    description: str
    output: Reading
    priority: int = 5

    def to_dict(self) -> dict:
        return {"rule_id": self.rule_id, "family": self.family,
                "description": self.description, "output": self.output.to_dict(),
                "output_token": self.output.token, "priority": self.priority}


@dataclass
class ExpectedChar:
    pos: int
    char: str
    initial: Reading
    expected: Reading
    source: str                      # initial | sandhi | neutral | context_rule
    rule_ids: list[str] = field(default_factory=list)
    hits: list[RuleHit] = field(default_factory=list)
    conflict: bool = False
    conflict_rules: list[dict] = field(default_factory=list)
    resolution: str = "initial"
    label_changed: bool = False
    phenomena: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "pos": self.pos,
            "char": self.char,
            "initial": self.initial.to_dict(),
            "expected": self.expected.to_dict(),
            "expected_token": self.expected.token,
            "source": self.source,
            "rule_ids": self.rule_ids,
            "rules_applied": [h.to_dict() for h in self.hits],
            "conflict": self.conflict,
            "conflict_rules": self.conflict_rules,
            "resolution": self.resolution,
            "label_changed": self.label_changed,
            "phenomena": self.phenomena,
        }


class RuleBook:
    """对 rules.json 声明的带默认值视图。"""

    def __init__(self, rules: dict[str, Any]):
        self.r = rules or {}
        self.priority = dict(DEFAULT_PRIORITY)
        cr = self.r.get("conflict_resolution", {}) or {}
        for k, v in (cr.get("priority") or {}).items():
            try:
                self.priority[k] = int(v)
            except (TypeError, ValueError):
                pass

    def prio(self, family: str, rule_id: str = "") -> int:
        if rule_id in self.priority:
            return self.priority[rule_id]
        return self.priority.get(family, 6)

    @property
    def yi_bu(self) -> dict:
        return self.r.get("yi_bu", {}) or {}

    @property
    def third(self) -> dict:
        return self.r.get("third_tone_sandhi", {}) or {}

    @property
    def neutral(self) -> dict:
        return self.r.get("neutral_candidates", {}) or {}

    @property
    def polyphone_ctx(self) -> dict:
        return self.r.get("polyphone_context", {}) or {}

    @property
    def entering(self) -> dict:
        return self.r.get("entering_rhyme", {}) or {}

    def neutral_words(self, char: str) -> set[str]:
        ctx = (self.neutral.get("suffix_contexts", {}) or {}).get(char, {}) or {}
        return set(ctx.get("neutral_words", []) or self.neutral.get("neutral_words", {}).get(char, []))

    def neutral_exceptions(self, char: str) -> set[str]:
        ctx = (self.neutral.get("suffix_contexts", {}) or {}).get(char, {}) or {}
        return set(ctx.get("exceptions", []) or self.neutral.get("exceptions", {}).get(char, []))


def _reading_from_decl(node: dict, fallback: Reading) -> Reading:
    if not isinstance(node, dict):
        return fallback
    return Reading(pinyin=normalize_pinyin(node.get("pinyin", fallback.pinyin)),
                   tone=int(node.get("tone", fallback.tone) or 0),
                   neutral=bool(node.get("neutral", False)),
                   short=bool(node.get("short", False)))


def _yi_bu_hits(entry: Entry, book: RuleBook, i: int, item: CharItem,
                context_tone: Optional[dict[int, int]] = None) -> list[RuleHit]:
    ch = item.char
    if ch not in ("一", "不"):
        return []
    section = book.yi_bu
    spec = section.get("yi" if ch == "一" else "bu", {}) or {}
    base_py = normalize_pinyin(spec.get("pinyin", "yi" if ch == "一" else "bu"))
    hits: list[RuleHit] = []
    chars = entry.chars

    # 模式化轻声：V一V / A不A（重叠动词/形容词）
    pattern_id = "yi_in_v_yi_v_neutral" if ch == "一" else "bu_in_a_not_a_neutral"
    is_pattern = i > 0 and i + 1 < entry.n and chars[i - 1] == chars[i + 1]
    if is_pattern and spec.get("a_not_a_neutral", spec.get("v_yi_v_neutral", {})):
        node = spec.get("a_not_a_neutral") or spec.get("v_yi_v_neutral") or {}
        out = _reading_from_decl(node, Reading(base_py, 0, neutral=True))
        if not out.neutral:
            out = Reading(out.pinyin, 0, neutral=True)
        hits.append(RuleHit(pattern_id, "neutral",
                            f"重叠格式“{chars[i-1]}{ch}{chars[i+1]}”中“{ch}”读轻声",
                            out, book.prio("yi_bu_pattern", pattern_id)))

    # 序数“第一/初一”等保留原调
    ordinal = i > 0 and chars[i - 1] in ("第", "初")
    next_item = entry.next_in_clause(i)
    next_pos = i + 1
    if ordinal or next_item is None:
        return hits
    if context_tone is not None and next_pos in context_tone:
        nt = context_tone[next_pos]
    else:
        nt = next_item.initial.tone
    before = spec.get("before_tone", {}) or {}
    node = before.get(str(nt))
    if node is None and nt in (1, 2, 3):
        node = before.get("non_4")
    if isinstance(node, dict):
        out = _reading_from_decl(node, Reading(base_py, 1 if ch == "一" else 4))
        rid = node.get("rule_id", f"{ch}_before_tone_{nt}")
        fam = "yi_bu"
        desc = f"“{ch}”后接{['', '阴平', '阳平', '上声', '去声'][nt] if nt in range(1,5) else '轻声'}字“{next_item.char}”，按变调规则读 {out.token}"
        hits.append(RuleHit(rid, fam, desc, out, book.prio(fam, rid)))
    return hits


def _third_tone_hits(entry: Entry, book: RuleBook) -> dict[int, RuleHit]:
    cfg = book.third
    if cfg and cfg.get("enabled") is False:
        return {}
    out: dict[int, RuleHit] = {}
    policy = cfg.get("max_run_policy", "all_but_last_to_2")
    for a, b in entry_clause_runs(entry):
        run = [p for p in range(a, b) if entry.items[p].initial.tone == 3
               and not entry.items[p].initial.neutral]
        # 仅在连续（中间无其他字）时成组；clause 区间内 tone==3 的位置天然按序，
        # 这里再按相邻性切分。
        groups: list[list[int]] = []
        for p in run:
            if groups and p == groups[-1][-1] + 1:
                groups[-1].append(p)
            else:
                groups.append([p])
        for g in groups:
            if len(g) < 2:
                continue
            if policy == "first_only":
                targets = g[:1]
            else:  # all_but_last_to_2
                targets = g[:-1]
            rid = cfg.get("rule_id", "third_tone_contiguous_sandhi")
            for p in targets:
                item = entry.items[p]
                out[p] = RuleHit(
                    rid, "third_tone",
                    f"上声连读：“{item.char}”与相邻上声字相连，前字变阳平（{item.initial.token}→{item.initial.pinyin}2）",
                    Reading(item.initial.pinyin, 2),
                    book.prio("third_tone", rid))
    return out


def entry_clause_runs(entry: Entry) -> list[tuple[int, int]]:
    from .schema import clause_spans
    return clause_spans(entry.text, entry.chars)


def _neutral_hits(entry: Entry, book: RuleBook) -> dict[int, RuleHit]:
    cfg = book.neutral
    chars_table = set(cfg.get("chars", DEFAULT_NEUTRAL_CHARS))
    out: dict[int, RuleHit] = {}
    n = entry.n
    for i, item in enumerate(entry.items):
        ch = item.char
        if ch not in chars_table:
            continue
        prev_bi = entry.chars[i - 1:i + 1]
        bigram = "".join(prev_bi) if i > 0 else ch
        trigram = "".join(entry.chars[max(0, i - 2):i + 1])
        exceptions = book.neutral_exceptions(ch)
        neutral_words = book.neutral_words(ch)
        is_exception = bigram in exceptions or any(ex and ex in trigram for ex in exceptions if len(ex) >= 2)
        hinted = i in set(entry.neutral_hints) or "neutral_candidate" in item.tags
        fired = False
        reason = ""
        if is_exception:
            continue
        following_bi = "".join(entry.chars[i:i + 2])
        if bigram in neutral_words:
            fired, reason = True, f"轻声候字表词“{bigram}”中“{ch}”为后缀轻声"
        elif ch == "的":
            if following_bi in exceptions or bigram in exceptions:
                continue
            fired, reason = True, "“的”作结构助词读轻声 de"
        elif hinted and ch in ("子", "了", "着", "过", "们", "头", "里", "吗", "吧", "呢", "啊"):
            fired, reason = True, f"词条轻声提示位且命中“{ch}”轻声候字规则"
        elif ch in ("吗", "吧", "呢", "啊") and _at_clause_end(entry, i):
            fired, reason = True, f"句末语气词“{ch}”读轻声"
        elif ch in ("了", "着", "过") and (item.context == "aspect_particle" or bigram in neutral_words):
            fired, reason = True, f"动态助词“{ch}”读轻声"
        elif ch == "们" and i > 0 and entry.chars[i - 1] in ("我", "你", "他", "她", "它", "咱", "孩"):
            fired, reason = True, "复数后缀“们”读轻声"
        if not fired:
            continue
        ctx = (cfg.get("suffix_contexts", {}) or {}).get(ch, {}) or {}
        rid = ctx.get("rule_id", f"neutral_{ch}_suffix")
        py = normalize_pinyin(ctx.get("pinyin", item.initial.pinyin or ch))
        out[i] = RuleHit(rid, "neutral", reason,
                         Reading(py, 0, neutral=True), book.prio("neutral", rid))
    return out


def _at_clause_end(entry: Entry, pos: int) -> bool:
    _, b = entry.clause_of(pos)
    return pos == b - 1


def _context_rule_hits(entry: Entry, book: RuleBook) -> dict[int, RuleHit]:
    out: dict[int, RuleHit] = {}
    table = book.polyphone_ctx
    hints_by_pos = {h.pos: h for h in entry.polyphonic}

    def lookup(char: str, context: str) -> Optional[dict]:
        if not context:
            return None
        node = table.get(f"{char}:{context}")
        if isinstance(node, dict):
            return node
        by_char = table.get(char)
        if isinstance(by_char, dict):
            node = by_char.get(context)
            if isinstance(node, dict):
                return node
        return None

    for i, item in enumerate(entry.items):
        context = item.context or (hints_by_pos[i].context if i in hints_by_pos else "")
        node = lookup(item.char, context)
        if node is None and i in hints_by_pos:
            node = lookup(hints_by_pos[i].char, hints_by_pos[i].context)
        if isinstance(node, dict):
            rid = node.get("rule_id", f"polyphone_context:{item.char}:{context}")
            out[i] = RuleHit(rid, "polyphone",
                             f"多音字“{item.char}”按语境“{context}”取 {node.get('pinyin','')}{node.get('tone','')}",
                             _reading_from_decl(node, item.initial),
                             book.prio("polyphone", rid))
    # 入声韵脚/入声字的短促吟诵规则
    ent_cfg = book.entering
    if ent_cfg and ent_cfg.get("enabled", True):
        readings = ent_cfg.get("char_readings", {}) or {}
        # 入声短促规则只作用于资料明确给出的入声字提示；韵脚拉长是节奏处理，
        # 由合成器按 rhyme_positions 控制，不把普通韵脚误判为入声。
        positions = set(entry.entering_positions)
        for i in positions:
            if i >= entry.n:
                continue
            item = entry.items[i]
            node = readings.get(item.char) or readings.get(str(i))
            base = _reading_from_decl(node if isinstance(node, dict) else {}, item.initial)
            out[i] = RuleHit(
                f"entering_short:{item.char}", "entering",
                f"入声字“{item.char}”按入声提示作短促收束吟诵（{base.token} + short）",
                Reading(base.pinyin, base.tone, short=True, neutral=base.neutral),
                book.prio("entering", f"entering_short:{item.char}"))
    return out


def evaluate_entry(entry: Entry, rules: dict[str, Any]) -> list[ExpectedChar]:
    book = RuleBook(rules)
    third_hits = _third_tone_hits(entry, book)
    neutral_hits = _neutral_hits(entry, book)
    ctx_hits = _context_rule_hits(entry, book)

    def assemble(yi_context_tone: Optional[dict[int, int]]) -> list[ExpectedChar]:
        results: list[ExpectedChar] = []
        for i, item in enumerate(entry.items):
            hits: list[RuleHit] = []
            hits.extend(_yi_bu_hits(entry, book, i, item, yi_context_tone))
            if i in third_hits:
                hits.append(third_hits[i])
            if i in neutral_hits:
                hits.append(neutral_hits[i])
            if i in ctx_hits:
                hits.append(ctx_hits[i])

            distinct: dict[tuple, RuleHit] = {}
            for h in hits:
                distinct.setdefault((h.output.key, h.output.short), h)
            conflict = len(distinct) >= 2

            if hits:
                winner = min(hits, key=lambda h: (h.priority, h.rule_id))
                expected = winner.output
                resolution = winner.rule_id
            else:
                winner = None
                expected = item.initial
                resolution = "initial"

            initial_key = item.initial.key
            label_changed = expected.key != initial_key
            if not hits:
                source = "initial"
            elif winner is not None and winner.family == "neutral":
                source = "neutral" if label_changed or expected.neutral else "initial"
            elif winner is not None and winner.family in ("yi_bu", "third_tone"):
                source = "sandhi" if label_changed else "initial"
            else:
                source = "context_rule" if (label_changed or expected.short) else "initial"

            phen = list(entry.phenomena.get(i, []))
            for h in hits:
                tag = {"yi_bu": "yi_bu", "yi_bu_pattern": "yi_bu", "third_tone": "third_tone",
                       "neutral": "neutral", "polyphone": "polyphone",
                       "entering": "entering"}.get(h.family)
                if tag and tag not in phen:
                    phen.append(tag)

            results.append(ExpectedChar(
                pos=i, char=item.char, initial=item.initial, expected=expected,
                source=source, rule_ids=[h.rule_id for h in hits], hits=hits,
                conflict=conflict,
                conflict_rules=[h.to_dict() for h in hits] if conflict else [],
                resolution=resolution, label_changed=label_changed, phenomena=phen))
        return results

    # 第一遍：用初始标注 tones 得到各字位的规则裁定读音；
    # 第二遍：“一/不”的连读变调以邻字经规则裁定后的声调为语境，
    # 避免邻字多音字标注缺陷污染变调判定。
    preliminary = assemble(None)
    context_tone = {ec.pos: (0 if ec.expected.neutral else int(ec.expected.tone))
                    for ec in preliminary}
    return assemble(context_tone)


def evaluate_dataset(entries: list[Entry], rules: dict[str, Any]) -> dict[str, list[ExpectedChar]]:
    return {e.entry_id: evaluate_entry(e, rules) for e in entries}
