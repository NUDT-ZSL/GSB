"""可调参数与法律连接词优先序。

所有阈值集中在此，保证连贯得分等解析式结果可复算。
"""

# 三类线索的基础权重
WEIGHT_ANAPHORA = 3.0
WEIGHT_CONNECTIVE = 2.0
WEIGHT_SHARED_TERM = 0.5

# 结构先验：条项编号升序的衔接奖励，逆序惩罚，同条项内句序弱奖励
WEIGHT_ITEM_ORDER = 2.0
WEIGHT_INTRA_ITEM = 0.05
# 修订语境：删除句沉底、未解析回指句靠后的位次奖励强度
WEIGHT_REVISION_MARK = 1.2
# 全局位次稠密弱奖励（顺位次的任意句对），保证条项块连续且不压过真实线索
WEIGHT_GLOBAL_ORDER = 0.45
PENALTY_GLOBAL_REVERSE = 1.5

# 回指可靠度折扣
RELIABILITY_RESOLVED = 1.0       # 同条项窗口内明确解析
RELIABILITY_CROSS_ITEM = 0.35    # 跨条项的不可靠回指，不得作为强边

# 回指先行语候选窗口（同条项下，取锚点前后的句子数）
ANAPHORA_WINDOW = 4

# 歧义判定：两条候选边权重差占最大边权重的比例不超过该阈值即视为接近
AMBIGUITY_RATIO = 0.15

# 精确 Held-Karp 求解的句子数上限；超过则回退贪心启发式
EXACT_LIMIT = 16

# 句末/分句标点
SENTENCE_DELIMITERS = "。！？；!?;"

# 连接词类型优先序：序号越小优先级越高，用于同权重路径的确定性裁决
CONNECTIVE_PRIORITY = {
    "condition": 1,      # 但书/条件：但是、但、除……外、但书
    "sequence": 2,       # 承接：首先、其次、然后、最后、前项、后项
    "addition": 3,       # 递进：并且、此外、同时、而且
    "concession": 4,     # 让步：虽然、尽管
    "causal": 5,         # 因果：因此、所以、故
    "conclusion": 6,     # 总结：综上、因此（总括）、总之
    "other": 9,
}

# 连接词表面形式 -> 规范类型
CONNECTIVE_FORMS = {
    "但是": "condition",
    "但": "condition",
    "除外": "condition",
    "除": "condition",
    "首先": "sequence",
    "其次": "sequence",
    "然后": "sequence",
    "最后": "sequence",
    "前项": "sequence",
    "后项": "sequence",
    "并且": "addition",
    "此外": "addition",
    "同时": "addition",
    "而且": "addition",
    "虽然": "concession",
    "尽管": "concession",
    "因此": "causal",
    "所以": "causal",
    "故": "causal",
    "综上": "conclusion",
    "总之": "conclusion",
}

# 引用缩写正则模式（按顺序尝试），分组见 references.py
REFERENCE_PATTERNS = [
    ("prev_item", r"前条"),
    ("self_item", r"本条第([一二三四五六七八九十百零0-9]+)项"),
    ("self_item_general", r"本条"),
    ("demonstrative_item", r"该[条款项]"),
    ("demonstrative_para", r"前述[条款项]"),
]

# 中文数字
CN_DIGITS = {
    "零": 0, "一": 1, "二": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}

# 修订标记，切句前剥除
REVISION_MARKS = [
    "【删除】", "【新增】", "【修改】", "【保留】",
    "[删除]", "[新增]", "[修改]",
]

# 非术语功能词与程式化表达：用于切分未登录串，本身不打术语/OOV 标签
FUNCTION_WORDS = [
    "应当", "依法", "如实", "当场", "或者", "并且", "同时", "此外",
    "予以", "不得", "可以", "需要", "全部", "内容", "规定", "法定",
    "形式", "齐全", "符合", "提交", "告知", "一次", "五日", "日内",
    "情况", "实施", "公开", "记录", "建立", "开展", "承担", "违反",
    "另有", "三年", "五年", "被许可人", "社会",
]
