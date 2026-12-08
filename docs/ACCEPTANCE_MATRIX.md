# 业务要求与验收证据矩阵

最近一次完整运行的机器可读结果在 `reports/acceptance_report.json`，人类摘要在
`reports/acceptance_report.md`。重新运行：

```bash
./scripts/build.sh
python3 tools/generate_corpus.py all --out-dir corpus
python3 scripts/acceptance.py --report reports/acceptance_report.json
```

| 要求 | 实现位置 | 验收证据 |
|---|---|---|
| 1. 非畸形成员逐块还原字段，与真值零差异；恢复块长度、LEB128、字典引用偏移 | `src/puppet_archive.cpp` 的 `ByteReader`、`parse_field_records`、`decode_block_list`、`decode_dict_payload`；`tools/generate_corpus.py` 输出 `*_truth.jsonl` | 小型 14 成员 `mismatch_count=0`；239 MB、1000 成员全量比对 `mismatch_count=0`；块偏移/声明长度/更新数和 4,411 条引用 `(payload_offset,length,dictionary_offset)` 全部匹配 |
| 2. 循环引用定位块偏移、更新序位、引用链；零漏判；2 秒内终止 | `Dictionary::resolve` 三色 DFS 与活动链；`CycleInfo`/`CycleNode` JSON | 小型 2 个循环（2 链、3 链）和大语料 30 个循环全部检出；`cycle_misses=[]`；循环链坐标与 `cases_truth.jsonl` 逐字段相等；最大单成员循环解码约 0.13 ms |
| 3. 表项重叠但链收敛不得误判循环 | `Dictionary::add_update` 区间重叠记录；`copy_range` 支持重叠表项；`MemberResult.overlaps` | 小型 `overlap_safe` 和大语料 20 个重叠成员均为 `ok_overlap`，字段零差异；`overlap_false_cycles=[]` |
| 4. 嵌套展开预算 1.05 倍；拒绝超预算；RSS <=256 MB；深层批次稳定 | `ExpansionBudget`、递归 `decode_block_list`、`max_nesting_depth`；CLI 流式输出 | `budget_violations=[]`；24 个 depth=32、约 25 MB 深层批次全部 `ok`，展开约为声明尺寸 1.028 倍；`/usr/bin/time -v` 最大 RSS 约 13 MiB |
| 5. 约 15% 畸形、>=200 MB 混合归档；耗时比 <=1.8；不放宽循环/字段界限 | 固定种子生成 1000 成员，150 个循环/预算/结构畸形；C++ 流式解码 | `corpus_manifest.json`：混合 239,481,106 字节、对照 253,911,019 字节、比例 0.15；多轮三次中位耗时比约 0.71–0.81，最终运行 0.759；字段差异和循环漏判均为 0 |
| 6. 损坏成员隔离，后续成员独立且与单成员参考一致 | 成员帧自带 `body_length`；`PuppetDecoder::decode_file` 逐帧读取并逐成员回调；`decode_member` 捕获成员异常 | C++ 单元测试构造 good-bad-crc-good 三成员，确认后两个正常成员完整解码；验收按 `--batch-size 1` 物理切分，每个成员单独归档结果与整批规范记录一致；大归档 `decoded_members=1000` |
| 7. 区分校验失败、变长截断、长度不符、坏魔数、结束标识缺失等；给位置和最小复现片段 | 独立 `ErrorCode`、`Location`、CRC/边界检查、`repro_hex`；`tools/generate_corpus.py` 生成 `mutation_truth.json` | `scripts/acceptance.py check_mutations`：7 个变异用例全部通过，错误码集合含 `E_CHECKSUM_MISMATCH`、`E_VARINT_TRUNCATED`、`E_LENGTH_MISMATCH`、`E_BAD_MEMBER_MAGIC`、`E_BAD_ARCHIVE_MAGIC`、`E_END_MARKER_MISSING`、`E_FIELD_TRUNCATED`；每个成员拒绝记录含 `repro_hex` |
| 8. 整批与不同切分汇总逐字段一致；顺序/裁决不漂移；拒绝记录可回读 | `puppet_cli split` 复制原始成员帧并保留全局序号；JSONL 每行一个成员；`--rejections` 输出拒绝流；验收规范化比较 | 对 `cases.paf` 分别按 1、3、7 成员切批，`batching.passed=true`，14 个序号的字段、位置、循环、重叠、错误码和原因规范 JSON 全相等；`reports/cases_rejections.jsonl` 可直接逐行回读 |

## 构建与测试

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=/usr/bin/g++
cmake --build build -j"$(nproc)"
ctest --test-dir build --output-on-failure
./build/puppet_tests
```

当前 `puppet_tests` 包含 25 项检查，覆盖 CRC 标准向量、TLV/变长字段、
两节点循环链坐标、预算阈值、归档魔数和三成员损坏隔离。

## 已知环境说明

本容器 `PATH` 中 `/home/liang/.local/bin/g++` 是指向已不存在工具链路径的
wrapper；系统 `/usr/bin/g++`（GCC 15.2，支持 C++17）可用。`scripts/build.sh`
会探测并在默认 `g++` 不可执行时回退到 `/usr/bin/g++`。
