# 按查询检索统计报告

| 查询 | 主题词 | 年份窗口 | 密级 | 合并 | 交付命中 | 跳跃/参考 | 解压块/总块 | 解压占比 | 压缩字节 | 跳过块 | 差异 | 一致性 | 回退 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Q01-经济合同-年份窗口 | 经济,合同 | 2000~2010 | public | intersect | 53 | 53/53 | 41/145 | 28.28% | 1353 | 104 | 0 | 一致 | 否 |
| Q02-人事-近年公开内部 | 人事 | 2015~2024 | public,internal | intersect | 477 | 477/477 | 19/71 | 26.76% | 615 | 52 | 0 | 一致 | 否 |
| Q03-基建交通-早年并集 | 基建,交通 | 1990~2005 | public | union | 926 | 926/926 | 60/145 | 41.38% | 1980 | 85 | 0 | 一致 | 否 |
| Q04-医疗-档案号区间跳跃 | 医疗 | 1985~2024 | public | intersect | 303 | 303/303 | 19/72 | 26.39% | 627 | 53 | 0 | 一致 | 否 |
| Q05-教育民生司法-三词交集 | 教育,民生,司法 | 2005~2015 | public | intersect | 9 | 9/9 | 63/213 | 29.58% | 2079 | 150 | 0 | 一致 | 否 |
| Q06-能源财务-全密级并集 | 能源,财务 | 1985~2024 | public,internal,secret,confidential,top_secret | union | 4362 | 4362/4362 | 149/149 | 100.00% | 4872 | 0 | 0 | 一致 | 否 |
| DRILL-JUMP-跳跃表max篡改 | 经济 | 1985~2024 | public,internal,secret,confidential,top_secret | intersect | 32 | 0/32 | 0/72 | 0.00% | 0 | 72 | 32 | 不一致(jump_range_error) | 是:jump_range_error |
| DRILL-DECODE-压缩字节翻转 | 医疗 | 1985~2024 | public,internal,secret,confidential,top_secret | intersect | 32 | 0/32 | 1/72 | 1.39% | 33 | 71 | 32 | 不一致(decode_error) | 是:decode_error |

## 失败案例分类（差异文档）
- `DRILL-JUMP-跳跃表max篡改` 差异 32 条，首差文档 `6200`；密级分布 {'confidential': 1, 'internal': 11, 'public': 15, 'secret': 4, 'top_secret': 1}；年份边界分布 {'inside_window': 32}
- `DRILL-DECODE-压缩字节翻转` 差异 32 条，首差文档 `271`；密级分布 {'confidential': 4, 'internal': 8, 'public': 14, 'secret': 4, 'top_secret': 2}；年份边界分布 {'inside_window': 28, 'lower_edge': 4}
