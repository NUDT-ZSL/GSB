# Puppet Archive 验收报告

总体结论：PASS

## 小型全类别语料
- 字段/真值比对：14 成员，差异 0
- 循环漏判：0；重叠误判循环：0
- 循环最大成员解码：0.016 ms
- 预算违规：0；拒绝记录回读：8 条
- 进程峰值 RSS：7.3 MiB
- 变异分类：7 个用例，错误码 E_BAD_ARCHIVE_MAGIC, E_BAD_MEMBER_MAGIC, E_CHECKSUM_MISMATCH, E_END_MARKER_MISSING, E_FIELD_TRUNCATED, E_LENGTH_MISMATCH, E_VARINT_TRUNCATED
- 切分一致性：PASS，批次 1, 3, 7

## 200MB 混合归档
- 混合归档：239.5 MB；全正常对照：253.9 MB；畸形比例：0.150
- 全量字段比对差异：0
- 中位耗时：混合 2.087s / 正常 2.751s；比值 0.759 (<=1.8)
- 峰值 RSS：13.0 MiB (<=256 MiB)
- 循环成员 30，重叠安全 20，拒绝 150
- 深层嵌套批次：0.274s，RSS 13.0 MiB
