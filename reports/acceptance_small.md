# Puppet Archive 验收报告

总体结论：PASS

## 小型全类别语料
- 字段/真值比对：14 成员，差异 0
- 循环漏判：0；重叠误判循环：0
- 循环最大成员解码：0.014 ms
- 预算违规：0；拒绝记录回读：8 条
- 进程峰值 RSS：7.3 MiB
- 变异分类：7 个用例，错误码 E_BAD_ARCHIVE_MAGIC, E_BAD_MEMBER_MAGIC, E_CHECKSUM_MISMATCH, E_END_MARKER_MISSING, E_FIELD_TRUNCATED, E_LENGTH_MISMATCH, E_VARINT_TRUNCATED
- 切分一致性：PASS，批次 1, 3, 7
