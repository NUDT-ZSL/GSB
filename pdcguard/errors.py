"""业务错误码统一口径。

所有非法输入均以 ``[业务码] 消息`` 形式输出到 stderr，绝不静默继续。
"""

E_CHAIN_PARSE = "E1001"      # 链路声明读取/解析失败
E_NODE_ID = "E1002"          # 环节标识缺失或重复
E_UNKNOWN_DEP = "E1003"      # 依赖引用未知环节
E_CYCLE = "E1004"            # 环节依赖存在环
E_NEGATIVE = "E1005"         # 参数缺失、类型非法或为负
E_THRESHOLD = "E1006"        # 熔断/恢复阈值取值越界
E_PROBES = "E1007"           # 半开探测参数非法
E_GEAR = "E1008"             # 降级档位定义非单调或越界
E_RESERVED = "E1009"         # 预留令牌数超过桶容量
E_SCENARIO = "E2001"         # 场景文件结构非法
E_EVENT = "E2002"            # 注入边界事件非法
E_SNAP_FINGERPRINT = "E3001"  # 快照指纹不一致，拒绝续算
E_SNAP_CORRUPT = "E3002"     # 快照损坏或版本不符


def format_error(code, message):
    return "[{}] {}".format(code, message)
