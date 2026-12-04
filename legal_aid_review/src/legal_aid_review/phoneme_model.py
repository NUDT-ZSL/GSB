"""Parametric phoneme acoustic model used both by the sample constructor and
as the "standard pronunciation template" bank for phoneme scoring.

The model is deliberately small and fully deterministic (NumPy RNG only):

* voiced phones (vowels, nasals, approximants, voiced-stop murmurs) are
  harmonic additive synthesis driven by speaker F0 and interpolated formant
  tracks;
* fricatives / stop bursts / aspiration are spectrally shaped white noise;
* stops and affricates are concatenations of closure, burst and frication /
  aspiration components, rendered to an exact sample count so that the
  embedded phoneme grid is sample-accurate.

The same renderer builds the canonical template bank via
:func:`build_template_bank`, so the analyzer compares observations against
templates produced by the declared standard model rather than opaque data.
"""

from __future__ import annotations

from dataclasses import dataclass

import hashlib
import numpy as np

from .dictionary import FINALS, INITIALS
from .channels import _freq_shape_filter


@dataclass(frozen=True)
class SpeakerParams:
    id: str
    name: str
    f0_hz: float
    vtl: float          # vocal-tract length ratio; formant scale = 1 / vtl
    tilt: float         # spectral tilt exponent, e.g. -0.08 darker
    rate: float = 1.0   # speaking rate multiplier (slot duration)


NEUTRAL_SPEAKER = SpeakerParams(id="NEUTRAL", name="标准发音模板", f0_hz=132.0,
                                vtl=1.0, tilt=0.0, rate=1.0)

# ---------------------------------------------------------------------------
# Phone acoustic specifications
# ---------------------------------------------------------------------------

# Formant tracks: fraction of phone duration -> (F1, F2, F3) in Hz (neutral).
VOWEL_TRACKS: dict[str, list[tuple[float, tuple[float, float, float]]]] = {
    "a":   [(0.0, (730, 1090, 2440)), (1.0, (730, 1090, 2440))],
    "o":   [(0.0, (570, 840, 2400)),  (1.0, (570, 840, 2400))],
    "e":   [(0.0, (530, 1840, 2480)), (1.0, (530, 1840, 2480))],
    "i":   [(0.0, (270, 2290, 3010)), (1.0, (270, 2290, 3010))],
    "u":   [(0.0, (300, 870, 2240)),  (1.0, (300, 870, 2240))],
    "v":   [(0.0, (250, 1700, 2100)), (1.0, (250, 1700, 2100))],
    "er":  [(0.0, (560, 1500, 1680)), (1.0, (500, 1380, 1480))],
    "ai":  [(0.0, (730, 1090, 2440)), (0.55, (600, 1400, 2500)), (1.0, (450, 1900, 2600))],
    "ei":  [(0.0, (530, 1840, 2480)), (1.0, (380, 2100, 2700))],
    "ao":  [(0.0, (730, 1090, 2440)), (1.0, (450, 850, 2300))],
    "ou":  [(0.0, (570, 840, 2400)),  (1.0, (320, 900, 2250))],
    "iu":  [(0.0, (300, 2200, 2900)), (1.0, (300, 900, 2250))],
    "ui":  [(0.0, (300, 900, 2250)),  (1.0, (380, 2100, 2700))],
    "ie":  [(0.0, (270, 2290, 3010)), (1.0, (500, 1800, 2500))],
    "ve":  [(0.0, (250, 1700, 2100)), (1.0, (500, 1800, 2500))],
    "ia":  [(0.0, (270, 2290, 3010)), (1.0, (730, 1090, 2440))],
    "ua":  [(0.0, (300, 870, 2240)),  (1.0, (730, 1090, 2440))],
    "uo":  [(0.0, (300, 870, 2240)),  (1.0, (570, 840, 2400))],
    "iao": [(0.0, (270, 2290, 3010)), (0.5, (600, 1300, 2500)), (1.0, (450, 850, 2300))],
    "uai": [(0.0, (300, 870, 2240)), (0.5, (650, 1200, 2450)), (1.0, (450, 1900, 2600))],
    "an":    [(0.0, (730, 1090, 2440)), (1.0, (420, 1300, 2300))],
    "en":    [(0.0, (530, 1840, 2480)), (1.0, (330, 1600, 2400))],
    "in":    [(0.0, (270, 2290, 3010)), (1.0, (300, 1900, 2600))],
    "un":    [(0.0, (300, 870, 2240)),  (1.0, (330, 1500, 2400))],
    "vn":    [(0.0, (250, 1700, 2100)), (1.0, (300, 1600, 2300))],
    "ian":   [(0.0, (270, 2290, 3010)), (0.5, (550, 1700, 2600)), (1.0, (420, 1300, 2300))],
    "uan":   [(0.0, (300, 870, 2240)), (0.5, (600, 1100, 2400)), (1.0, (420, 1300, 2300))],
    "van":   [(0.0, (250, 1700, 2100)), (0.5, (500, 1500, 2400)), (1.0, (420, 1300, 2300))],
    "ang":   [(0.0, (730, 1090, 2440)), (1.0, (500, 950, 2300))],
    "eng":   [(0.0, (530, 1840, 2480)), (1.0, (450, 1400, 2400))],
    "ing":   [(0.0, (270, 2290, 3010)), (1.0, (350, 2000, 2600))],
    "ong":   [(0.0, (320, 880, 2240)),  (1.0, (350, 900, 2200))],
    "iang":  [(0.0, (270, 2290, 3010)), (0.5, (600, 1200, 2400)), (1.0, (500, 950, 2300))],
    "uang":  [(0.0, (300, 870, 2240)),  (0.5, (650, 1050, 2400)), (1.0, (500, 950, 2300))],
    "ueng":  [(0.0, (300, 870, 2240)),  (1.0, (450, 1400, 2400))],
    "iong":  [(0.0, (250, 1700, 2100)), (1.0, (350, 900, 2200))],
}

NASAL_FINALS = frozenset(
    {"an", "en", "in", "un", "vn", "ian", "uan", "van",
     "ang", "eng", "ing", "ong", "iang", "uang", "ueng", "iong"}
)

NASAL_TRACKS = {
    "m": [(0.0, (260, 1100, 2400)), (1.0, (260, 1100, 2400))],
    "n": [(0.0, (280, 1800, 2600)), (1.0, (280, 1800, 2600))],
}

APPROX_TRACKS = {
    "l": [(0.0, (400, 1200, 2600)), (1.0, (420, 1250, 2600))],
    "r": [(0.0, (500, 1400, 1600)), (1.0, (480, 1350, 1550))],
    "y": [(0.0, (270, 2290, 3010)), (1.0, (270, 2290, 3010))],
    "w": [(0.0, (300, 870, 2240)),  (1.0, (300, 870, 2240))],
}

# stop: burst spectral peak/width (Hz), component durations (s), voicing/aspiration
STOP_SPECS: dict[str, dict] = {
    "b": {"burst_center": 1400, "burst_width": 500, "closure": 0.055, "burst": 0.018,
          "asp": 0.0, "voiced": True, "closure_track": (250, 900, 2200)},
    "p": {"burst_center": 1500, "burst_width": 600, "closure": 0.05, "burst": 0.02,
          "asp": 0.055, "voiced": False, "closure_track": (250, 900, 2200)},
    "d": {"burst_center": 3600, "burst_width": 900, "closure": 0.06, "burst": 0.016,
          "asp": 0.0, "voiced": True, "closure_track": (300, 1700, 2600)},
    "t": {"burst_center": 3800, "burst_width": 1000, "closure": 0.055, "burst": 0.018,
          "asp": 0.06, "voiced": False, "closure_track": (300, 1700, 2600)},
    "g": {"burst_center": 2400, "burst_width": 700, "closure": 0.06, "burst": 0.02,
          "asp": 0.0, "voiced": True, "closure_track": (320, 1000, 2200)},
    "k": {"burst_center": 2600, "burst_width": 800, "closure": 0.055, "burst": 0.022,
          "asp": 0.06, "voiced": False, "closure_track": (320, 1000, 2200)},
}

FRICATIVE_SPECS: dict[str, dict] = {
    "f":  {"center": 5200, "width": 2600, "tilt": -0.25, "amp": 0.60},
    "s":  {"center": 6400, "width": 900, "tilt": 0.0, "amp": 0.75},
    "sh": {"center": 3300, "width": 1100, "tilt": -0.10, "amp": 0.75},
    "x":  {"center": 4600, "width": 1400, "tilt": 0.0, "amp": 0.70},
    "h":  {"center": 1800, "width": 1600, "tilt": -0.30, "amp": 0.55},
}

AFFRICATE_SPECS: dict[str, dict] = {
    "z":  {"stop": "d", "fric": "s", "asp": 0.0},
    "c":  {"stop": "d", "fric": "s", "asp": 0.05},
    "zh": {"stop": "d", "fric": "sh", "asp": 0.0, "burst_center": 3000},
    "ch": {"stop": "d", "fric": "sh", "asp": 0.05, "burst_center": 3100},
    "j":  {"stop": "d", "fric": "x", "asp": 0.0, "burst_center": 3200},
    "q":  {"stop": "d", "fric": "x", "asp": 0.05, "burst_center": 3300},
}

PLOSIVES = frozenset(STOP_SPECS)


def speaker_color_curve(speaker: SpeakerParams, sr: int,
                       grid_step_hz: float = 120.0) -> list[tuple[float, float]]:
    """Deterministic broad spectral coloration curve for a speaker's timbre.

    Combines the declared spectral tilt with three seeded broad bumps,
    representing the stable vocal-tract / voice-quality imprint that is
    independent of the phoneme being produced.
    """
    digest = hashlib.sha256(f"color:{speaker.id}".encode("utf-8")).digest()
    rng = np.random.default_rng(int.from_bytes(digest[:8], "little"))
    bumps = [(float(rng.uniform(450, 5200)), float(rng.uniform(350, 1100)),
              float(rng.uniform(-5.5, 5.5))) for _ in range(3)]
    freqs = np.arange(0.0, sr / 2.0, grid_step_hz)
    gain_db = speaker.tilt * 22.0 * np.log10(np.maximum(freqs, 80.0) / 1000.0)
    for center, width, amp_db in bumps:
        gain_db += amp_db * np.exp(-((freqs - center) ** 2) / (2.0 * width ** 2))
    gain = 10.0 ** (gain_db / 20.0)
    return [(float(f), float(g)) for f, g in zip(freqs, gain)]


def apply_speaker_coloration(audio: np.ndarray, sr: int,
                             speaker: SpeakerParams) -> np.ndarray:
    return _freq_shape_filter(audio, sr, speaker_color_curve(speaker, sr))


# ---------------------------------------------------------------------------
# Low-level synthesis primitives
# ---------------------------------------------------------------------------

def _fade(n: int, sr: int, attack_s: float = 0.006, release_s: float = 0.01) -> np.ndarray:
    env = np.ones(n, dtype=np.float64)
    na = min(int(attack_s * sr), n // 2)
    nr = min(int(release_s * sr), n // 2)
    if na > 0:
        env[:na] = np.linspace(0.0, 1.0, na)
    if nr > 0:
        env[n - nr:] = np.linspace(1.0, 0.0, nr)
    return env


def _tracks_to_formants(track, n: int, speaker: SpeakerParams) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    frac = np.linspace(0.0, 1.0, n)
    xs = np.array([p[0] for p in track])
    fs = np.array([p[1] for p in track])
    f1 = np.interp(frac, xs, fs[:, 0]) / speaker.vtl
    f2 = np.interp(frac, xs, fs[:, 1]) / speaker.vtl
    f3 = np.interp(frac, xs, fs[:, 2]) / speaker.vtl
    return f1, f2, f3


def voiced_signal(n: int, sr: int, speaker: SpeakerParams, track, rng: np.random.Generator,
                  *, nasal: bool = False, amplitude: float = 1.0,
                  f0: float | None = None, intonation: np.ndarray | None = None) -> np.ndarray:
    """Harmonic/glottal-source signal shaped by formant tracks."""
    if n <= 0:
        return np.zeros(0, dtype=np.float64)
    f0_base = float(f0 if f0 is not None else speaker.f0_hz)
    t = np.arange(n, dtype=np.float64) / sr
    if intonation is None:
        vib_phase = float(rng.uniform(0.0, 2.0 * np.pi))
        f0_arr = f0_base * (1.0 + 0.004 * np.sin(2.0 * np.pi * 5.0 * t + vib_phase))
    else:
        f0_arr = np.asarray(intonation, dtype=np.float64) * f0_base
        if f0_arr.size != n:
            f0_arr = np.interp(np.linspace(0, 1, n), np.linspace(0, 1, f0_arr.size), f0_arr)
    phase = 2.0 * np.pi * np.cumsum(f0_arr) / sr
    phase[0] = 0.0

    f1, f2, f3 = _tracks_to_formants(track, n, speaker)
    bw = (80.0, 110.0, 170.0)
    gains = (1.0, 0.62, 0.28)
    f_max = sr * 0.47
    h_max = int(min(48, max(2, f_max / max(f0_base, 40.0))))
    sig = np.zeros(n, dtype=np.float64)
    for h in range(1, h_max + 1):
        fh = h * f0_arr
        env = (gains[0] * np.exp(-((fh - f1) ** 2) / (2.0 * bw[0] ** 2))
               + gains[1] * np.exp(-((fh - f2) ** 2) / (2.0 * bw[1] ** 2))
               + gains[2] * np.exp(-((fh - f3) ** 2) / (2.0 * bw[2] ** 2)))
        if nasal:
            fn = 260.0 / speaker.vtl
            env = env + 0.85 * np.exp(-((fh - fn) ** 2) / (2.0 * 70.0 ** 2))
        tilt_gain = (np.maximum(fh, 60.0) / 1000.0) ** speaker.tilt
        harmonic_amp = (h ** -1.15) * env * tilt_gain
        sig += harmonic_amp * np.sin(h * phase)
    sig *= amplitude
    sig *= _fade(n, sr)
    peak = np.max(np.abs(sig)) + 1e-12
    return sig / peak * min(1.0, amplitude * 1.15)


def shaped_noise(n: int, sr: int, rng: np.random.Generator, *, center: float,
                 width: float, tilt: float = 0.0, amplitude: float = 1.0,
                 low_cut: float = 120.0, decay: float | None = None) -> np.ndarray:
    if n <= 0:
        return np.zeros(0, dtype=np.float64)
    noise = rng.standard_normal(n)
    spectrum = np.fft.rfft(noise)
    freqs = np.fft.rfftfreq(n, d=1.0 / sr)
    shape = amplitude * np.exp(-((freqs - center) ** 2) / (2.0 * width ** 2))
    shape += 0.12 * amplitude * np.exp(-(freqs / max(center, 1.0)) ** 2 / 2.0)
    shape *= (np.maximum(freqs, 60.0) / 1000.0) ** tilt
    shape[freqs < low_cut] = 0.0
    shape[freqs > sr * 0.49] = 0.0
    y = np.fft.irfft(spectrum * shape, n=n)
    y *= _fade(n, sr, attack_s=0.004, release_s=0.008)
    if decay is not None:
        y *= np.exp(-np.linspace(0.0, decay, n))
    return y


def one_pole_lowpass(x: np.ndarray, cutoff_hz: float, sr: int) -> np.ndarray:
    dt = 1.0 / sr
    alpha = (2.0 * np.pi * cutoff_hz * dt) / (1.0 + 2.0 * np.pi * cutoff_hz * dt)
    out = np.empty_like(x)
    acc = 0.0
    for i in range(x.size):  # short phone clips only
        acc += alpha * (x[i] - acc)
        out[i] = acc
    return out


def _render_stop(symbol: str, n: int, sr: int, speaker: SpeakerParams,
                 rng: np.random.Generator, burst_override: float | None = None) -> np.ndarray:
    spec = STOP_SPECS[symbol]
    total = spec["closure"] + spec["burst"] + spec["asp"]
    n_closure = max(1, round(n * spec["closure"] / total))
    n_burst = max(1, round(n * spec["burst"] / total))
    n_asp = max(0, n - n_closure - n_burst)
    parts: list[np.ndarray] = []
    if spec["voiced"]:
        parts.append(voiced_signal(n_closure, sr, speaker,
                                   [(0.0, spec["closure_track"]), (1.0, spec["closure_track"])],
                                   rng, amplitude=0.22))
    else:
        parts.append(shaped_noise(n_closure, sr, rng, center=400, width=300,
                                  amplitude=0.05))
    burst_center = burst_override if burst_override is not None else spec["burst_center"]
    parts.append(shaped_noise(n_burst, sr, rng, center=burst_center,
                              width=spec["burst_width"], amplitude=0.95, decay=1.2))
    if n_asp > 0 and spec["asp"] > 0:
        parts.append(shaped_noise(n_asp, sr, rng, center=3200, width=2600,
                                  tilt=-0.2, amplitude=0.32))
    elif n_asp > 0:
        parts.append(np.zeros(n_asp))
    out = np.concatenate(parts)
    if out.size != n:
        out = np.pad(out, (0, max(0, n - out.size)))[:n]
    return out


def _render_affricate(symbol: str, n: int, sr: int, speaker: SpeakerParams,
                      rng: np.random.Generator) -> np.ndarray:
    spec = AFFRICATE_SPECS[symbol]
    fric = FRICATIVE_SPECS[spec["fric"]]
    has_asp = spec["asp"] > 0
    weights = (0.22, 0.14, 0.52, 0.12) if has_asp else (0.26, 0.16, 0.58, 0.0)
    n_closure = max(1, round(n * weights[0]))
    n_burst = max(1, round(n * weights[1]))
    n_fric = max(1, round(n * weights[2]))
    n_asp = max(0, n - n_closure - n_burst - n_fric)
    stop_spec = STOP_SPECS[spec["stop"]]
    parts = [
        voiced_signal(n_closure, sr, speaker,
                      [(0.0, stop_spec["closure_track"]), (1.0, stop_spec["closure_track"])],
                      rng, amplitude=0.18)
        if stop_spec["voiced"] else shaped_noise(n_closure, sr, rng, center=400, width=300,
                                                 amplitude=0.04),
        shaped_noise(n_burst, sr, rng,
                     center=spec.get("burst_center", stop_spec["burst_center"]),
                     width=stop_spec["burst_width"], amplitude=0.9, decay=1.0),
        shaped_noise(n_fric, sr, rng, center=fric["center"], width=fric["width"],
                     tilt=fric["tilt"], amplitude=fric["amp"]),
    ]
    if n_asp > 0:
        parts.append(shaped_noise(n_asp, sr, rng, center=fric["center"],
                                   width=fric["width"] * 1.4, tilt=fric["tilt"],
                                   amplitude=0.22))
    out = np.concatenate(parts)
    if out.size != n:
        out = np.pad(out, (0, max(0, n - out.size)))[:n]
    return out


def render_phone(symbol: str, n_samples: int, sr: int, speaker: SpeakerParams,
                 rng: np.random.Generator, *, ambiguous: bool = False) -> np.ndarray:
    """Render one phone slot to exactly ``n_samples`` float samples."""
    n = int(n_samples)
    if n <= 0:
        return np.zeros(0, dtype=np.float64)
    if symbol == "sil":
        return rng.normal(0.0, 0.002, n).astype(np.float64)

    if symbol in VOWEL_TRACKS:
        out = voiced_signal(n, sr, speaker, VOWEL_TRACKS[symbol], rng,
                            nasal=symbol in NASAL_FINALS, amplitude=0.95)
    elif symbol in NASAL_TRACKS:
        out = voiced_signal(n, sr, speaker, NASAL_TRACKS[symbol], rng,
                           nasal=True, amplitude=0.8)
    elif symbol in APPROX_TRACKS:
        out = voiced_signal(n, sr, speaker, APPROX_TRACKS[symbol], rng, amplitude=0.85)
    elif symbol in STOP_SPECS:
        out = _render_stop(symbol, n, sr, speaker, rng)
    elif symbol in AFFRICATE_SPECS:
        out = _render_affricate(symbol, n, sr, speaker, rng)
    elif symbol in FRICATIVE_SPECS:
        spec = FRICATIVE_SPECS[symbol]
        out = shaped_noise(n, sr, rng, center=spec["center"], width=spec["width"],
                          tilt=spec["tilt"], amplitude=spec["amp"])
    else:
        raise KeyError(f"no acoustic template for phone symbol {symbol!r}")

    if ambiguous:
        murmur_voiced = voiced_signal(
            n, sr, speaker, [(0.0, (420, 1050, 2000)), (1.0, (420, 1050, 2000))],
            rng, amplitude=0.95)
        murmur_noise = shaped_noise(n, sr, rng, center=500, width=400, amplitude=0.55)
        murmur = 0.65 * murmur_voiced + 0.35 * murmur_noise
        blurred = one_pole_lowpass(out, 900.0, sr)
        out = 0.25 * blurred + 0.75 * murmur
        out *= 0.50
    return out.astype(np.float64)


# ---------------------------------------------------------------------------
# Standard template bank
# ---------------------------------------------------------------------------

@dataclass
class TemplateBank:
    symbols: list[str]
    means: np.ndarray          # (K, n_mfcc) phone centroids in speech-CMN MFCC space
    scale: np.ndarray          # (n_mfcc,) shared per-dimension standardisation
    sil_index: int
    temperature: float = 8.0
    spec_centroid: np.ndarray | None = None   # (K,) mean normalized spectral centroid
    spec_rolloff: np.ndarray | None = None    # (K,) mean normalized 85% roll-off

    def frame_costs(self, frames: np.ndarray) -> np.ndarray:
        """Per-frame, per-phone mean squared standardized distance (T, K)."""
        x = frames
        xz = x / self.scale[None, :]
        mz = self.means / self.scale[None, :]
        diff = xz[:, None, :] - mz[None, :, :]
        return (diff ** 2).mean(axis=2)

    def cosine_scores(self, segment_mean: np.ndarray) -> np.ndarray:
        """Cosine similarity of a segment mean CMF vector to each centroid."""
        m = self.means
        denom = np.linalg.norm(m, axis=1) * (np.linalg.norm(segment_mean) + 1e-12)
        return (m @ segment_mean) / denom

    def spectral_distance(self, centroid_norm: float, rolloff_norm: float,
                           phone_index: int) -> float:
        if self.spec_centroid is None or self.spec_rolloff is None:
            return 0.0
        return float(abs(centroid_norm - self.spec_centroid[phone_index])
                     + abs(rolloff_norm - self.spec_rolloff[phone_index]))

    def segment_distances(self, frames: np.ndarray) -> np.ndarray:
        """Mean frame cost over a phone segment -> (K,) distances."""
        if frames.shape[0] == 0:
            return np.full(len(self.symbols), 1e6)
        return self.frame_costs(frames).mean(axis=0)

    def posterior(self, frames: np.ndarray,
                 beta: float | None = None) -> tuple[np.ndarray, np.ndarray]:
        """Softmax posterior over phones from segment distances.

        Returns ``(posterior (K,), distances (K,))``.  The temperature converts
        standardized squared distance into a pseudo-log-likelihood.
        """
        distances = self.segment_distances(frames)
        beta = self.temperature if beta is None else beta
        log_score = -beta * distances
        log_score = log_score - log_score.max()
        exp_score = np.exp(log_score)
        return exp_score / exp_score.sum(), distances


def build_template_bank(sr: int, frame_length: int, frame_shift: int,
                        n_mfcc: int = 13, n_mels: int = 40, preemph: float = 0.97,
                        texts: list[str] | tuple[str, ...] | None = None,
                        carrier_hops: int = 14,
                        temperature: float = 8.0) -> TemplateBank:
    """Build the standard phone template bank.

    Templates are pooled from (a) a balanced carrier visiting every inventory
    phone and (b) neutral clean renderings of the dictionary sentences when
    ``texts`` is supplied.  Every rendering is processed with the same
    frontend and speech-frame cepstral mean normalization used by the aligner.
    Per-phone centroids and a shared per-dimension scale are stored.
    """
    from .features import compute_features  # local import avoids cycle
    from .vad import detect_speech

    symbols = list(INITIALS) + list(FINALS) + ["sil"]
    frame_pools: dict[str, list[np.ndarray]] = {s: [] for s in symbols}
    speech_frames: list[np.ndarray] = []
    silence_frames: list[np.ndarray] = []
    spec_centroid_pools: dict[str, list[float]] = {s: [] for s in symbols}
    spec_rolloff_pools: dict[str, list[float]] = {s: [] for s in symbols}
    silence_centroid: list[float] = []
    silence_rolloff: list[float] = []

    def absorb(audio: np.ndarray, phone_spans: list[dict]) -> None:
        feat = compute_features(audio, sr, frame_length, frame_shift,
                                n_mfcc=n_mfcc, n_mels=n_mels, preemph=preemph)
        vad = detect_speech(feat.rms, frame_length, frame_shift)
        speech_mean = feat.mfcc[vad.mask].mean(axis=0) if vad.mask.any() else feat.mfcc.mean(axis=0)
        cmn = feat.mfcc - speech_mean[None, :]
        speech_frames.append(cmn[vad.mask])
        if (~vad.mask).any():
            silence_frames.append(cmn[~vad.mask])
            silence_centroid.extend(feat.centroid[~vad.mask].tolist())
            silence_rolloff.extend(feat.rolloff[~vad.mask].tolist())
        for span in phone_spans:
            f0 = int(span["start_sample"]) // frame_shift
            f1 = max(f0 + 1, int(span["end_sample"]) // frame_shift)
            frame_pools[span["symbol"]].append(cmn[f0:f1])
            spec_centroid_pools[span["symbol"]].extend(feat.centroid[f0:f1].tolist())
            spec_rolloff_pools[span["symbol"]].extend(feat.rolloff[f0:f1].tolist())

    # (a) balanced full-inventory carrier
    rng = np.random.default_rng(20261204)
    hop = frame_shift
    pieces: list[np.ndarray] = []
    carrier_spans: list[dict] = []
    cursor = 0
    gap = np.zeros(2 * hop, dtype=np.float64)
    for symbol in INITIALS + FINALS:
        n = carrier_hops * hop
        clip = render_phone(symbol, n, sr, NEUTRAL_SPEAKER, rng)
        pieces.append(clip)
        carrier_spans.append({"symbol": symbol, "start_sample": cursor,
                              "end_sample": cursor + clip.size})
        cursor += clip.size
        pieces.append(gap)
        cursor += gap.size
    carrier = np.concatenate(pieces)
    carrier = carrier / (np.max(np.abs(carrier)) + 1e-12) * 0.97
    absorb(carrier, carrier_spans)

    # (b) neutral canonical renderings of the declared texts
    if texts:
        from .sample_builder import build_timeline  # local: avoid import cycle
        dummy_config = {
            "sample_rate": sr,
            "frame_shift_samples": frame_shift,
            "seed": 20261204,
        }
        for ti, text in enumerate(texts):
            text_rng = np.random.default_rng(20261204 + 17 * (ti + 1))
            audio, spans, _pauses, _errors = build_timeline(
                text, dummy_config, NEUTRAL_SPEAKER, text_rng, [])
            absorb(audio, spans)

    all_speech = np.concatenate(speech_frames, axis=0)
    scale = all_speech.std(axis=0) + 1.0
    means: list[np.ndarray] = []
    spec_centroid = []
    spec_rolloff = []
    for symbol in symbols:
        if symbol == "sil":
            if silence_frames:
                sil = np.concatenate(silence_frames, axis=0)
                means.append(sil.mean(axis=0))
            else:
                means.append(np.zeros(n_mfcc))
            spec_centroid.append(float(np.mean(silence_centroid)) if silence_centroid else 0.05)
            spec_rolloff.append(float(np.mean(silence_rolloff)) if silence_rolloff else 0.1)
            continue
        pooled = np.concatenate(frame_pools[symbol], axis=0)
        means.append(pooled.mean(axis=0))
        spec_centroid.append(float(np.mean(spec_centroid_pools[symbol]))
                             if spec_centroid_pools[symbol] else 0.3)
        spec_rolloff.append(float(np.mean(spec_rolloff_pools[symbol]))
                            if spec_rolloff_pools[symbol] else 0.4)
    return TemplateBank(symbols=symbols, means=np.stack(means), scale=scale,
                        sil_index=len(symbols) - 1, temperature=temperature,
                        spec_centroid=np.asarray(spec_centroid),
                        spec_rolloff=np.asarray(spec_rolloff))
