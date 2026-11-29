"""固定检索条件集（确定性样本，覆盖索引命中 / 退回全表 / 业务拒绝三类）。"""

# 谓词叶子：{"col": <列名>, "eq": 值} 或 {"col": <列名>, "range": (下界, 上界)}
# 内部节点：{"and": [...]} / {"or": [...]}

QUERIES = [
    {
        "id": "Q01",
        "desc": "单频道等值 + 发言时段闭区间",
        "where": {"and": [
            {"col": "channel_id", "eq": 3},
            {"col": "logical_time", "range": (120, 260)},
        ]},
    },
    {
        "id": "Q02",
        "desc": "单发言人等值",
        "where": {"col": "speaker_id", "eq": 7},
    },
    {
        "id": "Q03",
        "desc": "频道与发言人组合等值（析取两支）",
        "where": {"or": [
            {"and": [
                {"col": "channel_id", "eq": 1},
                {"col": "speaker_id", "eq": 4},
            ]},
            {"and": [
                {"col": "channel_id", "eq": 2},
                {"col": "speaker_id", "eq": 9},
            ]},
        ]},
    },
    {
        "id": "Q04",
        "desc": "纯关键字等值（无关键字索引，预期退回全表）",
        "where": {"col": "keyword", "eq": "回滚"},
    },
    {
        "id": "Q05",
        "desc": "嵌套析取：频道等值 且 (发言人等值 或 时段区间)",
        "where": {"and": [
            {"col": "channel_id", "eq": 5},
            {"or": [
                {"col": "speaker_id", "eq": 2},
                {"col": "logical_time", "range": (300, 420)},
            ]},
        ]},
    },
    {
        "id": "Q06",
        "desc": "纯发言时段闭区间（前闭后闭）",
        "where": {"col": "logical_time", "range": (200, 240)},
    },
    {
        "id": "Q07",
        "desc": "同列区间相交归并 + 发言人等值",
        "where": {"and": [
            {"col": "logical_time", "range": (100, 500)},
            {"col": "logical_time", "range": (150, 460)},
            {"col": "speaker_id", "eq": 11},
        ]},
    },
    {
        "id": "Q08",
        "desc": "关键字析取 + 频道等值（混合：部分分支有索引、部分无）",
        "where": {"and": [
            {"col": "channel_id", "eq": 4},
            {"or": [
                {"col": "keyword", "eq": "预算"},
                {"col": "speaker_id", "eq": 6},
            ]},
        ]},
    },
    {
        "id": "Q09",
        "desc": "非法：谓词引用不存在的列 priority",
        "where": {"and": [
            {"col": "channel_id", "eq": 2},
            {"col": "priority", "eq": 1},
        ]},
    },
    {
        "id": "Q10",
        "desc": "非法：闭区间上下界颠倒",
        "where": {"col": "logical_time", "range": (500, 100)},
    },
    {
        "id": "Q11",
        "desc": "非法：发言人标识不在参会者表中",
        "where": {"col": "speaker_id", "eq": 999},
    },
    {
        "id": "Q12",
        "desc": "宽时段区间（预期代价高于全表扫描而裁决回全表）",
        "where": {"col": "logical_time", "range": (1, 100000)},
    },
]
