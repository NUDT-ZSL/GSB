"""区域供热换热站分片回收裁决内核（仅依赖 Python 标准库）。

模块划分：
- model / io_utils : 逻辑时刻、输入文件读写与数据模型
- catalog          : 需求 1，会话-分片归一分片目录与重复上报覆盖统计
- closure         : 需求 2，对象引用闭包与策略保护关系
- expiry           : 需求 3，保留窗口过期会话与受阻分片标注
- reclaim          : 需求 4，容量约束下的回收选取与容量账目
- integrity        : 需求 5，不相交与引用完整性核对
- reconcile         : 与既有推送记录对账
- ledger           : 需求 7，按会话/逻辑时刻组织的版本化裁决台账
- incremental      : 需求 6，策略变更增量重算与逐分片等价核对
- generator        : 需求 8，确定性样本生成器（内嵌基准）
- reference        : 需求 8，独立参考实现（基准 oracle）
- verify           : 需求 8，逐分片核对、三类样本与缺口分支复现、首个不一致定位
- pipeline / cli   : 端到端流水线与命令行入口
"""

__version__ = "1.0.0"

SCHEMA_SESSIONS = "heat-reclaim/sessions/v1"
SCHEMA_OBJECTS = "heat-reclaim/objects/v1"
SCHEMA_POLICIES = "heat-reclaim/policies/v1"
SCHEMA_CAPACITY = "heat-reclaim/capacity/v1"
SCHEMA_PUSH = "heat-reclaim/push-records/v1"

INPUT_FILES = {
    "sessions": "sessions.json",
    "objects": "objects.json",
    "policies": "policies.json",
    "capacity": "capacity.json",
    "push_records": "push_records.json",
}

DECISION_RECLAIM = "reclaim"
DECISION_RETAIN = "retain"
