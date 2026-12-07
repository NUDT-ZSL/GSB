# 地热站遥测键值文档存储内核

纯 Python 3 标准库实现，使用固定整数种子复现遥测/告警文档流、版本裁决、不可变分段刷写、状态持久化、崩溃恢复和独立重放核对。

## 运行

```bash
python3 main.py
```

默认参数：种子 `42`、36 条输入、刷写阈值 `4`、段文件上限 `900` 字节。每次运行会重建 `store_data/full`、`store_data/crash`、`store_data/restart_demo`，并覆盖 `sample_output/` 中的同名报告。

常用参数：

```bash
python3 main.py --seed 42 --record-count 36 \
  --flush-threshold 4 --segment-size-limit 900 \
  --crash-seq 20 --output-dir sample_output --data-dir store_data
```

退出码为 `0` 表示恢复结果、段摘要、同键唯一可见版本和重算检查全部通过。

## 关键语义

- 文档键为 `站点编号/测点键`，例如 `GEO-01/地热井/井口温度`。
- 写入序号必须严格递增；缺字段、非法时间戳、版本回退和序号回退均作为结构错误，不进入写入路径。
- 同键按文档版本号裁决；高版本覆盖低版本。同版本同摘要视为重复上报；同版本不同摘要视为冲突，保留写入序号较小的版本。
- 内容摘要覆盖文档键、文档版本和业务内容，不覆盖写入序号或段内位置。
- 刷写按阈值冻结当前待刷集合。每次刷写生成新的不可变 JSONL 段；达到段大小上限时在本次刷写中继续新建段并递增段编号。
- 每个段记录包含段编号、真实字节偏移、内容摘要和规范化业务内容；段文件摘要写入状态清单。
- 崩溃恢复先强制扫描全部已刷盘段，重建物理索引；再仅重放中断写入序号之后且尚未落盘的已校验写入。
- 正常重启先校验状态清单中的每个段文件摘要。摘要不匹配的段整段重新扫描，不采用该段任何缓存偏移或元数据。

## 输出

`sample_output/` 内主要文件：

- `scenario_stream.json`：固定种子输入、中文测点键、中断写入序号和真实可见版本基准。
- `normalized_documents.json`、`structural_errors.json`：规范化有效写入与结构错误。
- `flush_report.json`：每次刷写前后的持久化进度、冻结写入集合及未刷写键集合差异。
- `segment_manifest.json`：段清单、段文件摘要、记录偏移、内容摘要及全局唯一可见文档。
- `version_resolution.json`：被覆盖版本、裁决依据、重复上报和版本摘要冲突。
- `crash_recovery.json`：段文件重建与重放补入两类动作账目，以及恢复后的可见文档。
- `verification.json`：独立重放基准逐键核对、首个差异键信息和段摘要核对。
- `restart_state_check.json`：持久化状态版本、摘要不匹配段及整段重算编号。
- `summary.json`：最终验收摘要。

实际段文件、状态文件位于：

- `store_data/full/`：完整写入路径。
- `store_data/crash/`：中断点持久化状态及恢复补入后的段。
- `store_data/restart_demo/`：人为篡改状态摘要后触发整段重算的副本。

## 测试

```bash
python3 -m unittest discover -s tests -v
```
