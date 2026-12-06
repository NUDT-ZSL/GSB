# 样本目录（仓库内固定）

`samples/demo/` 由 `python -m seis_archive.cli gen-sample`（或 `run-all` 第一步）
按固定种子 `20261207` 生成，重复生成的波形逐点一致。

## `demo/input/` 内容

- `waveforms.npz`：5 个台站通道的 int32 连续波形，键为 `<STATION>__<CHANNEL>`，
  是逐采样比对的内嵌真值；
- `waveform_records.json`：波形记录元数据，含 5 条有效记录与 6 条故意构造的
  装载错误记录（缺字段、通道未声明、采样率与块配置冲突、坏时刻等）；
- `block_config.json`：块配置（采样率、分块帧数、重叠帧数）；
  - `STA02/BHZ` 配置 `overlap_frames=256`（相邻块重叠注入）；
  - `STA04/BHZ` 配置 `overlap_frames=400` 且 `b0001` 被损坏（修复分支）；
- `queries.json`：11 条区间查询，时刻由采样序号在 100 Hz 网格上反算，
  覆盖跨块边界、相邻块重叠、块校验失败、缺口与损坏补齐；
- `injections.json`：归档后注入清单（2 处载荷损坏 `payload_xor`、1 处块文件删除）；
- `sample_manifest.json`：种子、数据集规格与文件/数组摘要。

## 人工构造的三类验收场景

| 查询 | 场景 | 关键序号区间 |
| --- | --- | --- |
| `q02_sta01_cross_boundary` | 跨块边界 | 窗口 `[3800,4500)` 跨越 4096 边界 |
| `q05_sta02_overlap` | 相邻块重叠 | 重叠裁决区间 `[1900,2000)`，先写入 `b0000` 胜出 |
| `q06_sta03_corrupt_inner` | 块校验失败 | `b0002` 载荷损坏，`[3200,4200)` 保留缺口 |
| `q08_sta04_repair` | 损坏+邻块补齐 | `b0001` 损坏，由重叠的 `b0002` 补齐 `[3300,3500)` |
| `q10_sta05_missing_inner` | 块缺失缺口 | `b0002` 文件被删除，`[2200,2800)` 缺口标记 |
