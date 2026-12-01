"""船体检测报告合成与窗口化样本构造（业务要求 3）。

报告结构::

    全局摘要段：<GLOBAL> <RUST|CRACK|COATING_PEEL> ...  （跨段落事件锚点）
    若干舱室/焊缝段落：<PARA> + 舱室/焊缝/测厚/影像描述 + 缺陷关键词

缺陷事件标签不能只看缺陷关键词本身：被 ``<NO>/<NOT_FOUND>`` 否定的缺陷
不构成事件，模型必须结合上下文判断，从而让“跨段落连接”真正影响抽取质量。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .vocab import (
    BOUNDARY,
    BOUNDARY_ID,
    CABIN_TOKENS,
    DEFECT_IDS,
    DEFECT_KEYWORDS,
    DEFECT_LABEL_IDS,
    DEFECT_TOKEN_LABEL,
    GLOBAL,
    GLOBAL_ID,
    LABEL2ID,
    NEGATION_IDS,
    NEGATION_TOKENS,
    PAD_ID,
    THICKNESS_TOKENS,
    TOKEN2ID,
    LABEL_TYPE,
    WELD_TOKENS,
)
from ..utils.errors import E_EMPTY_PARAGRAPH, E_NO_DEFECT_TOKEN, E_REPORT_TOO_LONG, fail


@dataclass
class Report:
    report_id: str
    paragraphs: list[list[str]]
    events: list[dict] = field(default_factory=list)   # 去重后的真实缺陷事件

    def all_tokens(self) -> list[str]:
        tokens: list[str] = []
        for para in self.paragraphs:
            tokens.append(BOUNDARY)
            tokens.extend(para)
        return tokens


def build_reports(n_reports: int, seed: int, min_paras: int = 6,
                  max_paras: int = 14) -> list[Report]:
    """固定种子构造多份长报告，并生成段落级缺陷事件。"""
    rng = np.random.default_rng(seed)
    reports: list[Report] = []
    for rid in range(n_reports):
        n_paras = int(rng.integers(min_paras, max_paras + 1))
        paragraphs: list[list[str]] = []
        events: list[dict] = []

        # 全局摘要：锚定 1~2 个真实缺陷类型
        anchored = list(rng.choice(DEFECT_KEYWORDS, size=min(2, len(DEFECT_KEYWORDS)),
                                   replace=False))
        header = [GLOBAL] + list(anchored)
        paragraphs.append(header)
        anchored_types = set(DEFECT_IDS)

        for pid in range(1, n_paras + 1):
            para = [
                str(rng.choice(CABIN_TOKENS)),
                str(rng.choice(WELD_TOKENS)),
                str(rng.choice(THICKNESS_TOKENS)),
                str(rng.choice(["<IMAGE>", "<NORMAL_DESC>", "<NORMAL_DESC>"])),
            ]
            # 约 20% 段落为纯常规描述，不出现缺陷关键词，
            # 用于覆盖“全为普通描述而无缺陷令牌”的窗口场景
            if rng.random() < 0.2:
                paragraphs.append(para)
                continue
            defect_tok = str(rng.choice(DEFECT_KEYWORDS))
            negated = bool(rng.random() < 0.45)
            if negated:
                para.append(str(rng.choice(NEGATION_TOKENS)))
                para.append(defect_tok)
            else:
                para.append(defect_tok)
                defect_id = TOKEN2ID[defect_tok]
                if defect_id in anchored_types:
                    events.append({
                        "report_id": rid,
                        "paragraph": pid,
                        "type": DEFECT_TOKEN_LABEL[defect_id],
                    })
            paragraphs.append(para)
        reports.append(Report(f"R{rid:03d}", paragraphs, events))
    return reports


@dataclass
class Window:
    report_id: str
    window_id: str
    token_ids: np.ndarray            # (L,) 含 GLOBAL/边界/填充
    labels: np.ndarray               # (L,)
    attention_mask: np.ndarray       # (L,) 1=真实令牌 0=PAD
    boundary_pos: np.ndarray         # 段落边界位置
    para_of_pos: np.ndarray          # 每个序列位置所属的报告段落索引（GLOBAL=0）
    defect_pos: np.ndarray           # 缺陷关键词令牌位置（无论是否被否定）
    global_pos: np.ndarray
    event_keys: set                  # 该窗口覆盖的去重事件键
    has_defect_token: bool


def _encode_paragraphs(paragraphs: list[list[str]]):
    tokens: list[str] = []
    para_start: list[int] = []
    for para in paragraphs:
        if len(para) == 0:
            raise fail(E_EMPTY_PARAGRAPH, "空段落无法编码")
        para_start.append(len(tokens))
        tokens.append(BOUNDARY)
        tokens.extend(para)
    ids = np.array([TOKEN2ID[t] for t in tokens], dtype=np.int64)
    return ids, para_start, tokens


def _event_label_for(tokens: list[str], pos: int, anchored: set[int]) -> int:
    """缺陷关键词位置的标签：被否定或非摘要锚定类型 -> O，否则 B-xxx。"""
    token_id = TOKEN2ID[tokens[pos]]
    # 前一个令牌是否为否定词
    if pos > 0 and TOKEN2ID[tokens[pos - 1]] in NEGATION_IDS:
        return LABEL2ID["O"]
    if token_id not in anchored:
        return LABEL2ID["O"]
    return DEFECT_TOKEN_LABEL[token_id]


def windowize_report(report: Report, window_len: int, stride: int,
                     max_tokens: int = 4096) -> list[Window]:
    """按重叠窗口把一份报告切成长度一致的序列。

    每个窗口以一个 :data:`GLOBAL` 令牌开头（全局摘要的副本），随后滑动覆盖
    正文；同一缺陷事件在重叠窗口中通过 ``(report_id, paragraph, type)``
    事件键去重，只计一次。
    """
    full_ids, para_start, tokens = _encode_paragraphs(report.paragraphs)
    if len(full_ids) > max_tokens:
        raise fail(
            E_REPORT_TOO_LONG,
            f"报告 {report.report_id} 令牌数 {len(full_ids)} > max_tokens {max_tokens}",
        )

    # 摘要锚定的缺陷类型（来自首段 GLOBAL 行）：仍保留在每窗 GLOBAL 令牌中，
    # 作为跨段落全局连接的载体；事件标签规则为“缺陷关键词未被否定”
    anchored = set(DEFECT_IDS)
    event_by_para = {(e["paragraph"], e["type"]): e for e in report.events}

    # 正文去掉首段摘要本身，摘要信息通过每窗 GLOBAL 令牌注入
    body_start = 1 + len(report.paragraphs[0])
    body_ids = full_ids[body_start:]
    body_offset = body_start
    usable = window_len - 1  # 留给 GLOBAL
    windows: list[Window] = []
    starts = list(range(0, max(1, len(body_ids)), stride))

    for wid, start in enumerate(starts):
        seg = body_ids[start:start + usable]
        if len(seg) == 0:
            break
        token_ids = np.full(window_len, PAD_ID, dtype=np.int64)
        labels = np.full(window_len, LABEL2ID["O"], dtype=np.int64)
        attn = np.zeros(window_len, dtype=np.int64)

        token_ids[0] = GLOBAL_ID
        attn[0] = 1
        token_ids[1:1 + len(seg)] = seg
        attn[1:1 + len(seg)] = 1

        boundary_pos = [0]
        para_of_pos = np.zeros(window_len, dtype=np.int64)
        defect_pos = []
        current_para = -1   # 尚未进入任何正文段落；GLOBAL/前导位置记 0 且标签为 O
        for local in range(len(seg)):
            global_pos_idx = body_offset + start + local
            seq_pos = local + 1
            if tokens[global_pos_idx] == BOUNDARY:
                boundary_pos.append(seq_pos)
                current_para = sum(
                    1 for p in para_start if p <= global_pos_idx
                ) - 1
            para_of_pos[seq_pos] = max(current_para, 0)
            if token_ids[seq_pos] in DEFECT_IDS:
                defect_pos.append(seq_pos)
                if current_para >= 1:
                    labels[seq_pos] = _event_label_for(
                        tokens, global_pos_idx, anchored
                    )

        # 窗口覆盖到的去重事件
        covered_paras = {
            pi for _, pi in _covered_paragraphs(
                tokens, body_offset, start, len(seg), para_start
            )
        }
        event_keys = set()
        for (para_idx, lab_type), ev in event_by_para.items():
            if para_idx in covered_paras:
                event_keys.add(
                    (report.report_id, para_idx, LABEL_TYPE[int(lab_type)])
                )

        has_defect = len(defect_pos) > 0
        windows.append(Window(
            report_id=report.report_id,
            window_id=f"{report.report_id}-W{wid:02d}",
            token_ids=token_ids,
            labels=labels,
            attention_mask=attn,
            boundary_pos=np.array(boundary_pos, dtype=np.int64),
            para_of_pos=para_of_pos,
            defect_pos=np.array(defect_pos, dtype=np.int64),
            global_pos=np.array([0], dtype=np.int64),
            event_keys=event_keys,
            has_defect_token=has_defect,
        ))
    return windows


def _covered_paragraphs(tokens, body_offset, start, seg_len, para_start):
    result = []
    for local in range(seg_len):
        global_pos_idx = body_offset + start + local
        if tokens[global_pos_idx] == BOUNDARY:
            # 边界后的内容属于第几个段落：统计此前边界数
            para_idx = sum(1 for p in para_start if p <= global_pos_idx) - 1
            result.append((local, para_idx))
    return result


def build_window_dataset(reports: list[Report], window_len: int, stride: int,
                         max_tokens: int = 4096,
                         allow_no_defect: bool = True) -> list[Window]:
    """构造全部窗口；无缺陷令牌窗口默认保留并打诊断标记。"""
    windows: list[Window] = []
    no_defect_count = 0
    for report in reports:
        for win in windowize_report(report, window_len, stride, max_tokens):
            if not win.has_defect_token:
                no_defect_count += 1
                if not allow_no_defect:
                    raise fail(E_NO_DEFECT_TOKEN, f"窗口 {win.window_id} 无缺陷标记令牌")
            windows.append(win)
    WindowBuildDiagnostic.last_no_defect_windows = no_defect_count
    return windows


class WindowBuildDiagnostic:
    """最近一次数据集构造的诊断计数（如无缺陷窗口数量）。"""

    last_no_defect_windows = 0
