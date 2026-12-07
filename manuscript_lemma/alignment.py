"""按修改阶段与页序把转写词条对齐到版本描述。"""


def align_tokens(tokens, versions):
    index = {}
    for entry in versions:
        index.setdefault((entry["stage"], entry["page"]), []).append(entry)
    for bucket in index.values():
        bucket.sort(key=lambda item: item["slot"])

    aligned = []
    unaligned = []
    cursor = {}
    for seq, token in enumerate(tokens, start=1):
        token_id = "T%03d" % seq
        if token["page"] is None:
            unaligned.append(_unaligned(token_id, token, "MISSING_PAGE"))
            continue
        bucket = index.get((token["stage"], token["page"]))
        if not bucket:
            unaligned.append(
                _unaligned(token_id, token, "PAGE_NOT_IN_VERSION")
            )
            continue
        position = cursor.get((token["stage"], token["page"]), 0)
        if position >= len(bucket):
            unaligned.append(_unaligned(token_id, token, "NO_SLOT"))
            continue
        entry = bucket[position]
        cursor[(token["stage"], token["page"])] = position + 1
        aligned.append(
            {
                "token_id": token_id,
                "line_no": token["line_no"],
                "source_lineno": token["source_lineno"],
                "stage": token["stage"],
                "page": token["page"],
                "slot": entry["slot"],
                "entry_id": entry["entry_id"],
                "version_lemma": entry["lemma"],
                "form": token["form"],
                "context": list(token["context"]),
            }
        )
    return aligned, unaligned


def _unaligned(token_id, token, reason):
    return {
        "token_id": token_id,
        "line_no": token["line_no"],
        "source_lineno": token["source_lineno"],
        "stage": token["stage"],
        "page": token["page"] if token["page"] is not None else "",
        "slot": "",
        "entry_id": "",
        "version_lemma": "",
        "form": token["form"],
        "context": list(token["context"]),
        "align_status": "unaligned",
        "align_reason": reason,
    }

