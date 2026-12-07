"""业务拒绝码与固定常量。

所有异常输入都使用稳定的业务码写入账目，便于运营员跨批次筛查，
也便于验收脚本独立核对。
"""


class BusinessCode:
    EMPTY_TEXT = "E_EMPTY_TEXT"            # 材料名称/牌号/供应商描述全为空
    MISSING_ID = "E_MISSING_ID"            # 材料缺少 material_id
    GRADE_UNRESOLVED = "E_GRADE_UNRESOLVED"  # 存在牌号代号但无法归一到牌号家族
    HIERARCHY_MISSING = "E_HIERARCHY_MISSING"  # 文本无法归一且无有效人工层级标签
    LABEL_INVALID = "E_HIERARCHY_LABEL_INVALID"  # 人工层级标签不在标签树中
    BUDGET_ZERO = "E_BUDGET_ZERO"          # 批次探索预算为 0
    BUDGET_NEGATIVE = "E_BUDGET_NEGATIVE"  # 批次探索预算为负
    UNKNOWN_QUERY = "E_UNKNOWN_QUERY"      # 批次引用了不存在的查询意图
    UNKNOWN_SCENARIO = "E_UNKNOWN_SCENARIO"


CODE_MESSAGES_ZH = {
    BusinessCode.EMPTY_TEXT: "材料文本为空（名称、牌号、供应商描述均为空白）",
    BusinessCode.MISSING_ID: "材料缺少 material_id",
    BusinessCode.GRADE_UNRESOLVED: "牌号代号无法归一到内置牌号家族目录",
    BusinessCode.HIERARCHY_MISSING: "纤维种类无法归一到层级标签树，且缺少有效人工层级标签",
    BusinessCode.LABEL_INVALID: "人工标注层级标签不在规范标签树中",
    BusinessCode.BUDGET_ZERO: "探索曝光预算为 0，批次按业务规则拒绝",
    BusinessCode.BUDGET_NEGATIVE: "探索曝光预算为负值，批次按业务规则拒绝",
    BusinessCode.UNKNOWN_QUERY: "批次引用的查询意图不存在",
    BusinessCode.UNKNOWN_SCENARIO: "场景配置不存在",
}


# 批次/条目标记
ENVIRONMENT_OFFLINE = "local_offline"   # 环境标记：本机离线组件运行
SLOT_EXPLORATION = "exploration_budget"  # 探索预算位
SLOT_SCORE_COMPETE = "score_competition"  # 初检分竞争位（不耗探索预算）
BATCH_ACCEPTED = "ACCEPTED"
BATCH_REJECTED = "REJECTED"


# 归因原因码
CAUSE_LOW_SCORE_GATE = "LOW_SCORE_BELOW_GATE"   # 初检分整体低于层级进入门槛
CAUSE_BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"     # 预算在到达该层级前耗尽
CAUSE_COVERED = "COVERED"                       # 窗口内已覆盖（不归因）
