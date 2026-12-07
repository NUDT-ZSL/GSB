# 组提交裁决内核 (group_commit_kernel)

确定性、可在本机反复运行的组提交（group commit）模拟与裁决内核。
纯 Python 3 标准库 + sqlite3，整数逻辑时间步，不依赖真实 fsync 或外部数据库。

## 运行

```bash
python3 main.py              # 运行全部样本 + 异常配置 + 验收核对
python3 main.py --txn 1016   # 按事务号回查账本（批次/确认时刻/重试次数/持久状态）
```

输出写入 `output/`：`report_<sample>.json`（队列、批次账本、逐事务确认、
延迟分位值、基准对照、验收项）、`edge_cases.json`、`ledger.db`（SQLite 账本）。

## 语义约定

- 提交队列按 `(commit_time, 到达序号)` 稳定排序，队列位置与累计字节确定。
- 批窗口自首个入队事务的入队时刻起算，窗口边界为闭区间；达到单批上限立即
  封批（`SIZE_CAP`），否则窗口到期按已到达数量封批（`WINDOW_EXPIRY`）。
- 每批一次模拟 fsync，批内全部事务确认时刻 = 该批 fsync 完成时刻。
- 失败注入按 fsync 尝试序号命中：全批失败则整批回滚重排；部分失败则批内
  尾部若干事务回滚重排，已确认事务永不回退。重试超过上限标记 `ABANDONED`。
- 非持久事务不参与刷盘，在提交时刻直接确认，不计入持久集合。
- 基准为逐事务独立 fsync（同一请求流、同一种子派生的刷盘耗时）。

## 业务码

`OK`、`WINDOW_ZERO_DEGENERATE`、`CAP_ONE_DEGENERATE`、
`MIXED_DURABILITY_SPLIT`、`RETRY_EXHAUSTED_ABANDONED`、
`INVALID_CONFIG_REJECTED`（非法配置前置拒绝，不静默丢弃请求流）。

## 验收

`groupcommit/verify.py` 核对：无重复确认、批次覆盖不重不漏、确认时刻不早于
刷盘完成、与基准持久集合一致（允许差异恰等于放弃清单）、已确认不回滚；
另核对账本重建逐字段一致与主样本整跑重放一致。
