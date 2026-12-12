# 验收记录

验证日期：2026-12-12  
环境：Linux/WSL Ubuntu，Python 3.14，单进程，仅标准库。

## 自动化测试

```bash
python3 -m unittest discover -s tests -v
```

结果：4 项通过，覆盖别名规范化、重复故障跨来源/跨时刻归并、任务挂起与撤销
去重、未完工停机占用保持、SQLite 查询、以及逆序分块一致性。

## 满载业务与资源验收

数据规模：

- 450 台织机
- 8000 次停机
- 320000 条任务/故障事件
- 6 个订阅终端
- 1,920,000 次逐事件终端裁决

命令：

```bash
python3 -m loom_bus generate \
  --output-dir /home/liang/loom_work/demo1 \
  --looms 450 --stops 8000 --events 320000 --seed 42

python3 -m loom_bus run \
  --input-dir /home/liang/loom_work/demo1 \
  --output-dir /home/liang/loom_work/final48idx \
  --profile lean

python3 -m loom_bus validate \
  --data-dir /home/liang/loom_work/demo1 \
  --output-dir /home/liang/loom_work/final48idx \
  --truth /home/liang/loom_work/demo1/ground_truth.json
```

结果：

| 项目 | 实测 | 结论 |
|---|---:|---|
| 停机处置 | 8000 | 与真值逐条一致 |
| 重复处置 | 0 | 达标 |
| 缺失处置 | 0 | 达标 |
| 投递/过滤裁决 | 1,920,000 | 逐条一致 |
| 越界投递 | 0 | 达标 |
| 漏投 | 0 | 达标 |
| 原因条目缺失/多余 | 0 | 达标 |
| 在途任务漏挂起 | 0 | 达标 |
| 撤销非挂起任务 | 0 | 达标 |
| 重复撤销 | 0 | 达标 |
| 完工后残留占用 | 0 | 达标 |
| 交接已释放处置 | 8000 | 覆盖要求 |
| 交接错误并入已释放集合 | 0 | 达标 |
| 首事件至末事件处置吞吐 | 52321.36 事件/秒 | 40000 档达标 |
| 全流程含落盘吞吐 | 47165.06 事件/秒 | 参考值 |
| 峰值 RSS | 125.26 MiB | 160 MiB 档达标 |

题面上限规模另行验证：600 台织机、8000 次停机、800000 条事件、6 个终端、
480 万次裁决。实测首事件至末事件吞吐 60304.59 事件/秒，全流程含落盘
57497.83 事件/秒，峰值 RSS 156.42 MiB；同时满足 60000/256 MiB 与
40000/160 MiB 两档，业务对账仍为 0 差异。

## 未完工停机与查询验收

额外批次：420 台织机、5000 次停机、300000 条事件，其中最后 20 次停机未完工。

结果：

- 4980 次处置进入已释放集合。
- 20 次未完工处置进入 `occupying_set`，与已释放集合无交集。
- 20 台织机保持占用；按织机查询 20 台、按轴位查询 89 个，结果与
  `occupancy.json` 逐条一致。
- 所有已完工处置对应的轴位均出现在释放明细中，残留完工占用为 0。

## 分块一致性

```bash
python3 -m loom_bus check-chunks \
  --data-dir /home/liang/loom_work/demo1 \
  --output-dir /home/liang/loom_work/chunkcheck4 \
  --profile lean
```

整文件、逆序 4 分块、轮转分块三种送达方式：

- `dispositions.jsonl` SHA-256 相同
- `occupancy.json` SHA-256 相同
- `dispatch_stream.jsonl` SHA-256 相同
- `delivery_manifest.json` SHA-256 相同
- 差异文件数：0

## 中断恢复

在 300000 条事件批次上，以 20000 条检查点运行并在约 100000 条处强杀；
随后使用 `--resume` 继续。最终：

- `dispositions.jsonl` 与不中断运行逐字节一致
- `occupancy.json` 逐字节一致
- `dispatch_stream.jsonl` 逐字节一致
- `delivery_manifest.json` 逐字节一致
