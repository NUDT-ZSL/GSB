"""Forced phoneme alignment by segmental Viterbi dynamic programming.

The target transcript is expanded to a phoneme sequence with the dictionary.
Within the detected speech-frame span the decoder finds the optimal partition
into target-phone segments and inter-phone gaps:

* phone segment cost  : sum of frame-level template distances to the phone;
* duration prior      : squared deviation from the class-typical duration
                        (stops short, fricatives/affricates/complex finals
                        longer) — a weak length model, not a hard constraint;
* gap cost            : per-frame silence-template distance, or the nearest
                        phone template plus an insertion penalty, so pauses
                        and inserted phones are both allowed;
* leading/trailing gaps are handled by prefix costs.

The result gives every target phone's frame and sample boundaries.  Boundaries
are checked to be strictly increasing and inside the VAD speech span; any
failure returns a structured, recording-locatable error.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from . import PLOSIVE_PHONES
from .features import FrameFeatures
from .phoneme_model import AFFRICATE_SPECS, FRICATIVE_SPECS, TemplateBank
from .vad import VadResult


@dataclass(frozen=True)
class PhoneBoundary:
    index: int
    symbol: str
    word: str
    word_index: int
    syllable_index: int
    component: str
    tone: int
    start_frame: int
    end_frame_exclusive: int
    start_sample: int
    end_sample: int


@dataclass
class AlignmentResult:
    recording_id: str
    ok: bool
    phones: list[PhoneBoundary] = field(default_factory=list)
    speech_span_samples: tuple[int, int] | None = None
    error_code: str | None = None
    error_message: str | None = None

    def to_dict(self) -> dict:
        return {
            "recording_id": self.recording_id,
            "ok": self.ok,
            "error_code": self.error_code,
            "error_message": self.error_message,
            "speech_span_samples": list(self.speech_span_samples) if self.speech_span_samples else None,
            "phones": [p.__dict__ for p in self.phones],
        }


# Class-typical phone durations in seconds (matches the constructor's slot model).
_DURATION_SECONDS = {
    "stop": 0.105,
    "affricate": 0.150,
    "fricative": 0.130,
    "sonorant": 0.105,
    "vowel_short": 0.170,
    "vowel_long": 0.210,
}
_SONORANTS = frozenset({"m", "n", "l", "r", "y", "w"})


def expected_duration_frames(symbol: str, sample_rate: int, frame_shift: int) -> int:
    if symbol in PLOSIVE_PHONES:
        secs = _DURATION_SECONDS["stop"]
    elif symbol in AFFRICATE_SPECS:
        secs = _DURATION_SECONDS["affricate"]
    elif symbol in FRICATIVE_SPECS:
        secs = _DURATION_SECONDS["fricative"]
    elif symbol in _SONORANTS:
        secs = _DURATION_SECONDS["sonorant"]
    else:
        secs = _DURATION_SECONDS["vowel_short"] if len(symbol) <= 2 else _DURATION_SECONDS["vowel_long"]
    return max(3, int(round(secs * sample_rate / frame_shift)))


def _speech_centered_mfcc(feat: FrameFeatures, vad: VadResult) -> np.ndarray:
    if vad.mask.any():
        mean = feat.mfcc[vad.mask].mean(axis=0, keepdims=True)
    else:
        mean = feat.mfcc.mean(axis=0, keepdims=True)
    return feat.mfcc - mean


def align_recording(recording_id: str, feat: FrameFeatures, vad: VadResult,
                    bank: TemplateBank, tokens: list,
                    *, duration_weight: float = 0.8,
                    insertion_penalty: float = 0.8) -> AlignmentResult:
    if not vad.segments:
        return AlignmentResult(
            recording_id=recording_id, ok=False, error_code="ALIGN_NO_SPEECH",
            error_message=f"{recording_id}: VAD detected no effective speech segment; "
                           f"cannot force-align {len(tokens)} phonemes")
    if len(tokens) == 0:
        return AlignmentResult(
            recording_id=recording_id, ok=False, error_code="ALIGN_EMPTY_PHONE_SEQUENCE",
            error_message=f"{recording_id}: dictionary expansion produced no phonemes")

    cmf = _speech_centered_mfcc(feat, vad)
    costs_all = bank.frame_costs(cmf)  # (T, K_bank)
    bank_index = {symbol: i for i, symbol in enumerate(bank.symbols)}
    sil_idx = bank.sil_index
    for tok in tokens:
        if tok.symbol not in bank_index:
            return AlignmentResult(
                recording_id=recording_id, ok=False, error_code="ALIGN_UNKNOWN_PHONE",
                error_message=f"{recording_id}: phone {tok.symbol!r} has no template")

    f_lo = vad.segments[0].start_frame
    f_hi = min(feat.n_frames - 1, vad.segments[-1].end_frame)
    if f_hi <= f_lo:
        return AlignmentResult(
            recording_id=recording_id, ok=False, error_code="ALIGN_BAD_SPAN",
            error_message=f"{recording_id}: invalid alignment frame span [{f_lo}, {f_hi}]")

    local_cost = costs_all[f_lo:f_hi + 1]          # (T, K_bank)
    t_frames = local_cost.shape[0]                 # local frames 0..T-1; boundaries 0..T
    phone_bank_idx = [bank_index[tok.symbol] for tok in tokens]
    expected = [expected_duration_frames(tok.symbol, feat.sample_rate, feat.frame_shift)
                for tok in tokens]

    # Per-frame gap cost: silence template, or nearest phone + insertion penalty.
    sil_cost = local_cost[:, sil_idx]
    nearest_phone_cost = local_cost[:, :sil_idx].min(axis=1)
    gap_frame_cost = np.minimum(sil_cost, nearest_phone_cost + insertion_penalty)
    gap_prefix = np.concatenate([[0.0], np.cumsum(gap_frame_cost)])  # PG[t] for [0,t)

    # Phone frame-cost prefix sums: pc[i][e] = cost of phone i over local [0,e).
    phone_prefix = []
    for idx in phone_bank_idx:
        phone_prefix.append(np.concatenate([[0.0], np.cumsum(local_cost[:, idx])]))

    k_phone = len(tokens)
    inf = np.inf
    dp = gap_prefix.copy()          # dp_0[s] = leading gap cost [0,s)
    bp_start: list[np.ndarray] = []  # bp_start[i][e] = start frame u of phone i ending at e
    bp_prev: list[np.ndarray] = []   # bp_prev[i][u] = best previous boundary s for prefix-min at u
    min_lengths = [max(3, int(round(0.6 * d))) for d in expected]

    for i in range(k_phone):
        # prefix_min[u] = min_{s<=u} (dp[s] - PG[s]); track argmin s
        adjusted = dp - gap_prefix
        prefix_min = np.empty(t_frames + 1)
        prefix_arg = np.zeros(t_frames + 1, dtype=np.int64)
        running = inf
        running_arg = 0
        for u in range(t_frames + 1):
            if adjusted[u] < running:
                running = adjusted[u]
                running_arg = u
            prefix_min[u] = running
            prefix_arg[u] = running_arg

        pc = phone_prefix[i]
        d_expected = expected[i]
        new_dp = np.full(t_frames + 1, inf)
        start_choice = np.full(t_frames + 1, -1, dtype=np.int64)
        u_grid = np.arange(t_frames + 1)
        for e in range(1, t_frames + 1):
            u_max = e - min_lengths[i]
            if u_max < 0:
                continue
            u = u_grid[:u_max + 1]
            length = e - u
            duration_penalty = duration_weight * (length - d_expected) ** 2 / np.maximum(d_expected, 1)
            candidates = (prefix_min[u] + gap_prefix[u] - pc[u]
                           + duration_penalty)
            best_u = int(np.argmin(candidates))
            u_best = int(u[best_u])
            new_dp[e] = pc[e] + float(candidates[best_u])
            start_choice[e] = u_best
        dp = new_dp
        bp_start.append(start_choice)
        bp_prev.append(prefix_arg)

    # Allow a trailing gap from the final phone end e to T.
    final_costs = dp + (gap_prefix[t_frames] - gap_prefix)
    e_last = int(np.argmin(final_costs[1:])) + 1
    if not np.isfinite(dp[e_last]):
        return AlignmentResult(
            recording_id=recording_id, ok=False, error_code="ALIGN_VITERBI_FAILED",
            error_message=f"{recording_id}: segmental DP found no finite path")

    # Backtrack phone segments.
    segments: list[tuple[int, int, int]] = []  # (phone index, u, e) local
    e = e_last
    for i in range(k_phone - 1, -1, -1):
        u = int(bp_start[i][e])
        if u < 0 or u >= e:
            return AlignmentResult(
                recording_id=recording_id, ok=False, error_code="ALIGN_BACKTRACE_FAILED",
                error_message=f"{recording_id}: invalid backpointer for phone {i} at end {e}")
        segments.append((i, u, e))
        e = int(bp_prev[i][u])
    segments.reverse()

    span_start = vad.segments[0].start_sample
    span_end = vad.segments[-1].end_sample
    boundaries: list[PhoneBoundary] = []
    for phone_i, u_local, e_local in segments:
        tok = tokens[phone_i]
        start_frame = f_lo + u_local
        end_frame_excl = f_lo + e_local
        if start_frame >= end_frame_excl:
            return AlignmentResult(
                recording_id=recording_id, ok=False, error_code="ALIGN_EMPTY_SEGMENT",
                error_message=f"{recording_id}: phone {tok.symbol!r} segment has no frames")
        boundaries.append(PhoneBoundary(
            index=tok.index, symbol=tok.symbol, word=tok.word,
            word_index=tok.word_index, syllable_index=tok.syllable_index,
            component=tok.component, tone=tok.tone,
            start_frame=start_frame, end_frame_exclusive=end_frame_excl,
            start_sample=start_frame * feat.frame_shift,
            end_sample=end_frame_excl * feat.frame_shift))

    for prev, cur in zip(boundaries, boundaries[1:]):
        if cur.start_frame < prev.end_frame_exclusive:
            return AlignmentResult(
                recording_id=recording_id, ok=False, error_code="ALIGN_NON_MONOTONIC",
                error_message=f"{recording_id}: phoneme boundaries overlap at indices "
                              f"{prev.index},{cur.index}")
    for b in boundaries:
        if b.start_sample < span_start - feat.frame_shift or b.end_sample > span_end + feat.frame_length:
            return AlignmentResult(
                recording_id=recording_id, ok=False, error_code="ALIGN_OUT_OF_SEGMENT",
                error_message=f"{recording_id}: phone {b.index} {b.symbol} boundaries "
                              f"[{b.start_sample},{b.end_sample}] outside speech span "
                              f"[{span_start},{span_end}]")

    return AlignmentResult(
        recording_id=recording_id, ok=True, phones=boundaries,
        speech_span_samples=(span_start, span_end))
