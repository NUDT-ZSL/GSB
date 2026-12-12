"""零依赖的汉语音节声学模型。

题目环境无 TTS/ASR、无网络，因此用参数化源-滤波器合成器生成可重复的
“巡检口述”语音：拼音音节 -> 声母/韵母 -> 共振峰轨迹 + 基频声调 +
辅音噪声。对齐器与内容一致性检查器复用同一套规范音节模板作为声学模型
（等价于词典驱动的模板 HMM），但对齐过程只读取音频与转写/术语表，
不读取任何生成时刻真值。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from . import audio

SR = audio.SR

DIGIT_PINYIN = {
    "0": "ling2", "1": "yi1", "2": "er4", "3": "san1", "4": "si4",
    "5": "wu3", "6": "liu4", "7": "qi1", "8": "ba1", "9": "jiu3",
}

# 韵母共振峰轨迹：(时长权重, F1, F2, F3, 鼻韵尾?)
FINAL_FORMS: dict[str, list[tuple[float, float, float, float, bool]]] = {
    "a": [(0.4, 730, 1090, 2440, False), (0.6, 760, 1120, 2450, False)],
    "o": [(0.5, 560, 830, 2410, False), (0.5, 520, 790, 2400, False)],
    "e": [(0.5, 520, 1830, 2480, False), (0.5, 490, 1880, 2500, False)],
    "i": [(1.0, 270, 2290, 3010, False)],
    "u": [(1.0, 300, 870, 2240, False)],
    "v": [(1.0, 270, 1760, 2400, False)],
    "-i_retro": [(1.0, 300, 1500, 2000, False)],
    "-i_dental": [(1.0, 300, 1400, 1900, False)],
    "er": [(1.0, 520, 1500, 1700, False)],
    "ai": [(0.3, 730, 1090, 2440, False), (0.7, 300, 2200, 3000, False)],
    "ei": [(0.3, 520, 1830, 2480, False), (0.7, 280, 2250, 3000, False)],
    "ao": [(0.3, 730, 1090, 2440, False), (0.7, 320, 900, 2300, False)],
    "ou": [(0.3, 560, 830, 2410, False), (0.7, 300, 870, 2240, False)],
    "an": [(0.6, 730, 1090, 2440, False), (0.4, 320, 1150, 2500, True)],
    "en": [(0.6, 520, 1830, 2480, False), (0.4, 300, 1500, 2500, True)],
    "in": [(0.6, 270, 2290, 3010, False), (0.4, 300, 1900, 2600, True)],
    "un": [(0.6, 300, 870, 2240, False), (0.4, 330, 1300, 2400, True)],
    "vn": [(0.6, 270, 1760, 2400, False), (0.4, 300, 1600, 2500, True)],
    "ang": [(0.55, 730, 1090, 2440, False), (0.45, 600, 920, 2320, True)],
    "eng": [(0.55, 520, 1830, 2480, False), (0.45, 500, 1400, 2400, True)],
    "ing": [(0.55, 270, 2290, 3010, False), (0.45, 300, 2000, 2700, True)],
    "ong": [(0.55, 400, 900, 2300, False), (0.45, 360, 1100, 2400, True)],
    "ia": [(0.25, 270, 2290, 3010, False), (0.75, 730, 1090, 2440, False)],
    "ie": [(0.25, 270, 2290, 3010, False), (0.75, 520, 1830, 2480, False)],
    "iao": [(0.2, 270, 2290, 3010, False), (0.4, 730, 1090, 2440, False), (0.4, 320, 900, 2300, False)],
    "iu": [(0.2, 270, 2290, 3010, False), (0.4, 560, 830, 2410, False), (0.4, 300, 870, 2240, False)],
    "ian": [(0.2, 270, 2290, 3010, False), (0.5, 730, 1090, 2440, False), (0.3, 320, 1200, 2500, True)],
    "iang": [(0.2, 270, 2290, 3010, False), (0.45, 730, 1090, 2440, False), (0.35, 600, 950, 2350, True)],
    "iong": [(0.2, 270, 2290, 3010, False), (0.45, 400, 900, 2300, False), (0.35, 380, 1100, 2400, True)],
    "ua": [(0.25, 300, 870, 2240, False), (0.75, 730, 1090, 2440, False)],
    "uo": [(0.25, 300, 870, 2240, False), (0.75, 560, 830, 2410, False)],
    "uai": [(0.2, 300, 870, 2240, False), (0.4, 730, 1090, 2440, False), (0.4, 300, 2200, 3000, False)],
    "ui": [(0.2, 300, 870, 2240, False), (0.4, 520, 1830, 2480, False), (0.4, 280, 2250, 3000, False)],
    "uan": [(0.2, 300, 870, 2240, False), (0.5, 730, 1090, 2440, False), (0.3, 320, 1100, 2500, True)],
    "uang": [(0.2, 300, 870, 2240, False), (0.45, 730, 1090, 2440, False), (0.35, 600, 900, 2300, True)],
    "ueng": [(0.25, 300, 870, 2240, False), (0.45, 520, 1830, 2480, False), (0.3, 500, 1400, 2400, True)],
    "ve": [(0.25, 270, 1760, 2400, False), (0.75, 520, 1830, 2480, False)],
    "van": [(0.2, 270, 1760, 2400, False), (0.5, 730, 1090, 2440, False), (0.3, 320, 1200, 2500, True)],
}

INITIALS = ["zh", "ch", "sh", "b", "p", "m", "f", "d", "t", "n", "l",
            "g", "k", "h", "j", "q", "x", "r", "z", "c", "s", "y", "w"]

# 声母声学类别
STOP_UNASP = {"b": "bilab", "d": "alv", "g": "vel"}
STOP_ASP = {"p": "bilab", "t": "alv", "k": "vel"}
AFFRICATE = {"zh": "retro", "ch": "retro_asp", "j": "pal", "q": "pal_asp",
             "z": "dental_aff", "c": "dental_aff_asp"}
FRICATIVE = {"f": "labdent", "s": "dental", "sh": "retro", "x": "pal",
              "h": "glottal", "r": "retro_voice"}
NASAL = {"m": "bilab_n", "n": "alv_n"}
VOICED_CONT = {"l": "lateral", "y": "glide", "w": "glide"}

VOICE_F0 = {0: 132.0, 1: 112.0, 2: 150.0}
VOICE_FORMANT_SCALE = {0: 1.00, 1: 0.96, 2: 1.04}


@dataclass
class Syl:
    initial: str
    final: str
    tone: int
    raw: str


@dataclass
class RenderedReading:
    audio: np.ndarray
    onset_sample: int
    end_sample: int
    syllable_states: list[list[tuple[str, int, int]]] = field(default_factory=list)
    syllable_onsets: list[int] = field(default_factory=list)
    syllable_ends: list[int] = field(default_factory=list)


def parse_syllable(token: str) -> Syl:
    """解析带声调数字的拼音音节，如 'san1' -> Syl('s','an',1)。"""
    raw = token.strip()
    tone = 0
    if raw and raw[-1].isdigit():
        tone = int(raw[-1])
        raw = raw[:-1]
    raw = raw.lower().replace("ü", "v")
    initial = ""
    for cand in INITIALS:
        if raw.startswith(cand):
            initial = cand
            raw = raw[len(cand):]
            break
    final = raw
    if initial in ("y", "w"):
        final = _expand_glide(initial, final)
    if initial in ("j", "q", "x") and final.startswith("u"):
        final = "v" + final[1:]
    if initial in ("zh", "ch", "sh", "r") and final == "i":
        final = "-i_retro"
    if initial in ("z", "c", "s") and final == "i":
        final = "-i_dental"
    if final == "u" and initial in ("y",):
        final = "v"
    if final not in FINAL_FORMS:
        # 兜底：按单元音处理，保证流程不中断
        final = "a" if final in ("", "ê") else final if final in FINAL_FORMS else "a"
    return Syl(initial=initial, final=final, tone=tone, raw=token)


def _expand_glide(initial: str, rest: str) -> str:
    table_y = {
        "": "i", "i": "i", "ia": "ia", "ie": "ie", "iao": "iao", "iu": "iu",
        "ian": "ian", "iang": "iang", "iong": "iong", "ue": "ve", "uan": "van",
        "un": "vn", "u": "v", "v": "v", "ue": "ve",
    }
    table_w = {
        "": "u", "u": "u", "ua": "ua", "uo": "uo", "uai": "uai", "ui": "ui",
        "uan": "uan", "un": "un", "uang": "uang", "ueng": "ueng",
    }
    table = table_y if initial == "y" else table_w
    return table.get(rest, rest)


def parse_reading(text: str) -> list[Syl]:
    return [parse_syllable(tok) for tok in text.split() if tok]


def digits_reading(text: str) -> list[str]:
    return [DIGIT_PINYIN[ch] for ch in text if ch.isdigit()]


def decimal_reading(value: str) -> list[str]:
    """'0.42' -> ling2 dian3 si4 er4；'12.6' -> shi2 er4 dian3 liu4。"""
    if "." not in value:
        return number_reading(value)
    int_part, frac = value.split(".", 1)
    out = number_reading(int_part) if int_part and int_part != "0" else ["ling2"]
    out.append("dian3")
    out.extend(digits_reading(frac))
    return out


def number_reading(text: str) -> list[str]:
    """整数按中文数量读法（支持到 9999），ID 类长数字按位读。"""
    text = text.lstrip("0") or "0"
    if len(text) > 4:
        return digits_reading(text)
    digits = "零一二三四五六七八九"
    units = ["", "十", "百", "千"]
    out: list[str] = []
    n = int(text)
    if n == 0:
        return ["ling2"]
    s = str(n)
    zero_pending = False
    for idx, ch in enumerate(s):
        d = int(ch)
        unit = units[len(s) - 1 - idx]
        if d == 0:
            zero_pending = True
        else:
            if zero_pending and out:
                out.append("ling2")
            zero_pending = False
            if d == 1 and unit == "十":
                out.append("shi2")
            else:
                out.append(f"{digits[d]}{_tone_for_digit(d)}")
            if unit:
                out.append({"十": "shi2", "百": "bai3", "千": "qian1"}[unit])
    return out


def _tone_for_digit(d: int) -> int:
    return {0: 2, 1: 1, 2: 4, 3: 1, 4: 4, 5: 3, 6: 4, 7: 1, 8: 1, 9: 3}[d]


def _f0_contour(tone: int, n: int, f0_base: float, rng: np.random.Generator,
                vibrato: bool = True) -> np.ndarray:
    t = np.arange(n) / SR
    if tone == 1:
        contour = np.full(n, 1.02)
    elif tone == 2:
        contour = np.linspace(0.86, 1.16, n)
    elif tone == 3:
        contour = np.concatenate([np.linspace(0.82, 0.68, max(n // 2, 1)),
                                  np.linspace(0.68, 1.06, n - max(n // 2, 1))])
    elif tone == 4:
        contour = np.linspace(1.16, 0.72, n)
    else:
        contour = np.full(n, 0.92)
    if vibrato and n > SR * 0.12:
        vib = 1.0 + 0.012 * np.sin(2 * np.pi * 5.2 * t + rng.uniform(0, 6))
        contour = contour * vib
    return f0_base * contour.astype(np.float32)


def _formant_track(final_key: str, n: int, scale: float) -> np.ndarray:
    segs = FINAL_FORMS.get(final_key, FINAL_FORMS["a"])
    weights = np.array([w for w, *_ in segs], dtype=np.float64)
    counts = np.maximum(np.round(weights / weights.sum() * n).astype(int), 1)
    counts[-1] = max(n - counts[:-1].sum(), 1)
    tracks = []
    for k, (_, f1, f2, f3, _nasal) in enumerate(segs):
        c = int(counts[k])
        if k + 1 < len(segs):
            nf1, nf2, nf3 = segs[k + 1][1], segs[k + 1][2], segs[k + 1][3]
            f1v = np.linspace(f1, nf1, c)
            f2v = np.linspace(f2, nf2, c)
            f3v = np.linspace(f3, nf3, c)
        else:
            f1v = np.full(c, f1)
            f2v = np.full(c, f2)
            f3v = np.full(c, f3)
        tracks.append(np.stack([f1v, f2v, f3v], axis=1))
    track = np.concatenate(tracks, axis=0)[:n] * scale
    if len(track) < n:
        track = np.pad(track, ((0, n - len(track)), (0, 0)), mode="edge")
    return track.astype(np.float32)


def _voiced(dur: float, syl: Syl, rng: np.random.Generator, voice: int,
            amp: float = 0.9, nasal: bool = False) -> np.ndarray:
    n = max(int(dur * SR), 16)
    f0_base = VOICE_F0[voice] * rng.uniform(0.97, 1.03)
    f0 = _f0_contour(syl.tone, n, f0_base, rng)
    formants = _formant_track(syl.final, n, VOICE_FORMANT_SCALE[voice])
    if nasal:
        formants[:, 0] = formants[:, 0] * 0.8
    phase = 2.0 * np.pi * np.cumsum(f0) / SR
    max_h = min(42, int(7600 / max(f0.min(), 60)))
    idx = np.arange(1, max_h + 1)[:, None]
    fh = idx * f0[None, :]
    env = np.zeros((max_h, n), dtype=np.float32)
    bandwidths = np.array([90.0, 120.0, 170.0], dtype=np.float32)[:, None]
    for fk in range(3):
        peak = np.exp(-((fh - formants[:, fk][None, :]) / bandwidths[fk]) ** 2)
        env += peak * (1.0 / (1.0 + fk * 0.35))
    tilt = (fh / 900.0) ** -0.9
    harm_amp = (env * tilt).astype(np.float32)
    harm_amp /= max(harm_amp.max(), 1e-6)
    sig = np.sum(harm_amp * np.sin(idx * phase[None, :]).astype(np.float32), axis=0)
    sig /= max(np.abs(sig).max(), 1e-6)
    attack = max(int(0.01 * SR), 4)
    release = max(int(0.02 * SR), 4)
    env_amp = np.ones(n, dtype=np.float32)
    env_amp[:attack] = np.linspace(0, 1, attack)
    env_amp[-release:] = np.linspace(1, 0, release)
    if nasal:
        env_amp *= 0.85
    return (sig * env_amp * amp).astype(np.float32)


def _noise(dur: float, shape: str, rng: np.random.Generator, amp: float = 0.5,
           attack: float = 0.008, decay: float = 0.03) -> np.ndarray:
    n = max(int(dur * SR), 16)
    white = rng.standard_normal(n).astype(np.float32)
    spec = np.fft.rfft(white)
    freqs = np.fft.rfftfreq(n, d=1.0 / SR)
    gain = np.ones_like(freqs)
    peaks = {
        "bilab": [(900, 500, 1.6)], "alv": [(3200, 700, 1.4)],
        "vel": [(1900, 600, 1.5)], "retro": [(2600, 900, 1.3), (4200, 800, 0.7)],
        "pal": [(3200, 900, 1.3), (5200, 900, 0.6)],
        "dental": [(5200, 1400, 1.2), (7000, 1200, 0.5)],
        "labdent": [(2600, 1600, 0.8), (5000, 1800, 0.5)],
        "glottal": [(1200, 2500, 0.5)],
        "asp": [(4200, 2600, 0.9)],
        "nasal": [(250, 90, 1.5), (1200, 200, 0.4)],
    }.get(shape, [(3000, 2000, 0.8)])
    for center, width, weight in peaks:
        gain += weight * np.exp(-((freqs - center) / width) ** 2)
    gain *= np.clip(freqs / 400.0, 0.25, 1.0) ** 0.5
    shaped = np.fft.irfft(spec * gain, n=n).astype(np.float32)
    shaped /= max(np.abs(shaped).max(), 1e-6)
    a = min(max(int(attack * SR), 2), n // 2)
    d = min(max(int(decay * SR), 2), n // 2)
    envelope = np.ones(n, dtype=np.float32)
    envelope[:a] = np.linspace(0, 1, a)
    envelope[-d:] = np.linspace(1, 0.2, d)
    return (shaped * envelope * amp).astype(np.float32)


def _silence(dur: float) -> np.ndarray:
    return np.zeros(max(int(dur * SR), 1), dtype=np.float32)


def render_syllable(syl: Syl, rng: np.random.Generator | None = None,
                    dur_mul: float = 1.0, voice: int = 0,
                    randomize: bool = True) -> RenderedReading:
    """渲染单个音节，返回波形与 C/N/O 三个声学状态的样本区间。"""
    rng = rng or np.random.default_rng(0)
    jitter = rng.uniform(0.92, 1.08) if randomize else 1.0
    scale = dur_mul * jitter
    pieces: list[tuple[np.ndarray, str]] = []
    c_start = 0
    initial = syl.initial

    def add(wave: np.ndarray, state: str) -> None:
        pieces.append((wave, state))

    if initial in STOP_UNASP or initial in STOP_ASP:
        place = STOP_UNASP.get(initial) or STOP_ASP.get(initial)
        add(_silence(0.05 * scale), "C")
        add(_noise(0.02 * scale, place, rng, amp=0.55, attack=0.002, decay=0.012), "C")
        if initial in STOP_ASP:
            add(_noise(0.06 * scale, "asp", rng, amp=0.32), "C")
    elif initial in AFFRICATE:
        place = AFFRICATE[initial].replace("_asp", "")
        add(_silence(0.04 * scale), "C")
        add(_noise(0.012 * scale, place, rng, amp=0.5, attack=0.002, decay=0.008), "C")
        add(_noise(0.07 * scale, place, rng, amp=0.42), "C")
        if initial.endswith("_asp") or initial in ("ch", "q", "c"):
            add(_noise(0.04 * scale, "asp", rng, amp=0.22), "C")
    elif initial in FRICATIVE:
        shape = FRICATIVE[initial]
        if shape == "retro_voice":
            add(_voiced(0.1 * scale, syl, rng, voice, amp=0.5), "C")
            add(_noise(0.06 * scale, "retro", rng, amp=0.18), "C")
        else:
            add(_noise((0.12 if initial in ("s", "sh", "x") else 0.09) * scale,
                       shape, rng, amp=0.4), "C")
    elif initial in NASAL:
        add(_voiced(0.11 * scale, syl, rng, voice, amp=0.55, nasal=True), "C")
    elif initial == "l":
        add(_voiced(0.09 * scale, syl, rng, voice, amp=0.5), "C")
    elif initial in ("y", "w"):
        add(_voiced(0.03 * scale, syl, rng, voice, amp=0.35), "C")
    else:
        add(_silence(0.012 * scale), "C")

    # 韵母主体：按声调给时长
    tone_dur = {1: 0.21, 2: 0.22, 3: 0.27, 4: 0.16, 0: 0.12}.get(syl.tone, 0.2)
    final_segs = FINAL_FORMS.get(syl.final, FINAL_FORMS["a"])
    has_coda_nasal = any(seg[4] for seg in final_segs)
    nucleus_dur = tone_dur * scale
    # N 为稳定韵腹，O 为韵尾/过渡
    n_wave = _voiced(nucleus_dur * 0.62, syl, rng, voice, amp=0.95,
                     nasal=has_coda_nasal and syl.final in ("an", "en", "in", "un", "vn"))
    o_wave = _voiced(nucleus_dur * 0.38, syl, rng, voice, amp=0.8, nasal=has_coda_nasal)
    add(n_wave, "N")
    add(o_wave, "O")

    audio = np.concatenate([w for w, _ in pieces]).astype(np.float32)
    # 计算 C/N/O 区间
    ranges: list[tuple[str, int, int]] = []
    cursor = 0
    for wave, state in pieces:
        start, end = cursor, cursor + len(wave)
        if ranges and ranges[-1][0] == state:
            prev_name, ps, _ = ranges[-1]
            ranges[-1] = (prev_name, ps, end)
        else:
            ranges.append((state, start, end))
        cursor = end
    # 可闻起点：第一个非近静音样本
    audible = np.where(np.abs(audio) > 0.015)[0]
    onset = int(audible[0]) if len(audible) else 0
    audible_end = int(audible[-1]) + 1 if len(audible) else len(audio)
    return RenderedReading(audio=audio, onset_sample=onset, end_sample=audible_end,
                           syllable_states=[ranges])


def render_reading(reading: str | list[Syl], rng: np.random.Generator | None = None,
                   dur_mul: float = 1.0, voice: int = 0,
                   inter_syllable_gap: float = 0.035,
                   randomize: bool = True) -> RenderedReading:
    """渲染一个词/变体的整段读音（多个音节）。"""
    rng = rng or np.random.default_rng(0)
    syls = reading if isinstance(reading, list) else parse_reading(reading)
    waves: list[np.ndarray] = []
    state_ranges: list[list[tuple[str, int, int]]] = []
    syl_onsets: list[int] = []
    syl_ends: list[int] = []
    cursor = 0
    gap_samples = int(inter_syllable_gap * SR)
    for i, syl in enumerate(syls):
        rendered = render_syllable(syl, rng=rng, dur_mul=dur_mul, voice=voice,
                                    randomize=randomize)
        waves.append(rendered.audio)
        for name, s, e in rendered.syllable_states[0]:
            state_ranges.append((name, cursor + s, cursor + e))
        syl_onsets.append(cursor + rendered.onset_sample)
        syl_ends.append(cursor + rendered.end_sample)
        cursor += len(rendered.audio)
        if i < len(syls) - 1:
            waves.append(np.zeros(gap_samples, dtype=np.float32))
            cursor += gap_samples
    audio = np.concatenate(waves).astype(np.float32) if waves else np.zeros(1, np.float32)
    audible = np.where(np.abs(audio) > 0.015)[0]
    onset = int(audible[0]) if len(audible) else 0
    end = int(audible[-1]) + 1 if len(audible) else len(audio)
    return RenderedReading(audio=audio, onset_sample=onset, end_sample=end,
                           syllable_states=[state_ranges],
                           syllable_onsets=syl_onsets, syllable_ends=syl_ends)


_TEMPLATE_CACHE: dict[str, tuple[np.ndarray, list[np.ndarray]]] = {}


def canonical_template(reading: str) -> tuple[np.ndarray, list[np.ndarray]]:
    """返回 (模板 log-mel 帧序列, 每个 HMM 状态的原型向量列表)。

    状态按音节的 C/N/O 展开；原型为对应区间内 log-mel 帧的均值。
    """
    if reading in _TEMPLATE_CACHE:
        return _TEMPLATE_CACHE[reading]
    rendered = render_reading(reading, rng=np.random.default_rng(20261212),
                              dur_mul=1.0, voice=0, inter_syllable_gap=0.03,
                              randomize=False)
    hp_audio = audio.highpass(rendered.audio, SR, cutoff=80.0, order=2)
    feat = audio.mel_features(hp_audio)
    shape_feat = audio.shape_normalize(feat)
    prototypes: list[np.ndarray] = []
    for _name, s_sample, e_sample in rendered.syllable_states[0]:
        f0 = max(int(s_sample // audio.HOP), 0)
        f1 = max(int(e_sample // audio.HOP), f0 + 1)
        segment_frames = shape_feat[f0:f1]
        if len(segment_frames) == 0:
            segment_frames = shape_feat[max(f0 - 1, 0):f1 + 1]
        proto = segment_frames.mean(axis=0).astype(np.float32)
        proto /= max(float(np.linalg.norm(proto)), 1e-6)
        prototypes.append(proto)
    result = (feat, prototypes)
    _TEMPLATE_CACHE[reading] = result
    return result
