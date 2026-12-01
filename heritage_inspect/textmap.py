"""巡检原文归一化、段落识别与字符偏移映射。

巡检文本中存在换行、缩进、连续空格等排版噪声。本模块把原文折叠为
去除空白的规范文本，同时保留规范偏移到原始字符区间的双向映射，
使后续所有分句与提及偏移都不受换行与多余空白影响。
"""

WHITESPACE_CHARS = set(" \t\r\n\v\f　")


class TextMap:
    """保存规范文本与原始字符区间的对应关系。"""

    def __init__(self, raw_text):
        self.raw_text = raw_text
        self.norm_text = ""
        self._norm_to_raw = []
        self.paragraphs = []
        self._build()

    def _build(self):
        paragraph_index = -1
        paragraph_started = False
        paragraph_start = 0
        for raw_index, char in enumerate(self.raw_text):
            if char in WHITESPACE_CHARS:
                if char == "\n" and paragraph_started:
                    paragraph_started = False
                continue
            if not paragraph_started:
                paragraph_index += 1
                paragraph_start = len(self.norm_text)
                paragraph_started = True
                self.paragraphs.append(
                    {
                        "paragraph_id": paragraph_index,
                        "norm_start": paragraph_start,
                        "norm_end": None,
                    }
                )
            self._norm_to_raw.append(raw_index)
            self.norm_text += char
        if self.paragraphs:
            self.paragraphs[-1]["norm_end"] = len(self.norm_text)
        for paragraph in self.paragraphs[:-1]:
            paragraph["norm_end"] = self.paragraphs[
                paragraph["paragraph_id"] + 1
            ]["norm_start"]

    def paragraph_id_at(self, norm_pos):
        """返回规范偏移所在段落 id；越界时返回最后一个段落。"""
        for paragraph in self.paragraphs:
            if paragraph["norm_start"] <= norm_pos < paragraph["norm_end"]:
                return paragraph["paragraph_id"]
        return self.paragraphs[-1]["paragraph_id"] if self.paragraphs else 0

    def to_raw_span(self, norm_start, norm_end):
        """把规范文本的半开区间转换为原文的闭字符区间（1 基字符位）。"""
        if norm_start >= norm_end or not self._norm_to_raw:
            return {"start": None, "end": None}
        raw_start = self._norm_to_raw[norm_start]
        raw_end = self._norm_to_raw[norm_end - 1]
        return {"start": raw_start + 1, "end": raw_end + 1}

    def raw_slice(self, norm_start, norm_end):
        return self.norm_text[norm_start:norm_end]


def split_sentences(text_map, boundary_punct):
    """按全角/半角句读标点切分分句，保留句序与规范/原始字符区间。

    句末标点保留在分句内部，分句之间不重叠、不留空段。
    """
    boundary = set(boundary_punct)
    sentences = []
    text = text_map.norm_text
    start = 0
    order = 0
    for index, char in enumerate(text):
        if char in boundary:
            segment = text[start:index + 1]
            sentences.append(
                _make_sentence(order, start, index + 1, segment, text_map)
            )
            order += 1
            start = index + 1
    if start < len(text):
        segment = text[start:]
        sentences.append(
            _make_sentence(order, start, len(text), segment, text_map)
        )
    return sentences


def _make_sentence(order, norm_start, norm_end, segment, text_map):
    return {
        "order": order,
        "norm_start": norm_start,
        "norm_end": norm_end,
        "text": segment,
        "raw_span": text_map.to_raw_span(norm_start, norm_end),
        "paragraph_id": text_map.paragraph_id_at(norm_start),
    }
