# 样本说明（固定种子、确定性可复现）

本系统仅使用 Python 3 标准库，无需第三方包或外部服务。所有输入均由固定种子
`SEED=20260117` 在本机确定性生成，同版本下重复运行产物逐字节一致。

## 目录与产物

- `sre_relay/`：程序源码（生成、归一化、评分、聚类、根因、抑制、快照续算、验收）。
- `data/raw_events.json`：多源（nms/agent/log 三种字段风格）原始告警事件流。
- `data/ground_truth.json`：人工标注真值（故障簇成员、根因排序、歧义、重复告警、冲突与对抗样本）。
- `data/suppression_policy.json`：按业务域声明的抑制窗口与硬护栏规则。
- `run/full/result.json`：全量一次运行的完整降噪账目。
- `run/full/snapshot.json`：分阶段持久化快照（含生成端版本、种子、输入指纹、合并链）。
- `run/resume/`：从第 N 轮合并中断后续算的产物。
- `run/verification.json`：逐条验收结论。

## 依赖拓扑

边方向为“调用方 -> 被依赖方（上游）”。四类业务服务通过 auth/cache/mq/db/cfg
等共享底座串联；`shared-bus` 被多业务域同时声明（多域冲突素材），
`unknown-svc` 无业务域归属（归属缺失素材），二者都不会被静默丢弃。

## 故障场景（29 条告警）

| 故障 | 业务域 | 成员 | 根因排序（首位为首要根因） | 歧义 |
| --- | --- | --- | --- | --- |
| I1 | 在线考试 | A1001-A1004 | db `*` > exam-engine `/grade` > exam-api `/submit` | 否 |
| I2 | 直播授课 | A2001-A2004 | mq `*` > live-media `/stream` > live-gw `/push` | 否 |
| I3 | 作业提交 | A3001-A3004 | auth `*` > hw-store `/write` > hw-api `/upload` | 否 |
| I4 | 在线考试 | A4001-A4004 | db `*` 与 cfg `*` 同分并列 > exam-engine `/rules` | 是 |
| I5 | 视频回放 | A5001-A5004 | cache `*` > vod-cdn `/edge` > vod-api `/play` | 否 |

另含 5 条孤立噪声（N6001-N6005）、2 条冲突素材（X7001 多域、X7002 归属缺失）、
1 对跨业务域且无依赖边的对抗样本（Z8001/Z8002，同时刻同级别，专门检验不会被
固定时间窗误抑制）。

## 关联强度三因子

- 拓扑连通距离：同节点 0.55，连通边按 `0.75/跳数` 衰减，不连通为 0，权重 0.60。
- 逻辑时刻邻接度：指数衰减，半衰期 15 个逻辑时刻，权重 0.20。
- 标签相似度：服务名/接口/故障词三层加权 Jaccard，权重 0.20。

合成结果经 `clamp(0,1)` 约束；凝聚式单链聚类阈值 `MERGE_THRESHOLD=0.56`。

## 一键运行

```bash
python3 run_demo.py
# 或
python3 -m unittest discover -s tests -v
```
