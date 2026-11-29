from __future__ import annotations

TIER_ORDER = ("spring", "summer", "autumn", "winter")

ERROR_CODES = {
    "E_MISSING_FRAMES": "素材缺少抽帧目录或抽帧序列为空",
    "E_MISSING_MP4": "素材标注引用的 MP4 不存在",
    "E_MISSING_BITRATE": "素材缺少码率标注",
    "E_FRAME_COUNT_MISMATCH": "MP4 实际帧数与抽帧序列帧数不一致",
    "E_INVALID_ANNOTATION": "素材标注字段缺失或格式非法",
    "E_DECODE_FAILED": "抽帧或视频无法解码",
    "E_ENCODE_FAILED": "镜头转码失败",
    "E_TIMELINE_FAILED": "成片时间线拼接失败",
}

CONFLICT_CODES = {
    "C_NO_REQUIREMENTS": "分区没有可执行的镜头需求",
    "C_MISSING_TIER": "缺少指定季相档位的合格素材",
    "C_MISSING_SPECIES_TIER": "缺少指定植物种类与季相档位组合的合格素材",
    "C_INSUFFICIENT_QUALIFIED_SHOTS": "合格镜头数量少于该需求的最少镜头数",
    "C_MIN_SHOT_DURATION_CONFLICT": "素材可用区间短于扣除转场后的最短镜头时长",
    "C_TOTAL_DURATION_EXCEEDED": "满足全部需求的最短组合超过分区总片长上限",
    "C_CONSTRAINT_CONFLICT": "动态规划在片长、最少镜头数与最短时长组合下无解",
}

DESIGN_ISSUE_CODES = {
    "D_ZONE_NOT_IN_MAP": "种植清单分区未出现在分区图中",
    "D_ZONE_UNUSED_IN_MAP": "分区图包含清单未使用的分区",
    "D_SPECIES_MISSING_IN_ROTATION": "清单引用的植物种类在轮换表中不存在",
    "D_TIER_NOT_IN_ROTATION": "清单引用的植物种类缺少指定季相档位",
    "D_ROTATION_SPECIES_UNUSED": "轮换表植物种类未被任何分区引用",
    "D_DUPLICATE_ROTATION_ENTRY": "轮换表存在重复的植物种类与季相档位条目",
    "D_INVALID_ROTATION_ENTRY": "轮换表条目字段缺失或数值非法",
}

DEFAULT_OUTPUT_NAMES = {
    "clip_index": "clip_index.json",
    "classifications": "classifications.json",
    "summary_csv": "coverage_summary.csv",
    "summary_json": "coverage_summary.json",
    "diagnostics_jsonl": "diagnostics.jsonl",
    "diagnostics_json": "diagnostics.json",
    "revision_log": "revision_log.json",
    "transcode_records": "transcode_records.json",
    "verification": "verification.json",
    "final_video": "final_timeline.mp4",
}

CLASSIFIER_VERSION = "seasonal-centroid-v1"
