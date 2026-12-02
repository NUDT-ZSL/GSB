"""全局固定配置：种子、网格规模、批大小、切换阈值与代价权重。"""

from __future__ import annotations

import os

# 固定随机种子，保证生成数据与作业集合可复现。
SEED = 20261203

# 切片网格：GRID_W * GRID_H 个切片，tile_id = y * GRID_W + x。
GRID_W = 60
GRID_H = 60
TILE_COUNT = GRID_W * GRID_H

# 版本数量。
VERSION_COUNT = 10

# 作业数量与每批切片区间宽度（按 tile_id 切批）。
JOB_COUNT = 12
BATCH_TILES = 300

# 默认切换阈值：实际空间选择率相对静态假定的相对偏离超过该比例即判定切换。
DEFAULT_SWITCH_THRESHOLD = 0.35

# 代价权重（单位代价）。
# 版本缓存按 version_id 聚簇顺序扫描，单行 IO 便宜但会读入大量行；
# 切片表空间扫描伴随随机版本索引探测，单行综合代价更高。
# 权重设计目标（可由静态估算不等式验证）：
#   低估空间选择率 -> 版本聚簇计划静态胜出（读入大量缓存行）；
#   实际选择率升高 -> 空间计划加权代价更低，触发切换并降低总代价。
COST_TILE_ROW = 1.0       # 扫描切片表一行（含空间定位）
COST_CACHE_ROW = 0.15     # 聚簇顺序扫描版本缓存一行（读入量大时占主导）
COST_FILTER = 0.12        # 一次空间/版本过滤判定
COST_PROBE = 0.2          # 一次版本索引探测（join/去重）

# 工作目录与数据库、报告位置。
WORK_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DB = os.path.join(WORK_DIR, "map_tiles.db")
REPORT_DIR = os.path.join(WORK_DIR, "reports")

# 中间结果持久化表。
PERSIST_TABLE = "intermediate_blocks"


def batches_for_range(lo: int, hi: int, batch_tiles: int = BATCH_TILES):
    """把闭区间 [lo, hi] 按 batch_tiles 切成若干 (batch_no, lo, hi)。"""
    out = []
    batch_no = 0
    cur = lo
    while cur <= hi:
        end = min(cur + batch_tiles - 1, hi)
        out.append((batch_no, cur, end))
        cur = end + 1
        batch_no += 1
    return out
