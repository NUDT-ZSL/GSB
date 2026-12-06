"""水下训练片段检索与字段证据账目工具包。

模块划分：
- vocab: 泳姿别称、分段区间、周期与转身标记的归一词典
- generator: 固定种子数据集与逐字段相关性真值生成器
- normalize: 片段元数据装载、归一与转换痕迹 / E_FIELD
- queryparse: 教练检索描述槽位解析与未识别残余 / E_QUERY
- components: 四类字段的向量化相关性分量与缺失中性值
- weights: 覆盖度 + 重复采样稳定性的查询自适应权重 / E_WEIGHT
- ranking: 融合排序、Top-k 裁剪与等权基线驱动归因
- metrics: 逐查询排序指标与低置信查询清单
- storage: SQLite 账目持久化与按查询回看
- pipeline: 端到端装载 / 检索 / 评估 / 落盘编排
- verify: 进程内验收核对
"""

__version__ = "1.0.0"

DEFAULT_SEED = 20261207
DEFAULT_TOP_K = 5
BOOTSTRAP_REPEATS = 64
LOW_CONFIDENCE_GRADE_GAP = 2

FIELD_ORDER = ["stroke", "cycle", "split", "cadence_turn"]
FIELD_ZH = {
    "stroke": "泳姿标签",
    "cycle": "动作周期编号",
    "split": "分段计时",
    "cadence_turn": "划频与转身标记",
}

NEUTRAL_COMPONENT = 0.5
