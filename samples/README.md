# 本地样例输入

本目录由 `python3 tools/generate_samples.py` 确定性生成，默认种子 `20261206`。
同一种子与参数在相同环境下产出逐字节一致的文件，生成器不导入 `attribution` 包。

每个场景包含三个 JSONL 文件：

- `events.jsonl`：训练任务事件流，每行一个计算或通信区间；
- `quotas.jsonl`：并行组的配额声明与平台阈值；
- `device_specs.jsonl`：设备规格台账。

场景含义：

- `baseline`：无瓶颈、无矛盾的健康基线；
- `compute_tail`：`pg-a-d01` 在 step-02 至 step-04 计算拖尾；
- `comm_spike`：`pg-a-d02` 在 step-03、step-04 通信突增，合并为热点窗；
- `quota_boundary`：`pg-a` 配额恰好等于阈值，`pg-b` 配额超过阈值；
- `contradiction`：注入区间重叠、通信早于计算与三区间和不一致三类时序矛盾。
