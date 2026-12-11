# 验收摘要

- 总结果：PASS
- 通过项：23/23
- 耗时：6.2 秒

- [PASS] R1-base：rows=1108180 truth_rows=1108180 active_diff=0 total_diff=0 mismatch_cells=0
- [PASS] R2-base：zero=1721 truth_zero=1721 single=426 truth_single=426 retained=91234 expected=91234
- [PASS] R3-base：max_delta=0.0000pp inv_cell=0 inv_pool=0 spread=0.5938
- [PASS] R7-base：expected=[('P02', 'T06'), ('P03', 'T02'), ('P08', 'T06'), ('P11', 'T01'), ('P12', 'T05'), ('P14', 'T04'), ('P17', 'T03'), ('P19', 'T02'), ('P20', 'T05'), ('P22', 'T02')] actual=[('P02', 'T06'), ('P03', 'T02'), ('P08', 'T06'), ('P11', 'T01'), ('P12', 'T05'), ('P14', 'T04'), ('P17', 'T03'), ('P19', 'T02'), ('P20', 'T05'), ('P22', 'T02')] share=0.0694 bad_segments=278
- [PASS] R8-base：recheck_cells=29 recheck_pools=12 archive_pools=12
- [PASS] R1-nodrift：rows=1108180 truth_rows=1108180 active_diff=0 total_diff=0 mismatch_cells=0
- [PASS] R2-nodrift：zero=1731 truth_zero=1731 single=426 truth_single=426 retained=91234 expected=91234
- [PASS] R3-nodrift：max_delta=0.0000pp inv_cell=0 inv_pool=0 spread=0.5948
- [PASS] R7-nodrift：expected=[('P02', 'T06'), ('P03', 'T02'), ('P08', 'T06'), ('P11', 'T01'), ('P12', 'T05'), ('P14', 'T04'), ('P17', 'T03'), ('P19', 'T02'), ('P20', 'T05'), ('P22', 'T02')] actual=[('P02', 'T06'), ('P03', 'T02'), ('P08', 'T06'), ('P11', 'T01'), ('P12', 'T05'), ('P14', 'T04'), ('P17', 'T03'), ('P19', 'T02'), ('P20', 'T05'), ('P22', 'T02')] share=0.0694 bad_segments=278
- [PASS] R8-nodrift：recheck_cells=23 recheck_pools=11 archive_pools=13
- [PASS] R1-scale：rows=3296287 truth_rows=3296287 active_diff=0 total_diff=0 mismatch_cells=0
- [PASS] R2-scale：zero=1718 truth_zero=1718 single=426 truth_single=426 retained=91234 expected=91234
- [PASS] R3-scale：max_delta=0.0000pp inv_cell=0 inv_pool=0 spread=0.6037
- [PASS] R7-scale：expected=[('P02', 'T06'), ('P03', 'T02'), ('P08', 'T06'), ('P11', 'T01'), ('P12', 'T05'), ('P14', 'T04'), ('P17', 'T03'), ('P19', 'T02'), ('P20', 'T05'), ('P22', 'T02')] actual=[('P02', 'T06'), ('P03', 'T02'), ('P08', 'T06'), ('P11', 'T01'), ('P12', 'T05'), ('P14', 'T04'), ('P17', 'T03'), ('P19', 'T02'), ('P20', 'T05'), ('P22', 'T02')] share=0.0694 bad_segments=278
- [PASS] R8-scale：recheck_cells=27 recheck_pools=12 archive_pools=12
- [PASS] R4-drift-main：kernel=(P07,37) truth=(P07,37)
- [PASS] R4-nodrift-fp：any_detected=False first=''
- [PASS] R4-drift-suite：pool_acc=1.000 (20/20) segment_hit=1.000 (20/20)
- [PASS] R5-throughput-base：rps=19948191 mean=55.6ms p95=72.8ms max=79.2ms threads=8
- [PASS] R6-tier-lowmem：rss=75.9MiB rps=16096136 p95=71.6ms
- [PASS] R6-tier-highthroughput：rss=160.3MiB rps=27284173 max=128.3ms p95=128.3ms
- [PASS] R6-tier-choice：tier_L=True
- [PASS] PERF-single-thread-reference：rps=5709491 p95=203.0ms max=203.0ms rss=63.4MiB
