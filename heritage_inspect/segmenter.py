"""分句边界核对：重新切分结果与原记录分句标注的差异比对。"""

from .textmap import TextMap, split_sentences


def resegment(raw_text, boundary_punct):
    text_map = TextMap(raw_text)
    sentences = split_sentences(text_map, boundary_punct)
    return text_map, sentences


def compare_annotation(raw_text, sentences, annotation, boundary_punct):
    """比对重新切分与人工分句标注，逐句列出差异区间。

    比对对象是去除空白后的分句文本序列；同时给出各自的原始字符区间，
    便于定位换行与多余空白造成的边界偏差。
    """
    text_map = TextMap(raw_text)
    annotated = _normalize_annotation(annotation, text_map, boundary_punct)
    differences = []
    max_len = max(len(sentences), len(annotated))
    for index in range(max_len):
        actual = sentences[index] if index < len(sentences) else None
        expected = annotated[index] if index < len(annotated) else None
        if actual and expected and actual["text"] == expected["text"]:
            if actual["raw_span"] != expected["raw_span"]:
                differences.append(
                    {
                        "order": index,
                        "status": "span_mismatch",
                        "actual": _compact(actual),
                        "annotation": expected,
                    }
                )
            continue
        differences.append(
            {
                "order": index,
                "status": "boundary_mismatch",
                "actual": _compact(actual),
                "annotation": expected,
            }
        )
    return {
        "annotated_sentence_count": len(annotated),
        "recomputed_sentence_count": len(sentences),
        "difference_count": len(differences),
        "differences": differences,
    }


def _compact(sentence):
    if sentence is None:
        return None
    return {
        "order": sentence["order"],
        "text": sentence["text"],
        "raw_span": sentence["raw_span"],
        "paragraph_id": sentence["paragraph_id"],
    }


def _normalize_annotation(annotation, text_map, boundary_punct):
    """把标注分句重新定位到当前原文；找不到时按标注文本给出空区间。"""
    normalized = []
    cursor = 0
    for order, item in enumerate(annotation.get("sentences", [])):
        text = "".join(char for char in item["text"] if not _is_blank(char))
        found = text_map.norm_text.find(text, cursor)
        if found < 0:
            normalized.append(
                {
                    "order": order,
                    "text": text,
                    "raw_span": {"start": None, "end": None},
                    "paragraph_id": None,
                }
            )
            continue
        end = found + len(text)
        normalized.append(
            {
                "order": order,
                "text": text,
                "raw_span": text_map.to_raw_span(found, end),
                "paragraph_id": text_map.paragraph_id_at(found),
            }
        )
        cursor = end
    return normalized


def _is_blank(char):
    return char in set(" \t\r\n\v\f　")
