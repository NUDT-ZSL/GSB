# 持久化归因结果目录

`python3 -m attribution run --store runs ...` 会把报告写入
`runs/history/<batch_id>.report.json`，并维护 `runs/history/index.json` 批次索引。

回查与比对：

- `python3 -m attribution fetch --batch-id <批次标识> --section suggestions`
- `python3 -m attribution history`
- `python3 -m attribution compare --batch-a <调整前批次> --batch-b <调整后批次>`

生成的 JSON 报告不纳入版本管理，目录通过 `.gitkeep` 保留。
