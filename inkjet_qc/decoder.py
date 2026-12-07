"""前向递进 CTC 束搜索解码：空白折叠、重复合并、备选路径与歧义记录。"""

import math
from dataclasses import dataclass, field

import numpy as np

from .errors import E_BEAM_INVALID, InkjetQCError


@dataclass
class Beam:
    merged: tuple
    last_label: int
    log_prob: float
    path: list = field(default_factory=list)

    @property
    def key(self):
        return (self.merged, self.last_label)


def _extend(beam, label, blank_index, log_prob):
    if label == blank_index:
        return Beam(beam.merged, blank_index, beam.log_prob + log_prob, beam.path + [(label, len(beam.path))])
    if beam.last_label == label:
        return Beam(beam.merged, label, beam.log_prob + log_prob, beam.path + [(label, len(beam.path))])
    return Beam(
        beam.merged + (label,),
        label,
        beam.log_prob + log_prob,
        beam.path + [(label, len(beam.path))],
    )


def prefix_beam_search(matrix, labels, blank_index, beam_width=5):
    if not isinstance(beam_width, int) or isinstance(beam_width, bool) or beam_width < 1:
        raise InkjetQCError(E_BEAM_INVALID, f"解码路径数必须是正整数，收到 {beam_width!r}")
    log_matrix = np.log(np.clip(matrix, 1e-12, 1.0))
    beams = {(tuple(), blank_index): Beam((), blank_index, 0.0, [])}
    history = []

    for t in range(log_matrix.shape[0]):
        candidates = {}
        top_labels = np.argpartition(log_matrix[t], -min(beam_width + 2, len(labels)))[
            -(beam_width + 2) :
        ]
        for beam in beams.values():
            for label in top_labels:
                label = int(label)
                nxt = _extend(beam, label, blank_index, float(log_matrix[t, label]))
                if nxt.key in candidates:
                    old = candidates[nxt.key]
                    if nxt.log_prob > old.log_prob:
                        candidates[nxt.key] = nxt
                else:
                    candidates[nxt.key] = nxt
        ranked = sorted(candidates.values(), key=lambda item: item.log_prob, reverse=True)
        beams = {beam.key: beam for beam in ranked[:beam_width]}
        history.append(
            [
                {
                    "merged": "".join(labels[i] for i in beam.merged),
                    "last_label": labels[beam.last_label],
                    "score": round(beam.log_prob, 6),
                }
                for beam in ranked[:beam_width]
            ]
        )

    final_beams = sorted(beams.values(), key=lambda item: item.log_prob, reverse=True)
    distinct = {}
    for beam in final_beams:
        text = "".join(labels[i] for i in beam.merged)
        if text not in distinct:
            distinct[text] = beam
    distinct_beams = list(distinct.values())
    return distinct_beams[:beam_width], history


def _char_spans(best_beam, labels, blank_index):
    spans = []
    current = None
    for t, (label, _) in enumerate(best_beam.path):
        if label == blank_index:
            if current is not None:
                spans.append((current["label"], current["start"], t - 1))
                current = None
            continue
        if current is None:
            current = {"label": label, "start": t}
        elif label != current["label"]:
            spans.append((current["label"], current["start"], t - 1))
            current = {"label": label, "start": t}
    if current is not None:
        spans.append((current["label"], current["start"], len(best_beam.path) - 1))
    return spans


def _ambiguities(beams, labels, blank_index):
    result = []
    if len(beams) < 2:
        return result
    primary, secondary = beams[0], beams[1]
    if primary.merged == secondary.merged:
        return result
    short_len = min(len(primary.merged), len(secondary.merged))
    for pos in range(short_len):
        if primary.merged[pos] != secondary.merged[pos]:
            result.append(
                {
                    "char_index": pos,
                    "position_type": "split_merge_ambiguity",
                    "primary_char": labels[primary.merged[pos]],
                    "alternative_char": labels[secondary.merged[pos]],
                    "primary_text": "".join(labels[i] for i in primary.merged),
                    "alternative_text": "".join(labels[i] for i in secondary.merged),
                    "score_gap": round(primary.log_prob - secondary.log_prob, 6),
                }
            )
            break
    else:
        result.append(
            {
                "char_index": short_len,
                "position_type": "length_ambiguity",
                "primary_char": None,
                "alternative_char": None,
                "primary_text": "".join(labels[i] for i in primary.merged),
                "alternative_text": "".join(labels[i] for i in secondary.merged),
                "score_gap": round(primary.log_prob - secondary.log_prob, 6),
            }
        )

    primary_spans = _char_spans(primary, labels, blank_index)
    secondary_spans = _char_spans(secondary, labels, blank_index)
    for index, span in enumerate(primary_spans):
        if index >= len(secondary_spans):
            result[-1]["primary_timestep_span"] = [span[1], span[2]]
        elif span[0] != secondary_spans[index][0]:
            result[-1].setdefault("primary_timestep_span", [span[1], span[2]])
            result[-1]["alternative_timestep_span"] = [
                secondary_spans[index][1],
                secondary_spans[index][2],
            ]
    return result


def decode(matrix_bundle, beam_width=5, confidence_threshold=0.55):
    if not 0.0 < confidence_threshold <= 1.0:
        from .errors import E_THRESHOLD_INVALID

        raise InkjetQCError(
            E_THRESHOLD_INVALID, f"置信度阈值必须在 (0, 1] 内，收到 {confidence_threshold}"
        )
    matrix = matrix_bundle["matrix"]
    labels = matrix_bundle["labels"]
    blank_index = matrix_bundle["blank_index"]
    beams, history = prefix_beam_search(matrix, labels, blank_index, beam_width)
    best = beams[0]
    spans = _char_spans(best, labels, blank_index)

    characters = []
    for char_index, (label, start, end) in enumerate(spans):
        block = matrix[start : end + 1, :blank_index]
        mean_log = np.log(np.clip(block, 1e-12, 1.0)).mean(axis=0)
        order = np.argsort(mean_log)[::-1]
        top_label = int(order[0])
        second_label = int(order[1])
        exp_scores = np.exp(mean_log - mean_log.max())
        probs = exp_scores / exp_scores.sum()
        confidence = round(float(probs[top_label]), 5)
        characters.append(
            {
                "char_index": char_index,
                "char": labels[label],
                "confidence": confidence,
                "timestep_span": [int(start), int(end)],
                "second_choice": {
                    "char": labels[second_label],
                    "score": round(float(probs[second_label]), 5),
                },
                "low_confidence": bool(confidence < confidence_threshold),
                "confidence_threshold": confidence_threshold,
            }
        )

    return {
        "text": "".join(labels[label] for label, _, _ in spans),
        "score": round(best.log_prob, 6),
        "beam_width_used": beam_width,
        "characters": characters,
        "alternative_paths": [
            {
                "rank": rank,
                "text": "".join(labels[i] for i in beam.merged),
                "score": round(beam.log_prob, 6),
                "merged_rule": "blank_folding_and_repeat_merging",
            }
            for rank, beam in enumerate(beams)
        ],
        "ambiguities": _ambiguities(beams, labels, blank_index),
        "beam_history": history,
    }
