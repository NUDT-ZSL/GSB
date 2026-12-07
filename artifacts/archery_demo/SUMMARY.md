# 射箭撒放姿态算子验收报告

- 输入清单：`/home/liang/feedback/uid42a8691e-default-1123/artifacts/archery_demo/input/input_manifest.json`
- 分块容量运行：3, 7, 17
- 独立逐条参考核对：**PASS**
- 三类极端重复样本：**PASS**
- 换分块大小逐字段复现：**PASS**

## 样本判定

- `all_same_keypoint`：**PASS**，5 项检查。
- `all_unique_keypoints`：**PASS**，3 项检查。
- `same_key_across_blocks`：**PASS**，3 项检查。
- `saturation_probe`：**PASS**，2 项检查。

## 复现结论

Canonical frame vectors, merge-order records, and error partition fields are byte-stable across changed chunk capacities; physical block layouts differ as expected.

## 账目位置

- 帧级聚合：`runs/chunk_*/frame_aggregates.json`
- 合并次序：`runs/chunk_*/merge_order.json`
- 误差分区与饱和记录：`runs/chunk_*/error_partition.json`
- 物理分块与访存账目：`runs/chunk_*/blocks.json`、`gather_ledger.json`
- 关键点来源与误差量级：`runs/chunk_*/provenance.json`
