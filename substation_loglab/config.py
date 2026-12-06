"""装置清单、拓扑关系与全流程可调口径（仅标准库）。

所有阈值集中在本模块，报告中会回显这些参数，保证结论可复核。
"""

# 两种字段布局
LAYOUT_TLE = "TLE"  # 时间戳 | 等级 | 设备 | 消息体
LAYOUT_DEL = "DEL"  # 设备 | 消息体 | 等级 | 时间戳

# 时间桶长度（毫秒），固定 1 分钟
BUCKET_MS = 60_000

# 模板归并口径：Jaccard 相似度阈值与最长公共词元前缀下限，两者同时满足
SIMILARITY_THRESHOLD = 0.5
LCP_MIN = 2

# 频次突变口径：单桶计数 > 历史桶均值 * 倍数
BURST_MEAN_MULTIPLIER = 2.0

# 异常序列窗口口径
WINDOW_MS = 300_000          # 以首个突变事件为起点的固定时间跨度
MAX_EVENT_GAP_MS = 120_000   # 相邻事件最大间隔
MAX_TOPO_DISTANCE = 2        # 仅纳入拓扑邻近距离不超过 2 的装置

# 等级 -> 统一整数严重度（数字越大越严重）
SEVERITY_MAP = {
    "INFO": 1, "INF": 1, "1": 1,
    "WARN": 2, "WARNING": 2, "2": 2,
    "MINOR": 3, "3": 3,
    "MAJOR": 4, "CRIT": 4, "CRITICAL": 4, "4": 4,
}
SEVERITY_LABEL = {1: "INFO", 2: "WARN", 3: "MINOR", 4: "MAJOR"}

# 周期性巡检模板的概念编号，定位时不计入异常序列
PERIODIC_CONCEPT = "routine_inspection"

# 8 台监测装置：型号/固件决定字段布局，hex 与 seg 是同一装置的两种标识
DEVICES = [
    {"id": "D01", "model": "TM-200", "firmware": "1.4", "layout": LAYOUT_TLE,
     "hex": "0000000000000001", "seg": "BAY-A-01", "role": "变压器本体"},
    {"id": "D02", "model": "TM-200", "firmware": "1.4", "layout": LAYOUT_TLE,
     "hex": "0000000000000002", "seg": "BAY-A-02", "role": "油位监测"},
    {"id": "D03", "model": "TM-200", "firmware": "1.5", "layout": LAYOUT_TLE,
     "hex": "0000000000000003", "seg": "BAY-A-03", "role": "温度监测"},
    {"id": "D04", "model": "SV-310", "firmware": "2.0", "layout": LAYOUT_DEL,
     "hex": "0000000000000004", "seg": "BAY-B-01", "role": "冷却系统"},
    {"id": "D05", "model": "SV-310", "firmware": "2.0", "layout": LAYOUT_DEL,
     "hex": "0000000000000005", "seg": "BAY-B-02", "role": "风机监测"},
    {"id": "D06", "model": "BR-900", "firmware": "3.2", "layout": LAYOUT_DEL,
     "hex": "0000000000000006", "seg": "BAY-C-01", "role": "断路器"},
    {"id": "D07", "model": "BR-900", "firmware": "3.3", "layout": LAYOUT_DEL,
     "hex": "0000000000000007", "seg": "BAY-C-02", "role": "SF6 气室"},
    {"id": "D08", "model": "GW-110", "firmware": "4.1", "layout": LAYOUT_TLE,
     "hex": "0000000000000008", "seg": "BAY-D-01", "role": "通信网关"},
]

# 拓扑无向邻接表（站段物理邻近关系），距离用 BFS 计算
ADJACENCY = {
    "D01": ["D02", "D03"],
    "D02": ["D01", "D03"],
    "D03": ["D01", "D02", "D04"],
    "D04": ["D03", "D05"],
    "D05": ["D04", "D06"],
    "D06": ["D05", "D07"],
    "D07": ["D06"],
    "D08": ["D03"],
}


def device_index():
    """标识别名 -> 规范装置编号。"""
    index = {}
    for dev in DEVICES:
        index[dev["id"]] = dev["id"]
        index[dev["hex"].upper()] = dev["id"]
        index[dev["seg"].upper()] = dev["id"]
    return index


def device_by_id(device_id):
    for dev in DEVICES:
        if dev["id"] == device_id:
            return dev
    return None


def topo_distances():
    """对每台装置做 BFS，返回全量两两最短邻近距离（不可达为 None）。"""
    distances = {}
    for source in ADJACENCY:
        distances[source] = {source: 0}
        queue = [source]
        head = 0
        while head < len(queue):
            current = queue[head]
            head += 1
            for neighbor in ADJACENCY[current]:
                if neighbor not in distances[source]:
                    distances[source][neighbor] = distances[source][current] + 1
                    queue.append(neighbor)
        for dev in ADJACENCY:
            distances[source].setdefault(dev, None)
    return distances
