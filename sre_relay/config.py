"""全部声明式参数：版本、阈值、权重与抑制窗口。

所有参数集中声明并写入生成产物的快照中，值班员可以直接在
`run/` 输出里复算每个数值的来源；调整参数只改本文件。
"""

# 生成端版本号。快照读取时若与快照内版本不一致将拒绝续算。
GENERATOR_VERSION = "relay-sre-v1.0.0"

# 固定随机种子（确定性生成告警抖动）。
SEED = 20260117

# 业务域声明。
DOMAINS = ("live", "exam", "homework", "vod")
DOMAIN_NAMES = {
    "live": "直播授课",
    "exam": "在线考试",
    "homework": "作业提交",
    "vod": "视频回放",
}

# 关联强度三分量声明权重（和为 1）。
WEIGHT_TOPO = 0.60
WEIGHT_TIME = 0.20
WEIGHT_LABEL = 0.20

# 逻辑时刻邻接度时间尺度（逻辑时刻差等于该值时邻接度衰减到 0.5）。
TIME_HALF_LIFE = 15

# 凝聚式聚类：单链合并阈值。
MERGE_THRESHOLD = 0.56

# 根因候选歧义容差：最高分与候选分差距不超过该值则簇标记为歧义簇。
AMBIGUITY_TOLERANCE = 0.03

# 根因候选评分声明权重。
ROOT_W_UPSTREAM = 0.25
ROOT_W_SEVERITY = 0.35
ROOT_W_EARLY = 0.25
ROOT_W_DEPTH = 0.15

# 各业务域重复告警抑制窗口（逻辑时刻单位）。
SUPPRESSION_WINDOWS = {
    "live": 8,
    "exam": 6,
    "homework": 9,
    "vod": 10,
}

# 严重级别数值化（数值越大越严重）。
SEVERITY_LEVELS = {
    "critical": 4,
    "major": 3,
    "minor": 2,
    "warning": 1,
}


def declared_weights():
    return {
        "topology": WEIGHT_TOPO,
        "time": WEIGHT_TIME,
        "label": WEIGHT_LABEL,
    }


def root_weights():
    return {
        "upstream": ROOT_W_UPSTREAM,
        "severity": ROOT_W_SEVERITY,
        "early": ROOT_W_EARLY,
        "depth": ROOT_W_DEPTH,
    }
