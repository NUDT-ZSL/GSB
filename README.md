# 机场地面保障网络时钟偏差与链路时延估计

本项目针对摆渡车、行李车、加油车随车终端与保障调度平台之间的成对往返测量，完成终端本地时钟偏差、路径单向时延、切换突变和异常链路的分段估计。全部数据、SQLite 数据库和 HTTP 服务均在本机运行。

## 快速开始

```bash
python3 -m pip install -r requirements.txt
python3 -m gsb.cli generate --seed 20261129 --out data/network_project --force
python3 -m gsb.cli report --project data/network_project --db data/gsb.sqlite3
python3 -m gsb.cli verify --project data/network_project
python3 -m gsb.cli run --project data/network_project --db data/gsb.sqlite3 --host 127.0.0.1 --port 8000
```

浏览器打开 `http://127.0.0.1:8000/` 可查看逐终端偏差/时延回放、真值对照和异常链路表；OpenAPI 文档位于 `http://127.0.0.1:8000/docs`。

首次启动服务时若 `data/network_project/manifest.json` 不存在，会自动按默认种子生成工程。直接运行 `uvicorn gsb.api:app --host 127.0.0.1 --port 8000` 也可启动，项目路径和数据库路径可由 `GSB_PROJECT_DIR`、`GSB_DB_PATH` 覆盖。

## 固定种子工程

默认种子为 `20261129`，工程包含：

- 8 个随车终端，涵盖行李牵引车、加油车和摆渡车。
- 26 条无向链路，包括无线接入链路与地面骨干链路。
- 7 个按平台逻辑时钟排序的移动/基础切换事件。
- 1166 条可估计测量，另有 4 条可定位结构错误记录。
- 4 次真实时钟偏差跳变、4 条真值劣化链路时段、1 个切换暂态和 3 条注入异常测量。

工程文件：

```text
data/network_project/
  manifest.json
  terminals.json
  topology.json
  measurements.jsonl
  events.json
  ground_truth.json
  checksums.json
```

字段和时间约定见 [docs/FORMAT.md](docs/FORMAT.md)。

## 估计方法

记终端发送、平台接收、平台发送、终端接收的整数微秒时刻为 `t1..t4`，定义：

```text
rtt      = (t4 - t1) - (t3 - t2)
one_way  = rtt / 2
bias     = ((t4 - t3) - (t2 - t1)) / 2
```

其中 `bias = terminal_clock - platform_clock`。偏差初值也可写成对下行区间减去 `one_way`、对上行区间加上 `one_way` 后取往返中点，因此在对称路径假设下与上式等价。

每条测量提供两个观测：时钟偏差和路径单向时延。递推滤波维护二维状态 `[bias, one_way]` 及协方差：

- 普通时段采用小过程噪声，链路切换事件后的 4 个样本采用高过程噪声，并为事件当步追加切换噪声。
- 测量间隔超过 `3 s` 时先按 `dt / 3 s` 放大协方差，再叠加过程噪声，避免长时间中断后过度自信。
- 偏差新息使用长度 5 的滑窗，统计量为窗口内 `max(|innovation| / sqrt(S))`，阈值 `4.0`，同时要求窗口内绝对新息均值至少 `200 us`。
- 触发后把偏差状态跳到当前偏差观测、清零协方差交叉项、提高协方差并开启新的跳变段。检测段可从 `/api/terminals/{id}/segments` 独立追溯。
- 输出每个接受/拒绝步骤的状态、方差、单向时延 95% 区间、新息、滑窗统计量、关联事件和分段编号。

拒绝规则为 `rtt <= 0` 或 `one_way > 2 * 路径基准时延`。拒绝项保留原始四时间戳和拒绝原因，不更新滤波状态。

## 链路异常归因

分析器把接受测量按 4 秒滚动时间窗分组，以 `观测单向时延 - 路径基准时延` 为超额时延，在路径链路关联矩阵上求非负最小二乘，得到每个窗口的链路归因向量。多链路同时异常时按超额时延排序输出归因顺序。

- 多个终端同时经由同一链路出现超额时，判为 `link_degradation`，并输出主导链路和归因顺序。
- 仅一个终端异常且伴随切换后未收敛窗口时，判为 `clock_bias_unconverged`，避免把切换暂态误判为链路劣化。
- 单终端无线异常会延伸到同终端连续的原始超额样本，以给出尽量准确的起止时段。

## 持久化与增量

SQLite 数据库由 Python 标准库 `sqlite3` 创建，不使用独立数据库服务。主要表包括：

`terminals`、`links`、`events`、`measurements`、`structural_errors`、`estimates`、`terminal_runtime`、`anomalies`、`batches`。

每个接受样本的估计和滤波状态快照均按终端保存。状态向量和协方差以 IEEE-754 浮点十六进制字符串写入 JSON，重启后以 `float.fromhex` 恢复，保证已保存前缀逐位不变。

`python3 -m gsb.cli verify` 会验证：

- 相同种子生成文件哈希一致。
- 先处理 60 条/终端、关闭并重启续算，保存前缀哈希、重启前缀哈希和全量运行前缀哈希完全一致。
- 续算后的全部估计与全量运行逐位一致。
- 历史事件增量重算结果，与“将该事件预先加入后从零全量运行”逐位一致。

验收结果写入：

```text
artifacts/verification.json
artifacts/verification_report.json
artifacts/verification_report.md
```

## HTTP 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/status` | 工程、批次、计数与滤波配置 |
| GET | `/api/terminals/{id}/bias?start_us=&end_us=` | 偏差/时延序列、方差、95% 区间、突变和未收敛标记 |
| GET | `/api/terminals/{id}/replay?include_truth=true` | 原始时刻、逐时刻估计与真值回放 |
| GET | `/api/terminals/{id}/segments` | 相邻突变之间的独立可追溯段 |
| GET | `/api/terminals/{id}/checkpoint` | 最近持久化检查点 |
| GET | `/api/links/{id}/anomalies` | 指定链路异常时段与归因 |
| GET | `/api/anomalies` | 全部异常链路时段 |
| GET | `/api/report` | 完整验收报表 |
| POST | `/api/events` | 提交移动/切换事件，仅重算受影响终端 |
| POST | `/api/measurements` | 增量提交测量；`process=false` 可留待续算 |
| POST | `/api/resume` | 从各终端最近持久化状态继续处理待处理测量 |

提交事件示例：

```bash
curl -s http://127.0.0.1:8000/api/events \
  -H 'Content-Type: application/json' \
  -d '{
    "event_type": "handover",
    "terminal_id": "T06",
    "time_us": 1800000106000000,
    "from_access_point_id": "AP3",
    "to_access_point_id": "AP4",
    "reason": "local_review"
  }'
```

响应包含 `recomputed_terminals`，以及每个受影响终端从哪个检查点接续、重算样本数、偏差/时延前后最大与平均差异。

## 当前固定种子验收摘要

- 接受 / 拒绝 / 结构错误：`1163 / 3 / 4`
- 时钟偏差 95% 区间覆盖：`1163 / 1163`
- 单向时延 95% 区间覆盖：`1163 / 1163`
- 注入异常测量正确剔除：`3 / 3`
- 真实时钟跳变关联：`4 / 4`
- 真值异常链路全部检出；两条叠加链路在归因顺序中同时给出
- 续算与增量重算逐位等价验证：通过

## 测试

```bash
python3 -m pytest
```

测试覆盖固定种子确定性、结构异常定位、滤波拒绝与跳变、链路归因、HTTP 查询/提交、SQLite 续算和增量事件等价性。
