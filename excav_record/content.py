"""Fixed field-note script used to synthesize the two benchmark batches.

The scripts deliberately contain every phenomenon called out in the task:
long silences, short multi-speaker answers, adjacent verbatim repetitions and
cross-segment repeated instructions.  The synthesizer records the exact
segment/sentence timing and repeat correspondence as ground truth.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Cue:
    speaker: str          # narrator | worker_a | worker_b
    text: str
    gap_ms: tuple[int, int]  # sampled silence before the segment, inclusive
    kind: str = "narration"  # narration | response | instruction | noisy
    noise: str = "ambient"   # ambient | site


SPEAKER_F0_HZ = {
    "narrator": 112.0,
    "worker_a": 192.0,
    "worker_b": 158.0,
}

SPEAKER_LABEL = {
    "narrator": "记录员（主讲）",
    "worker_a": "发掘工甲",
    "worker_b": "发掘工乙",
}


# Batch A: long-pause dominated.  Most narration chunks are separated by
# 1.2-2.8 s of silence; the repeated instruction D2 is an adjacent pair and
# D1 recurs much later across several segments.
LONG_PAUSE_SCRIPT: list[Cue] = [
    Cue("narrator", "探方T0102北部地层堆积已清理完成。", (400, 600)),
    Cue("narrator", "第一层为耕土层，土质疏松，厚约二十厘米。", (1500, 2000)),
    Cue("worker_a", "收到，厚度我记下来。", (800, 1100), kind="response"),
    Cue("narrator", "第二层是灰褐色黏土，包含少量夹砂陶片。", (1400, 1900)),
    Cue("worker_b", "明白，陶片我负责编号。", (600, 900), kind="response"),
    Cue("narrator", "请记录坐标，北纬三十四度二十分，东经一百零八度三十分。",
        (1200, 1600), kind="instruction"),
    Cue("narrator", "第二层下发现灰坑H1，坑口平面近椭圆形。", (2000, 2600)),
    Cue("worker_a", "灰坑H1口径有多大？", (700, 1000), kind="response"),
    Cue("narrator", "口径约一点二米，深度大约八十厘米。", (350, 500)),
    Cue("narrator", "H1内出土陶罐一件，器形完整，肩部饰绳纹。", (1500, 2000)),
    Cue("worker_b", "陶罐底部有什么纹饰？", (800, 1100), kind="response"),
    Cue("narrator", "底部饰席纹，腹径约二十五厘米。", (350, 500)),
    Cue("narrator", "注意分层记录，不要把耕土和黏土混在一起。",
        (1300, 1700), kind="instruction"),
    Cue("narrator", "注意分层记录，不要把耕土和黏土混在一起。",
        (350, 480), kind="instruction"),
    Cue("narrator", "陶片以夹砂红陶为主，可辨器形有鬲、罐和豆。", (1800, 2400)),
    Cue("worker_a", "陶片总数大概多少？", (1000, 1300), kind="response"),
    Cue("narrator", "约三百片，夹砂红陶占七成。", (350, 500)),
    Cue("narrator", "探方东南角发现灰坑H2，填土疏松，包含兽骨和蚌壳。",
        (1400, 1800), kind="noisy", noise="site"),
    Cue("worker_b", "H2里真的有蚌壳吗？", (600, 900), kind="response"),
    Cue("narrator", "请记录坐标，北纬三十四度二十分，东经一百零八度三十分。",
        (1200, 1600), kind="instruction"),
    Cue("narrator", "今天先清理到第二层，明天继续向下发掘。", (2200, 2800)),
]

LONG_PAUSE_TAIL_MS = (600, 900)

# Explicit repeat correspondence truth (segment ids are 1-based cue order).
LONG_PAUSE_REPEAT_PAIRS = [
    {
        "pair_id": "RP-A1",
        "relation": "adjacent_merge",
        "kept_seg_id": 13,
        "deleted_seg_id": 14,
        "sentence_text": "注意分层记录，不要把耕土和黏土混在一起。",
    },
    {
        "pair_id": "RP-A2",
        "relation": "cross_segment_dedup",
        "kept_seg_id": 6,
        "deleted_seg_id": 20,
        "sentence_text": "请记录坐标，北纬三十四度二十分，东经一百零八度三十分。",
    },
]


# Batch B: response-dense extreme.  Gaps between turns are mostly 150-420 ms
# and two workers exchange short answers/questions continuously.
RESPONSE_DENSE_SCRIPT: list[Cue] = [
    Cue("narrator", "探方T0305今日继续发掘，先确认各方位置。", (450, 650)),
    Cue("worker_a", "收到。", (180, 260), kind="response"),
    Cue("worker_b", "明白。", (150, 220), kind="response"),
    Cue("narrator", "东侧网格已经布好，一共四个探方。", (250, 350)),
    Cue("worker_a", "T0305东北角有陶片露头。", (200, 280), kind="response"),
    Cue("narrator", "先不要动，我过来测量坐标。", (200, 280)),
    Cue("worker_b", "坐标已记录，北纬三十四度二十一分。", (180, 260), kind="response"),
    Cue("worker_a", "这里的土层颜色变了。", (160, 240), kind="response"),
    Cue("narrator", "那是第二层界面，小心刮面。", (200, 280)),
    Cue("worker_b", "收到，刮面我用手铲。", (150, 230), kind="response"),
    Cue("worker_a", "灰坑H3的边界已经清楚了。", (180, 260), kind="response"),
    Cue("narrator", "所有遗物先编号再装袋，袋上写明探方号和层位。",
        (350, 450), kind="instruction"),
    Cue("narrator", "所有遗物先编号再装袋，袋上写明探方号和层位。",
        (280, 380), kind="instruction"),
    Cue("worker_a", "好的，编号标签已经准备好。", (180, 260), kind="response"),
    Cue("worker_b", "我负责登记每件遗物的出土位置。", (160, 240), kind="response"),
    Cue("worker_a", "陶片数量又增加了一些。", (150, 230), kind="response"),
    Cue("narrator", "这批陶片多为夹砂灰陶，纹饰以绳纹和篮纹为主。",
        (300, 420), kind="noisy", noise="site"),
    Cue("worker_b", "篮纹和绳纹能够区分吗？", (200, 280), kind="response"),
    Cue("narrator", "可以，绳纹较粗，篮纹呈方格状。", (220, 300)),
    Cue("worker_a", "这里又出土一件石斧。", (170, 250), kind="response"),
    Cue("narrator", "石斧位于H3底部，刃部有使用痕迹。", (200, 280)),
    Cue("worker_b", "石斧编号是多少？", (160, 240), kind="response"),
    Cue("narrator", "编号T0305-H3-01，已经拍照绘图。", (200, 280)),
    Cue("narrator", "收工前核对记录，确保地层、遗物和坐标一致。",
        (850, 1100), kind="instruction"),
    Cue("worker_a", "收到，我们马上核对。", (180, 260), kind="response"),
    Cue("narrator", "收工前核对记录，确保地层、遗物和坐标一致。",
        (900, 1200), kind="instruction"),
    Cue("narrator", "今天的整理就到这里，数据已经写入台账。", (1000, 1400)),
]

RESPONSE_DENSE_TAIL_MS = (600, 900)

RESPONSE_DENSE_REPEAT_PAIRS = [
    {
        "pair_id": "RP-B1",
        "relation": "adjacent_merge",
        "kept_seg_id": 12,
        "deleted_seg_id": 13,
        "sentence_text": "所有遗物先编号再装袋，袋上写明探方号和层位。",
    },
    {
        "pair_id": "RP-B2",
        "relation": "cross_segment_dedup",
        "kept_seg_id": 24,
        "deleted_seg_id": 26,
        "sentence_text": "收工前核对记录，确保地层、遗物和坐标一致。",
    },
]


SCRIPTS = {
    "long_pause_dominated": {
        "script": LONG_PAUSE_SCRIPT,
        "tail_ms": LONG_PAUSE_TAIL_MS,
        "repeat_pairs": LONG_PAUSE_REPEAT_PAIRS,
    },
    "response_dense": {
        "script": RESPONSE_DENSE_SCRIPT,
        "tail_ms": RESPONSE_DENSE_TAIL_MS,
        "repeat_pairs": RESPONSE_DENSE_REPEAT_PAIRS,
    },
}


def all_characters() -> list[str]:
    chars: set[str] = set()
    for bundle in SCRIPTS.values():
        for cue in bundle["script"]:
            chars.update(cue.text)
    return sorted(chars)
