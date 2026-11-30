# 电子元件缺陷小样本原型分类与校准流水线

本机离线完成：确定性整数嵌入 → MAD 尺度归一化 → 逐维中位数原型 →
欧氏距离分类 → 单温度有界校准 → 代价最优拒识 → 结构化报告与版本化快照。
唯一数值依赖为 NumPy，全程不访问网络。

## 运行

```bash
pip install -r requirements.txt
bash scripts/run_demo.sh          # 端到端演示（含校验与指纹拒绝）
python3 -m qc_proto.verify        # 独立语义校验，退出码 0 即通过
```

完整语义、清单格式、CLI 参数、成本模型、快照格式与校验退出码见
[`docs/USAGE.md`](docs/USAGE.md)。

## 模块

- `qc_proto/features.py`：本地确定性整数特征提取器（16 维 int64，PGM/P5）。
- `qc_proto/io_manifest.py`：清单读取与条目级容错（缺失/重复/未登记标签）。
- `qc_proto/model.py`：尺度、原型、距离、温度搜索、NLL/ECE、拒识阈值。
- `qc_proto/snapshot.py`：版本化快照、标注集指纹与维度核对。
- `qc_proto/reporting.py`：固定 6 位小数的确定性 JSON 报告。
- `qc_proto/verify.py`：覆盖单样本类、全同类校准集、距离并列的校验入口。
- `scripts/make_demo_data.py`：确定性演示数据（含故意错误条目与边界样本）。
