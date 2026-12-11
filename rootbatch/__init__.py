"""RootBatch: 根系生长序列按长度预算打包的判别内核。

模块划分：
- ``schema``   生长序列文件的严格解析与数据结构；
- ``bundle``   确定性判别模型参数束（PyTorch 保存的 float64 权重）；
- ``model``    与打包方式无关的序列判别数学（NumPy 独立参照 + Torch 窗口批算）；
- ``packing``  去重、唯一归属、长度预算窗口打包与延后/回询账目；
- ``reference`` 逐条独立前向参照结果的生成与读取；
- ``compare``  类别/概率/逐位置计权/窗口计权总数的对齐与越界定位；
- ``outputs``  CSV/JSONL/JSON 交付物写入；
- ``pipeline`` 单档 ``run`` 编排与两档裁决；
- ``benchmark`` 打包前向 vs 逐条顺序处理的耗时与峰值内存测量；
- ``acceptance`` 全矩阵验收并写出验收报告；
- ``generate`` 确定性数据集与模型束生成器；
- ``cli``      命令行入口。
"""

__version__ = "1.0.0"

FORMATS = {
    "sequences": "rootbatch-sequences/1",
    "reference": "rootbatch-reference/1",
    "verdict": "rootbatch-verdict/1",
    "acceptance": "rootbatch-acceptance-report/1",
    "benchmark": "rootbatch-benchmark/1",
}
