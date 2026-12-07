"""手稿转写文本、版本描述、异体字表、规则表与样本的解析。"""

import os

from .errors import FormatError, InputMissing


def read_lines(path):
    if not os.path.isfile(path):
        raise InputMissing(path)
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read().splitlines()


def _iter_records(path, expected_cols):
    for lineno, raw in enumerate(read_lines(path), start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        cols = raw.split("\t")
        if len(cols) != expected_cols:
            raise FormatError(
                path, "line %d expects %d tab-separated columns, got %d"
                % (lineno, expected_cols, len(cols))
            )
        yield lineno, [col.strip() for col in cols]


def parse_manuscript(path):
    """返回 (tokens, markers)。"""
    tokens = []
    markers = []
    current_stage = None
    current_page = None
    stage_order = []
    for lineno, raw in enumerate(read_lines(path), start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("@"):
            parts = stripped[1:].split()
            if len(parts) not in (1, 2):
                raise FormatError(path, "line %d invalid marker %r" % (lineno, stripped))
            current_stage = parts[0]
            current_page = parts[1] if len(parts) == 2 else None
            if not current_stage:
                raise FormatError(path, "line %d empty stage" % lineno)
            if current_stage not in stage_order:
                stage_order.append(current_stage)
            markers.append(
                {"line": lineno, "stage": current_stage, "page": current_page}
            )
            continue
        cols = raw.split("\t")
        if len(cols) != 3:
            raise FormatError(
                path, "line %d expects 3 tab-separated columns, got %d"
                % (lineno, len(cols))
            )
        line_no, form, context_raw = [col.strip() for col in cols]
        if not line_no or not form:
            raise FormatError(path, "line %d empty token id or form" % lineno)
        if current_stage is None:
            raise FormatError(path, "line %d token before any stage marker" % lineno)
        context = [item for item in context_raw.split() if item]
        tokens.append(
            {
                "line_no": line_no,
                "source_lineno": lineno,
                "form": form,
                "context": context,
                "stage": current_stage,
                "page": current_page,
            }
        )
    return tokens, markers


def parse_versions(path):
    entries = []
    seen = set()
    for lineno, cols in _iter_records(path, 5):
        stage, page, slot, entry_id, lemma = cols
        if stage == "stage":
            continue
        for name, value in (
            ("stage", stage), ("page", page), ("slot", slot),
            ("entry_id", entry_id), ("lemma", lemma),
        ):
            if not value:
                raise FormatError(path, "line %d empty %s" % (lineno, name))
        if not slot.isdigit():
            raise FormatError(path, "line %d slot must be integer" % lineno)
        key = (stage, page, slot)
        if key in seen:
            raise FormatError(path, "line %d duplicate slot %s" % (lineno, key))
        seen.add(key)
        entries.append(
            {
                "stage": stage,
                "page": page,
                "slot": int(slot),
                "entry_id": entry_id,
                "lemma": lemma,
                "lineno": lineno,
            }
        )
    if not entries:
        raise FormatError(path, "no version entry")
    return entries


def parse_variants(path):
    table = {}
    for lineno, cols in _iter_records(path, 3):
        variant, canonical, rule_id = cols
        if variant == "variant":
            continue
        if not variant or not canonical or not rule_id:
            raise FormatError(path, "line %d empty variant column" % lineno)
        if variant in table and table[variant][0] != canonical:
            raise FormatError(path, "line %d conflicting variant %s" % (lineno, variant))
        table[variant] = (canonical, rule_id)
    if not table:
        raise FormatError(path, "no variant mapping")
    return table


def parse_rules(path):
    rules = {"prefix": [], "suffix": [], "abbreviation": []}
    for lineno, cols in _iter_records(path, 5):
        rule_id, rule_type, target, expansion, note = cols
        if rule_id == "rule_id":
            continue
        if rule_type not in rules:
            raise FormatError(
                path, "line %d unknown rule type %r" % (lineno, rule_type)
            )
        if not rule_id or not target:
            raise FormatError(path, "line %d empty rule id or target" % lineno)
        if rule_type == "abbreviation" and not expansion:
            raise FormatError(
                path, "line %d abbreviation requires expansion" % lineno
            )
        rules[rule_type].append(
            {"rule_id": rule_id, "target": target, "expansion": expansion, "note": note}
        )
    for rule_type, bucket in rules.items():
        bucket.sort(key=lambda item: (-len(item["target"]), item["target"]))
    if not any(rules.values()):
        raise FormatError(path, "no morphology rule")
    return rules


def parse_samples(path):
    samples = []
    allowed = {"variant", "abbreviation", "affix"}
    for lineno, cols in _iter_records(path, 3):
        form, lemma, category = cols
        if form == "form":
            continue
        if not form or not lemma or category not in allowed:
            raise FormatError(
                path, "line %d invalid sample category %r" % (lineno, category)
            )
        samples.append(
            {"form": form, "lemma": lemma, "category": category, "lineno": lineno}
        )
    if not samples:
        raise FormatError(path, "no sample")
    return samples

