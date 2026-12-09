# 新周期适配探针

本探针属于首次接触的巡检周期 `C2026W50`，由 `tools/build_adaptation_probe.py` 确定性生成。

- `corpus/manifests/adaptation-probe.jsonl`：固定提交顺序。
- `corpus/manifests/adaptation-probe-shuffled.jsonl`：同一组块的确定性乱序提交。
- 每个块的 `adaptation` 对象包含 magic、version、`header_len`、`entry_offset`、`entry_count`、算法、文件长度、CRC 字段和有序 `reasons`。
- 验收使用 `tilecheck adapt` 与独立 `tools/reference_check.py` 逐字段比较；乱序清单由同一正确性流水线复核。
