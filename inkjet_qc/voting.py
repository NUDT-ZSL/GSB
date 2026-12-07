"""连续多帧解码结果的逐字符投票合并。"""

from .alignment import _needleman_wunsch


def _normalize_lengths(frame_decodes):
    texts = [item["text"] for item in frame_decodes]
    target_len = max(len(text) for text in texts)
    reference = max(texts, key=len)
    aligned = []
    for item in frame_decodes:
        if len(item["text"]) == target_len:
            aligned.append(list(item["text"]))
            continue
        pairs = _needleman_wunsch(item["text"], reference)
        row = []
        for decoded_char, reference_char, _, _ in pairs:
            row.append(decoded_char if decoded_char is not None else reference_char)
        if len(row) > target_len:
            row = row[:target_len]
        while len(row) < target_len:
            row.append(reference[len(row)])
        aligned.append(row)
    return aligned, target_len


def vote_frames(frame_decodes, batch_id=None):
    if not isinstance(frame_decodes, list) or not frame_decodes:
        from .errors import E_FRAME_INVALID, InkjetQCError

        raise InkjetQCError(E_FRAME_INVALID, "投票至少需要一帧解码结果")

    aligned_rows, target_len = _normalize_lengths(frame_decodes)
    max_len = target_len
    final_chars = []
    position_details = []

    for position in range(max_len):
        tally = {}
        votes = []
        for frame_index, item in enumerate(frame_decodes):
            if position >= len(aligned_rows[frame_index]):
                continue
            char = aligned_rows[frame_index][position]
            confidence = (
                item["characters"][position]["confidence"]
                if position < len(item["characters"])
                else 0.3
            )
            entry = tally.setdefault(
                char,
                {"char": char, "votes": 0, "confidence_weight": 0.0, "frame_indices": []},
            )
            entry["votes"] += 1
            entry["confidence_weight"] += confidence
            entry["frame_indices"].append(frame_index)
            votes.append({"frame_index": frame_index, "char": char, "confidence": confidence})

        ranked = sorted(
            tally.values(),
            key=lambda entry: (
                entry["votes"],
                round(entry["confidence_weight"], 6),
                -ord(entry["char"]),
            ),
            reverse=True,
        )
        winner = ranked[0]
        tie = len(ranked) > 1 and ranked[1]["votes"] == winner["votes"]
        final_chars.append(winner["char"])
        position_details.append(
            {
                "char_index": position,
                "winner": winner["char"],
                "tie_broken_by_confidence": tie,
                "candidates": [
                    {
                        "char": entry["char"],
                        "votes": entry["votes"],
                        "confidence_weight": round(entry["confidence_weight"], 5),
                        "frame_indices": entry["frame_indices"],
                    }
                    for entry in ranked
                ],
                "frame_votes": votes,
            }
        )

    final_text = "".join(final_chars)
    divergent_frames = []
    for frame_index, item in enumerate(frame_decodes):
        diff_positions = [
            position
            for position, char in enumerate(item["text"])
            if position < len(final_text) and char != final_text[position]
        ]
        length_diff = len(item["text"]) != len(final_text)
        if diff_positions or length_diff:
            divergent_frames.append(
                {
                    "frame_index": frame_index,
                    "text": item["text"],
                    "divergent_positions": diff_positions,
                    "length_difference": len(item["text"]) - len(final_text),
                }
            )

    frame_summary = [
        {
            "frame_index": index,
            "text": item["text"],
            "score": item["score"],
            "mean_confidence": round(
                sum(char["confidence"] for char in item["characters"]) / max(len(item["characters"]), 1),
                5,
            ),
        }
        for index, item in enumerate(frame_decodes)
    ]
    return {
        "batch_id": batch_id,
        "final_text": final_text,
        "frame_count": len(frame_decodes),
        "position_votes": position_details,
        "frame_vote_summary": frame_summary,
        "divergent_frames": divergent_frames,
    }
