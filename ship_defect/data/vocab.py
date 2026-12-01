"""固定词表与缺陷类型定义。

合成报告用词表令牌表示，避免对外部分词器/数据集的依赖。
"""

from __future__ import annotations

# ---- 令牌（字符串词表，索引即 token id） ----
PAD = "<PAD>"
GLOBAL = "<GLOBAL>"          # 全局摘要令牌：每个窗口都保留，维持跨段落连接
BOUNDARY = "<PARA>"          # 段落（舱室/焊缝）边界标记

CABIN_TOKENS = ["<CABIN_1>", "<CABIN_2>", "<CABIN_3>", "<CABIN_4>"]
WELD_TOKENS = ["<WELD_A>", "<WELD_B>", "<WELD_C>"]
THICKNESS_TOKENS = ["<THICK_OK>", "<THICK_LOW>"]
IMAGE_TOKENS = ["<IMAGE>", "<NORMAL_DESC>"]
DEFECT_KEYWORDS = ["<RUST>", "<CRACK>", "<COATING_PEEL>"]
NEGATION_TOKENS = ["<NO>", "<NOT_FOUND>"]

DEFECT_TYPES = {
    "<RUST>": "RUST",
    "<CRACK>": "CRACK",
    "<COATING_PEEL>": "COATING_PEEL",
}

VOCAB = (
    [PAD, GLOBAL, BOUNDARY]
    + CABIN_TOKENS
    + WELD_TOKENS
    + THICKNESS_TOKENS
    + IMAGE_TOKENS
    + DEFECT_KEYWORDS
    + NEGATION_TOKENS
)
TOKEN2ID = {tok: idx for idx, tok in enumerate(VOCAB)}
PAD_ID = TOKEN2ID[PAD]
GLOBAL_ID = TOKEN2ID[GLOBAL]
BOUNDARY_ID = TOKEN2ID[BOUNDARY]
DEFECT_IDS = [TOKEN2ID[t] for t in DEFECT_KEYWORDS]
NEGATION_IDS = [TOKEN2ID[t] for t in NEGATION_TOKENS]

# ---- 序列标注标签 ----
LABELS = ["O", "B-RUST", "B-CRACK", "B-COATING_PEEL"]
LABEL2ID = {lab: idx for idx, lab in enumerate(LABELS)}
ID2LABEL = {idx: lab for lab, idx in LABEL2ID.items()}
DEFECT_LABEL_IDS = [LABEL2ID[f"B-{t}"] for t in ("RUST", "CRACK", "COATING_PEEL")]

# 缺陷令牌 -> 标签 id
DEFECT_TOKEN_LABEL = {
    TOKEN2ID["<RUST>"]: LABEL2ID["B-RUST"],
    TOKEN2ID["<CRACK>"]: LABEL2ID["B-CRACK"],
    TOKEN2ID["<COATING_PEEL>"]: LABEL2ID["B-COATING_PEEL"],
}

# 标签 id -> 事件类型
LABEL_TYPE = {
    LABEL2ID["B-RUST"]: "RUST",
    LABEL2ID["B-CRACK"]: "CRACK",
    LABEL2ID["B-COATING_PEEL"]: "COATING_PEEL",
}

VOCAB_SIZE = len(VOCAB)
NUM_LABELS = len(LABELS)
