"""和弦模板与音级集合匹配打分。"""

from __future__ import annotations

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def _interval_category(interval: int) -> str:
    """音级区间 -> 权重类别。"""
    if interval == 0:
        return "root"
    if interval in (3, 4):
        return "third"
    if interval == 7:
        return "fifth"
    return "extension"


CHORD_TEMPLATES = {
    "":     {"intervals": [0, 4, 7],       "suffix": ""},
    "m":    {"intervals": [0, 3, 7],       "suffix": "m"},
    "dim":  {"intervals": [0, 3, 6],       "suffix": "dim"},
    "aug":  {"intervals": [0, 4, 8],       "suffix": "aug"},
    "sus4": {"intervals": [0, 5, 7],       "suffix": "sus4"},
    "7":    {"intervals": [0, 4, 7, 10],   "suffix": "7"},
    "maj7": {"intervals": [0, 4, 7, 11],   "suffix": "maj7"},
    "m7":   {"intervals": [0, 3, 7, 10],   "suffix": "m7"},
    "6":    {"intervals": [0, 4, 7, 9],    "suffix": "6"},
    "m6":   {"intervals": [0, 3, 7, 9],    "suffix": "m6"},
}

NO_CHORD = "N"


def template_pitch_classes(root_pc: int, template_key: str):
    return frozenset((root_pc + i) % 12 for i in CHORD_TEMPLATES[template_key]["intervals"])


def chord_label(root_pc: int, template_key: str) -> str:
    return NOTE_NAMES[root_pc] + CHORD_TEMPLATES[template_key]["suffix"]


class ChordMatcher:
    """按根音、三音、五音及扩展音加权匹配音级集合。"""

    def __init__(self, cfg: dict):
        self.weights = cfg["weights"]
        self.extra_penalty = float(cfg["extra_pc_penalty"])
        self.missing_penalty = float(cfg["missing_pc_penalty"])
        self.bass_root_bonus = float(cfg["bass_root_bonus"])
        self.bass_tone_bonus = float(cfg["bass_chord_tone_bonus"])
        self.alt_margin = float(cfg["alternative_margin"])
        self.entries = []
        for root in range(12):
            for key, tpl in CHORD_TEMPLATES.items():
                pcs = template_pitch_classes(root, key)
                total_w = 0.0
                pc_weight = {}
                for interval in tpl["intervals"]:
                    w = float(self.weights[_interval_category(interval)])
                    pc_weight[(root + interval) % 12] = w
                    total_w += w
                self.entries.append({
                    "root": root,
                    "key": key,
                    "label": chord_label(root, key),
                    "pcs": pcs,
                    "pc_weight": pc_weight,
                    "total_w": total_w + self.bass_root_bonus,
                })

    def score_entry(self, entry, pcs, bass_pc):
        matched = sum(w for pc, w in entry["pc_weight"].items() if pc in pcs)
        missing = entry["total_w"] - self.bass_root_bonus - matched
        extra = len(pcs - entry["pcs"])
        raw = matched - self.missing_penalty * missing - self.extra_penalty * extra
        # 低音声部决定同构和弦（如 C6 与 Am7）的首选标签
        if bass_pc == entry["root"]:
            raw += self.bass_root_bonus
        elif bass_pc in entry["pcs"]:
            raw += self.bass_tone_bonus
        return max(0.0, min(1.0, raw / entry["total_w"]))

    def match(self, pcs, bass_pc):
        """返回 (首选标签, 置信度, 候选替代标签列表, 与次优的间隔)。"""
        if not pcs:
            return NO_CHORD, 0.0, [], 1.0
        scored = [(e["label"], self.score_entry(e, pcs, bass_pc)) for e in self.entries]
        scored.sort(key=lambda item: (-item[1], item[0]))
        best_label, best_score = scored[0]
        second = scored[1][1] if len(scored) > 1 else 0.0
        alternatives = [
            {"label": label, "confidence": round(score, 6)}
            for label, score in scored[1:4]
            if score >= best_score - self.alt_margin and score >= 0.4
        ]
        return best_label, best_score, alternatives, best_score - second
