"""Controlled pronunciation dictionary for the legal-aid batch.

The dictionary uses a compact pinyin-derived phone inventory.  Every word is a
sequence of syllables; each syllable is ``(initial, final, tone)`` where the
initial may be the empty string for zero-initial syllables.  The same
dictionary is used by the sample constructor (to expand target text into the
phoneme sequence that is synthesized) and by the aligner (to expand the
transcript draft into the forced-alignment target sequence).

The symbol ``v`` denotes the ü vowel (as in ``律 lü``).
"""

from __future__ import annotations

from dataclasses import dataclass

# Phone inventory that has an acoustic template in ``phoneme_model``.
INITIALS = (
    "b", "p", "m", "f",
    "d", "t", "n", "l",
    "g", "k", "h",
    "j", "q", "x",
    "zh", "ch", "sh", "r",
    "z", "c", "s",
    "y", "w",
)

FINALS = (
    "a", "o", "e", "i", "u", "v", "er",
    "ai", "ei", "ui", "ao", "ou", "iu",
    "ie", "ve", "ia", "ua", "uo", "iao", "uai",
    "an", "en", "in", "un", "vn",
    "ian", "uan", "van",
    "ang", "eng", "ing", "ong",
    "iang", "uang", "ueng", "iong",
)

# Silence / pause symbols used by the aligner graph (not part of text expansion).
SILENCE_PHONES = ("sil", "pau", "ins")

PHONE_INVENTORY = INITIALS + FINALS


@dataclass(frozen=True)
class Syllable:
    initial: str
    final: str
    tone: int

    @property
    def phones(self) -> tuple[str, ...]:
        return (self.initial, self.final) if self.initial else (self.final,)


# word -> syllables.  Tone 0 marks a neutral (unstressed) syllable.
RAW_WORDS: dict[str, list[tuple[str, str, int]]] = {
    # ---- enrollment phrase words ----
    "本人": [("b", "en", 3), ("r", "en", 2)],
    "申请": [("sh", "en", 1), ("q", "ing", 3)],
    "法律": [("f", "a", 3), ("l", "v", 4)],
    "援助": [("y", "van", 2), ("zh", "u", 4)],
    "今天": [("j", "in", 1), ("t", "ian", 1)],
    "咨询": [("z", "i", 1), ("x", "un", 2)],
    "劳动": [("l", "ao", 2), ("d", "ong", 4)],
    "合同": [("h", "e", 2), ("t", "ong", 2)],
    "纠纷": [("j", "iu", 1), ("f", "en", 1)],
    # ---- sentence A ----
    "我": [("w", "o", 3)],
    "想": [("x", "iang", 3)],
    "一下": [("y", "i", 1), ("x", "ia", 4)],
    # ---- sentence B ----
    "借条": [("j", "ie", 4), ("t", "iao", 2)],
    "上": [("sh", "ang", 4)],
    "没有": [("m", "ei", 2), ("y", "ou", 3)],
    "约定": [("y", "ve", 1), ("d", "ing", 4)],
    "还款": [("h", "uan", 2), ("k", "uan", 3)],
    "日期": [("r", "i", 4), ("q", "i", 1)],
    # ---- sentence C ----
    "农民工": [("n", "ong", 2), ("m", "in", 2), ("g", "ong", 1)],
    "工伤": [("g", "ong", 1), ("sh", "ang", 1)],
    "赔偿": [("p", "ei", 2), ("ch", "ang", 2)],
    "需要": [("x", "v", 1), ("y", "ao", 4)],
    "鉴定": [("j", "ian", 4), ("d", "ing", 4)],
    # ---- sentence D ----
    "邻里": [("l", "in", 2), ("l", "i", 3)],
    "噪音": [("z", "ao", 4), ("y", "in", 1)],
    "扰民": [("r", "ao", 3), ("m", "in", 2)],
    "可以": [("k", "e", 3), ("y", "i", 3)],
    "报警": [("b", "ao", 4), ("j", "ing", 3)],
    "处理": [("ch", "u", 3), ("l", "i", 3)],
    # ---- sentence E ----
    "离婚": [("l", "i", 2), ("h", "un", 1)],
    "后": [("h", "ou", 4)],
    "孩子": [("h", "ai", 2), ("z", "i", 0)],
    "抚养": [("f", "u", 3), ("y", "ang", 3)],
    "费用": [("f", "ei", 4), ("y", "ong", 4)],
    "怎么": [("z", "en", 3), ("m", "e", 0)],
    "承担": [("ch", "eng", 2), ("d", "an", 1)],
    # ---- sentence F ----
    "物业": [("w", "u", 4), ("y", "ie", 4)],
    "维修": [("w", "ei", 2), ("x", "iu", 1)],
    "基金": [("j", "i", 1), ("j", "in", 1)],
    "应当": [("y", "ing", 1), ("d", "ang", 1)],
    "由": [("y", "ou", 2)],
    "业主": [("y", "ie", 4), ("zh", "u", 3)],
    "共同": [("g", "ong", 4), ("t", "ong", 2)],
    "决定": [("j", "ve", 2), ("d", "ing", 4)],
    # ---- sentence G ----
    "交通": [("j", "iao", 1), ("t", "ong", 1)],
    "事故": [("sh", "i", 4), ("g", "u", 4)],
    "受伤": [("sh", "ou", 4), ("sh", "ang", 1)],
    "要求": [("y", "ao", 1), ("q", "iu", 2)],
    "医疗": [("y", "i", 1), ("l", "iao", 2)],
    "费": [("f", "ei", 4)],
    # ---- sentence H ----
    "房东": [("f", "ang", 2), ("d", "ong", 1)],
    "不": [("b", "u", 4)],
    "退": [("t", "ui", 4)],
    "押金": [("y", "ia", 1), ("j", "in", 1)],
    "我们": [("w", "o", 3), ("m", "e", 0)],
    "准备": [("zh", "un", 3), ("b", "ei", 4)],
    "起诉": [("q", "i", 3), ("s", "u", 4)],
    "他": [("t", "a", 1)],
    # ---- sentence I ----
    "员工": [("y", "van", 2), ("g", "ong", 1)],
    "被": [("b", "ei", 4)],
    "拖欠": [("t", "uo", 1), ("q", "ian", 4)],
    "工资": [("g", "ong", 1), ("z", "i", 1)],
    "仲裁": [("zh", "ong", 4), ("c", "ai", 2)],
    # ---- sentence J ----
    "老人": [("l", "ao", 3), ("r", "en", 2)],
    "赡养": [("sh", "an", 4), ("y", "ang", 3)],
    "社区": [("sh", "e", 4), ("q", "v", 1)],
    "调解": [("t", "iao", 2), ("j", "ie", 3)],
    "委员会": [("w", "ei", 3), ("y", "van", 2), ("h", "ui", 4)],
}

DICTIONARY: dict[str, list[Syllable]] = {
    word: [Syllable(initial=ini, final=fin, tone=tone) for ini, fin, tone in syls]
    for word, syls in RAW_WORDS.items()
}

# Canonical consultation sentences used by the fixed batch.  Every word is in
# the dictionary; the list order is part of the declared batch configuration.
REFERENCE_TEXT = "本人申请法律援助今天咨询劳动合同纠纷"

SENTENCES: dict[str, str] = {
    "A": "我想咨询一下劳动合同纠纷",
    "B": "借条上没有约定还款日期",
    "C": "农民工工伤赔偿需要申请鉴定",
    "D": "邻里噪音扰民可以报警处理",
    "E": "离婚后孩子抚养费用怎么承担",
    "F": "物业维修基金应当由业主共同决定",
    "G": "交通事故受伤可以要求医疗费赔偿",
    "H": "房东不退押金我们准备起诉他",
    "I": "员工被拖欠工资可以申请劳动仲裁",
    "J": "老人赡养纠纷需要社区调解委员会",
}


def tokenize_text(text: str) -> list[str]:
    """Split a transcript into dictionary words.

    The batch texts contain no spaces; words are matched greedily against the
    dictionary using the longest dictionary key that matches at the cursor.
    """
    words: list[str] = []
    pos = 0
    while pos < len(text):
        matched: str | None = None
        for word in DICTIONARY:
            if text.startswith(word, pos) and (matched is None or len(word) > len(matched)):
                matched = word
        if matched is None:
            raise KeyError(f"text {text!r} contains character {text[pos]!r} without dictionary entry")
        words.append(matched)
        pos += len(matched)
    return words


@dataclass(frozen=True)
class PhoneToken:
    index: int
    symbol: str
    word: str
    word_index: int
    syllable_index: int
    component: str  # "initial" | "final"
    tone: int


def expand_text(text: str) -> tuple[list[str], list[PhoneToken]]:
    """Expand target text to a flat phoneme sequence with provenance."""
    words = tokenize_text(text)
    symbols: list[str] = []
    tokens: list[PhoneToken] = []
    for word_index, word in enumerate(words):
        syllables = DICTIONARY[word]
        for syllable_index, syl in enumerate(syllables):
            if syl.initial:
                tokens.append(PhoneToken(len(symbols), syl.initial, word, word_index,
                                        syllable_index, "initial", syl.tone))
                symbols.append(syl.initial)
            tokens.append(PhoneToken(len(symbols), syl.final, word, word_index,
                                    syllable_index, "final", syl.tone))
            symbols.append(syl.final)
    return symbols, tokens


def dictionary_snapshot() -> dict[str, list[list[str]]]:
    """JSON-serializable copy of the dictionary embedded in the manifest."""
    return {
        word: [[syl.initial, syl.final, syl.tone] for syl in syllables]
        for word, syllables in DICTIONARY.items()
    }


def validate_phone_inventory(symbols) -> None:
    unknown = [s for s in symbols if s not in PHONE_INVENTORY]
    if unknown:
        raise KeyError(f"phoneme symbols missing from acoustic inventory: {sorted(set(unknown))}")
