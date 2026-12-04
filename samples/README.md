# 合成基准片段

这些片段由 `gsb.samples` 以固定种子确定性生成，每个目录包含：

- `frames/frame_XXXX.png`：160×120 的手部/工具/工件色块与噪声帧
- `manifest.json`：帧率、颜色先验、工位空间先验与模板编号
- `truth.json`：仅供基准评估使用的人工真值（阶段边界、跳步、倒置、回退、遮挡区间）

分析内核只读取 `manifest.json`，基准评估器才读取 `truth.json`。重新生成：

```bash
python3 run_analysis.py generate --force
```
