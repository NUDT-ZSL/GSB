# 抢占恢复记录

- 事件 E001 (preemption) 命中 S002 @clock=35
    最近检查点=S002-cp002 恢复偏移=2
    依据: checkpoint：从最近可用检查点续算
    反向重算闭包: ['S002', 'S006', 'S007', 'S008']
- 事件 E002 (failure) 命中 S002 @clock=39
    最近检查点=S002-cp004 恢复偏移=4
    依据: checkpoint：从最近可用检查点续算
    反向重算闭包: ['S002', 'S006', 'S007', 'S008']

# 检查点淘汰清单
- [clock=80] 淘汰 S000-cp002 (last_used=2, pinned=False): redundant：同分片已有更新检查点，且无未完成/恢复引用
- [clock=82] 淘汰 S000-cp004 (last_used=4, pinned=False): redundant：同分片已有更新检查点，且无未完成/恢复引用
- [clock=84] 淘汰 S000-cp006 (last_used=6, pinned=False): redundant：同分片已有更新检查点，且无未完成/恢复引用
- [clock=86] 淘汰 S001-cp002 (last_used=10, pinned=False): redundant：同分片已有更新检查点，且无未完成/恢复引用
- [clock=88] 淘汰 S001-cp004 (last_used=12, pinned=False): redundant：同分片已有更新检查点，且无未完成/恢复引用
- [clock=90] 淘汰 S001-cp006 (last_used=14, pinned=False): redundant：同分片已有更新检查点，且无未完成/恢复引用
- [clock=92] 淘汰 S001-cp008 (last_used=16, pinned=False): redundant：同分片已有更新检查点，且无未完成/恢复引用
- [clock=94] 淘汰 S001-cp010 (last_used=18, pinned=False): redundant：同分片已有更新检查点，且无未完成/恢复引用
- [clock=96] 淘汰 S001-cp012 (last_used=20, pinned=False): redundant：同分片已有更新检查点，且无未完成/恢复引用
- [clock=98] 淘汰 S004-cp002 (last_used=24, pinned=False): redundant：同分片已有更新检查点，且无未完成/恢复引用

最终保留集合 (38/38 单位): ['S000-cp008', 'S001-cp014', 'S004-cp004', 'S004-cp006', 'S004-cp008', 'S004-cp009', 'S002-cp002', 'S002-cp004', 'S002-cp006', 'S002-cp008', 'S003-cp002', 'S003-cp004', 'S003-cp006', 'S003-cp008', 'S003-cp010', 'S003-cp011', 'S005-cp002', 'S005-cp004', 'S005-cp006', 'S005-cp008', 'S005-cp010', 'S005-cp012', 'S006-cp002', 'S006-cp004', 'S006-cp006', 'S006-cp008', 'S006-cp010', 'S006-cp012', 'S006-cp014', 'S008-cp002', 'S008-cp004', 'S008-cp006', 'S008-cp008', 'S008-cp010', 'S007-cp002', 'S007-cp004', 'S007-cp006', 'S007-cp008']
