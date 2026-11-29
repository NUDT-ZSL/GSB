# 天文台成像观测元数据本地归档链路

仅依赖 Python 3 标准库（`sqlite3`、`csv`、`json`、`hashlib`、`argparse` 等），在本地完成
“多版本 schema 归一 → 分区归属与去重裁决 → 分区裁剪检索 → 冷季合并压缩 → 一致性与统计复核”
的完整闭环。固定随机种子，整条链路可离线重复运行，文本产物带 SHA256 清单。

## 运行方式

```bash
python3 run_demo.py                 # 一键跑通完整链路，产物写入 ./output
python3 -m astroarchive.cli all     # 等价的模块入口
```

分步命令（默认读写 `./output`，可用 `--out` 改目录）：

```bash
python3 -m astroarchive.cli sample          # 固定种子生成 12 个观测季样本与检索请求
python3 -m astroarchive.cli build           # 构建统一归档模型、分区与初始统计
python3 -m astroarchive.cli query --tag t   # 分区裁剪检索并与全表扫描基准比对
python3 -m astroarchive.cli merge-plan      # 生成冷分区合并压缩计划
python3 -m astroarchive.cli merge-execute   # 执行物理归并、VACUUM 与统计重算
python3 -m astroarchive.cli verify          # 合并一致性与分区摘要复核
python3 -m astroarchive.cli report          # 生成 Markdown 复核报告
```

## 模块结构

- `astroarchive/config.py`：网格、观测季热度、schema 版本与裁决规则等固定配置。
- `astroarchive/schemas.py`：v1/v2/v3 原始 schema 到统一字段的映射与未落位字段原因。
- `astroarchive/sample.py`：固定种子样本、跨季重复记录与确定性检索请求生成。
- `astroarchive/partition.py`：天区网格几何、候选分区、主分区与跨季去重裁决。
- `astroarchive/db.py`：SQLite 连接、建表与索引。
- `astroarchive/archive.py`：归档构建、区域图（zone map）与分区统计重算。
- `astroarchive/query.py`：裁剪谓词求值、全表扫描基准与顺序无关等价性比对。
- `astroarchive/merge.py`：冷季合并计划、按时间戳归并与空间回收核算。
- `astroarchive/verify.py`：合并前后逐条一致性与统计摘要偏差核对。
- `astroarchive/report.py`、`astroarchive/cli.py`：报告汇总与命令行入口。

## 关键设计

- **统一模型**：目标字段为 `ra/dec/filter/exposure/detector_config/obs_ts`；自由文本、质量指标、
  项目编号、人名等无对应槽位的字段在 `field_mapping.csv` 中标注 `unmapped` 与具体原因。
- **分区网格**：赤经 60°、赤纬 45° 分格，1° 重叠裕量；记录归属一个主分区，靠近格线时同时进入
  相邻候选分区，候选明细见 `partition_assignment.csv`。
- **去重裁决**：按 `(ra, dec, filter)` 识别跨季重复，依次按来源季优先级（季号越大越优先）、
  观测时间戳、记录 ID 字典序裁决，过程可复算，结果见 `duplicate_decisions.csv`。
- **裁剪谓词**：依次求值观测季、空间边界框（含赤经 0/360 接缝）、滤光片集合、曝光极值区间；
  被裁剪分区及理由写入 `query_results_*.json`，空结果同样列出全部裁剪依据。
- **冷季合并**：最近 2 季为热存，之前的相邻冷季按相同空间格归并，按 `obs_ts` 有序归并记录，
  删除非主归属行并 `VACUUM`；同时给出估算回收量与实际文件差值。
- **独立基准**：全表扫描与逐记录统计重算都不依赖分区裁剪结果，验收以它们为基准。

## 产物与复核

运行后 `output/` 下包含 SQLite 归档库、样本、字段映射、分区与去重明细、合并前后检索结果、
合并计划与执行记录、统计复核、等价性/一致性结论、`run_report.md` 汇总报告以及
`manifest.sha256` 哈希清单。重跑同一命令，文本产物哈希应保持一致。

## 验收口径

- 分区裁剪检索命中集合与逐条全表扫描基准顺序无关等价。
- 同一检索请求在合并前后命中记录逐条一致（含字段值）。
- 合并后分区统计摘要（记录数、曝光极值、维度基数）与逐记录重算完全吻合。
