"""gardenvis — 固定种子园林场景的视锥剔除、深度金字塔层级遮挡与实例化批次系统。

模块划分
--------
model        场景/视角/遮挡体/结果数据结构
config       JSON 配置加载与默认值
rng          确定性随机流与版本哈希
camera       相机基、六视锥平面、世界→像素投影
frustum      六平面批量球面判交（外/内/跨越）
rasterize    遮挡体三角网格软件深度光栅化
pyramid      遮挡体深度金字塔（保守 max 下采样）
occlusion    粗到细层级遮挡查询（完全遮挡/部分可见/无遮挡）
reference    独立解析参考（精确射线-三角形求交）
batches      树种+材质实例化批次组织与容量取舍
diff         逐视角可见性差异清单（三类，稳定排序）
impact       增量重算受影响视角判定
engine       全量/增量编排引擎
snapshot     持久化快照、版本校验、轮次比较
visualize    俯视布局图与批次着色
generator    固定种子确定性场景生成器（含解析参考）
pipeline     端到端流水线与产物写出
acceptance   验收断言（对照参考、近景样本、增量等价、快照版本）
cli          命令行入口
"""

__version__ = "1.0.0"

FRUST_OUTSIDE = 0
FRUST_INSIDE = 1
FRUST_CROSSING = 2
FRUST_NAMES = {
    FRUST_OUTSIDE: "outside",
    FRUST_INSIDE: "inside",
    FRUST_CROSSING: "crossing",
}

OCC_FULL = 0
OCC_PARTIAL = 1
OCC_NONE = 2
OCC_NAMES = {
    OCC_FULL: "fully_occluded",
    OCC_PARTIAL: "partial_visible",
    OCC_NONE: "unoccluded",
}

DIFF_REF_VISIBLE_CULLED = "ref_visible_but_culled"
DIFF_REF_OCCLUDED_RETAINED = "ref_fully_occluded_but_retained"
DIFF_REF_PARTIAL_CULLED = "ref_partial_but_wholly_culled"
DIFF_CATEGORY_ORDER = {
    DIFF_REF_VISIBLE_CULLED: 0,
    DIFF_REF_OCCLUDED_RETAINED: 1,
    DIFF_REF_PARTIAL_CULLED: 2,
}
