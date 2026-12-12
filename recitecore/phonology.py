"""汉语拼音与声调的规范化、调值模板和声学签名。

本模块只依赖标准库与 NumPy，不访问网络或第三方语音库。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

SR = 16000

# 声调标号：1 阴平(55)、2 阳平(35)、3 上声(214)、4 去声(51)、0 轻声。
TONE_NAMES = {0: "轻声", 1: "阴平", 2: "阳平", 3: "上声", 4: "去声"}

_TONE_DIGIT = re.compile(r"^([a-züv]+)([0-5])$", re.IGNORECASE)


def normalize_pinyin(pinyin: str) -> str:
    """归一化拼音字母：小写、v->ü、去掉空格与声调符号（输入一律用数字标号）。"""
    if pinyin is None:
        return ""
    s = str(pinyin).strip().lower().replace("ǖ", "v").replace("ǘ", "v").replace("ǚ", "v")
    s = s.replace("ǜ", "v").replace("ü", "v")
    s = re.sub(r"[^a-zv]", "", s)
    return s


def parse_syllable(token: str) -> tuple[str, int]:
    """把 ``xiao3`` / ``yi2`` / ``de0`` 解析为 (字母音节, 声调标号)。"""
    if token is None:
        return "", 0
    raw = str(token).strip()
    m = _TONE_DIGIT.match(raw)
    if m:
        return normalize_pinyin(m.group(1)), int(m.group(2))
    letters = normalize_pinyin(raw)
    return letters, 0


def syl_key(pinyin: str, tone: int) -> tuple[str, int]:
    return (normalize_pinyin(pinyin), int(tone) if tone is not None else 0)


def syllable_token(pinyin: str, tone: int) -> str:
    return f"{normalize_pinyin(pinyin)}{int(tone)}"


@dataclass(frozen=True)
class Reading:
    """一个字位的确定读音。"""
    pinyin: str
    tone: int
    short: bool = False
    neutral: bool = False

    @property
    def key(self) -> tuple[str, int]:
        return syl_key(self.pinyin, 0 if self.neutral else self.tone)

    @property
    def token(self) -> str:
        tone = 0 if self.neutral else self.tone
        return syllable_token(self.pinyin, tone)

    def to_dict(self) -> dict:
        return {"pinyin": normalize_pinyin(self.pinyin), "tone": int(self.tone),
                "neutral": bool(self.neutral), "short": bool(self.short),
                "token": self.token}

    @classmethod
    def from_dict(cls, d: dict) -> "Reading":
        return cls(pinyin=d.get("pinyin", ""), tone=int(d.get("tone", 0) or 0),
                   short=bool(d.get("short", False)), neutral=bool(d.get("neutral", False)))


# ---------------------------------------------------------------------------
# 调值轮廓（五度标调），合成基频与声调识别共用同一组模板
# ---------------------------------------------------------------------------
# 每个声调给出归一化时间轴上的五度值（0-5）控制点。
TONE_CONTOURS: dict[int, list[tuple[float, float]]] = {
    1: [(0.0, 5.0), (0.5, 5.1), (1.0, 4.9)],          # 55 高平
    2: [(0.0, 2.0), (0.45, 2.6), (1.0, 4.6)],         # 35 上升
    3: [(0.0, 2.2), (0.35, 1.1), (0.62, 1.0), (1.0, 2.6)],  # 214 曲折
    4: [(0.0, 5.0), (0.4, 3.4), (1.0, 1.2)],          # 51 下降
    0: [(0.0, 2.6), (1.0, 2.2)],                       # 轻声：低短
}

# 合成时把五度值映射到基频 Hz 的参考区间（按说话人基频微调）。
F0_HIGH = 232.0
F0_LOW = 108.0


def contour_f0(tone: int, n: int, rng=None, f0_scale: float = 1.0,
               jitter: float = 0.012) -> "np.ndarray":  # type: ignore[name-defined]
    """生成长度 n 的基频曲线（Hz）。"""
    import numpy as np
    points = TONE_CONTOURS.get(int(tone), TONE_CONTOURS[1])
    xs = np.array([p[0] for p in points], dtype=float)
    ys = np.array([p[1] for p in points], dtype=float)
    t = np.linspace(0.0, 1.0, n)
    five = np.interp(t, xs, ys)
    f0 = F0_LOW + (five / 5.0) * (F0_HIGH - F0_LOW)
    f0 = f0 * f0_scale
    if rng is not None and jitter:
        f0 = f0 * (1.0 + rng.normal(0.0, jitter, size=n))
    # 轻微自然衰减
    f0 *= 1.0 - 0.03 * t
    return np.maximum(f0, 60.0)


# ---------------------------------------------------------------------------
# 韵母 -> 共振峰签名（F1,F2,F3, 是否鼻韵尾）
# 数值为合成模型与谱包络匹配共用的确定性近似值。
# ---------------------------------------------------------------------------
_INITIALS = ["zh", "ch", "sh", "b", "p", "m", "f", "d", "t", "n", "l",
             "g", "k", "h", "j", "q", "x", "r", "z", "c", "s", "y", "w"]

_FINAL_FORMS: dict[str, tuple[float, float, float, bool]] = {
    "a": (760, 1180, 2450, False),
    "o": (560, 860, 2400, False),
    "e": (520, 1820, 2480, False),
    "ê": (500, 1700, 2500, False),
    "i": (280, 2290, 3010, False),
    "u": (310, 870, 2240, False),
    "v": (300, 1680, 2600, False),
    "er": (520, 1350, 1750, False),
    "ai": (720, 1250, 2500, False),
    "ei": (500, 1700, 2500, False),
    "ao": (620, 920, 2400, False),
    "ou": (480, 950, 2300, False),
    "an": (800, 1300, 2500, True),
    "en": (540, 1750, 2500, True),
    "ang": (700, 1120, 2450, True),
    "eng": (530, 1820, 2500, True),
    "ong": (360, 900, 2200, True),
    "ia": (760, 1350, 2500, False),
    "ie": (480, 1900, 2600, False),
    "iao": (640, 1100, 2450, False),
    "iou": (470, 1500, 2500, False),
    "ian": (760, 1500, 2600, True),
    "in": (330, 2100, 2800, True),
    "iang": (700, 1250, 2500, True),
    "ing": (320, 2200, 2900, True),
    "iong": (360, 1600, 2600, True),
    "ua": (700, 1050, 2400, False),
    "uo": (540, 900, 2350, False),
    "uai": (680, 1150, 2450, False),
    "uei": (480, 1200, 2400, False),
    "uan": (720, 1150, 2450, True),
    "uen": (520, 1200, 2400, True),
    "uang": (680, 1080, 2400, True),
    "ueng": (520, 1700, 2500, True),
    "ue": (430, 2050, 2700, False),
    "van": (700, 1600, 2600, True),
    "vn": (320, 1800, 2700, True),
}


def split_initial_final(pinyin_letters: str) -> tuple[str, str]:
    """拆出声母与韵母（处理 y/w/yu 等零声母拼写）。"""
    s = normalize_pinyin(pinyin_letters).replace("v", "ü")
    for ini in _INITIALS:
        if s.startswith(ini):
            return ini, s[len(ini):] or s
    # 零声母拼写归一
    if s.startswith("yu"):
        return "", "ü" + s[2:]
    if s.startswith("y"):
        rest = s[1:]
        mapping = {"i": "i", "ia": "ia", "ie": "ie", "iao": "iao", "iu": "iou",
                   "ian": "ian", "in": "in", "iang": "iang", "ing": "ing",
                   "iong": "iong", "e": "ê"}
        return "", mapping.get(rest, rest)
    if s.startswith("w"):
        rest = s[1:]
        mapping = {"u": "u", "ua": "ua", "uo": "uo", "uai": "uai", "ui": "uei",
                   "uan": "uan", "un": "uen", "uang": "uang", "ueng": "ueng",
                   "o": "o"}
        return "", mapping.get(rest, rest)
    return "", s


def formants_for_syllable(pinyin: str) -> tuple[float, float, float, bool]:
    """返回该音节韵母的 (F1,F2,F3,nasal)；未知韵母回退到央元音。"""
    _, final = split_initial_final(pinyin)
    final = final.replace("ü", "v")
    if final in _FINAL_FORMS:
        return _FINAL_FORMS[final]
    # 复合韵母的滑音归并：取主要元音
    for key in sorted(_FINAL_FORMS, key=len, reverse=True):
        if key and key[0] in final and len(key) >= 2 and key in final:
            return _FINAL_FORMS[key]
    return _FINAL_FORMS["e"]


def initial_class(pinyin: str) -> str:
    """声母的声学类别（用于辅音段特征与报告）。"""
    ini, _ = split_initial_final(pinyin)
    if ini in ("b", "p", "d", "t", "g", "k"):
        return "stop"
    if ini in ("zh", "ch", "sh", "z", "c", "s", "j", "q", "x", "f", "h", "r"):
        return "fricative_affricate"
    if ini in ("m", "n"):
        return "nasal"
    if ini in ("l",):
        return "liquid"
    return "zero"
