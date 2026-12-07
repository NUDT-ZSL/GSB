"""解码字符串与报工字段的逐字符对齐与差异分类。"""

from .glyphs import ALPHABET

CONFUSABLE_PAIRS = {
    frozenset(("0", "8")),
    frozenset(("0", "6")),
    frozenset(("6", "8")),
    frozenset(("3", "9")),
    frozenset(("5", "6")),
    frozenset(("1", "7")),
    frozenset(("9", "8")),
    frozenset(("B", "8")),
    frozenset(("P", "9")),
    frozenset(("L", "1")),
    frozenset(("N", "0")),
}

MATCH = 2
MISMATCH = -1
GAP = -2


def _needleman_wunsch(decoded, reported):
    rows, cols = len(decoded) + 1, len(reported) + 1
    score = [[0] * cols for _ in range(rows)]
    for i in range(1, rows):
        score[i][0] = i * GAP
    for j in range(1, cols):
        score[0][j] = j * GAP
    for i in range(1, rows):
        for j in range(1, cols):
            sub = MATCH if decoded[i - 1] == reported[j - 1] else MISMATCH
            score[i][j] = max(
                score[i - 1][j - 1] + sub,
                score[i - 1][j] + GAP,
                score[i][j - 1] + GAP,
            )

    i, j = len(decoded), len(reported)
    pairs = []
    while i > 0 or j > 0:
        if i > 0 and j > 0:
            sub = MATCH if decoded[i - 1] == reported[j - 1] else MISMATCH
            if score[i][j] == score[i - 1][j - 1] + sub:
                pairs.append((decoded[i - 1], reported[j - 1], i - 1, j - 1))
                i -= 1
                j -= 1
                continue
        if i > 0 and score[i][j] == score[i - 1][j] + GAP:
            pairs.append((decoded[i - 1], None, i - 1, None))
            i -= 1
        else:
            pairs.append((None, reported[j - 1], None, j - 1))
            j -= 1
    pairs.reverse()
    return pairs


def _classify(decoded_char, reported_char):
    if decoded_char == reported_char:
        return "match"
    if decoded_char is None:
        return "missing_digit"
    if reported_char is None:
        return "extra_digit"
    if (
        decoded_char in ALPHABET
        and reported_char in ALPHABET
        and frozenset((decoded_char, reported_char)) in CONFUSABLE_PAIRS
    ):
        return "visual_confusion"
    return "position_shift"


def align_field(decoded, reported, field_name):
    pairs = _needleman_wunsch(decoded, reported)
    differences = []
    aligned_decoded, aligned_reported = [], []
    for pair_index, (decoded_char, reported_char, decoded_pos, reported_pos) in enumerate(pairs):
        kind = _classify(decoded_char, reported_char)
        aligned_decoded.append(decoded_char or "-")
        aligned_reported.append(reported_char or "-")
        if kind != "match":
            differences.append(
                {
                    "field": field_name,
                    "alignment_index": pair_index,
                    "type": kind,
                    "decoded_char": decoded_char,
                    "reported_char": reported_char,
                    "decoded_char_index": decoded_pos,
                    "reported_char_index": reported_pos,
                }
            )
    length_mismatch = len(decoded) != len(reported)
    return {
        "field": field_name,
        "decoded": decoded,
        "reported": reported,
        "aligned_decoded": "".join(aligned_decoded),
        "aligned_reported": "".join(aligned_reported),
        "length_mismatch": length_mismatch,
        "differences": differences,
        "verdict": "reject" if differences else "pass",
    }


def compare_report(decoded_text, reported_batch, reported_time):
    decoded_batch, decoded_time = split_fields(decoded_text)
    batch_result = align_field(decoded_batch, reported_batch, "batch")
    time_result = align_field(decoded_time, reported_time, "time")
    all_differences = batch_result["differences"] + time_result["differences"]
    return {
        "batch_result": batch_result,
        "time_result": time_result,
        "all_differences": all_differences,
        "verdict": "reject" if all_differences else "pass",
    }


def split_fields(text):
    if " " in text:
        parts = text.split(" ", 1)
        return parts[0], (parts[1] if len(parts) > 1 else "")
    colon = text.find(":")
    if colon >= 2:
        time_start = max(0, colon - 2)
        return text[:time_start], text[time_start:]
    return text, ""
