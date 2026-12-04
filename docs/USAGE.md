# 隧道巡检回传离线裁决台

纯 Python 标准库实现，离线生成确定性的巡检回传样本，把端到端时延拆成
**排队等待 / 执行时延 / 依赖等待** 三段，完成尾请求归因、SLO 错误预算核算、
超时主导归因与容量调整建议，并通过只读 HTTP 接口回看。

## 运行

```bash
# 1. 生成样本、分解归因并写入 sqlite3（产物在 out/）
python3 run.py generate --config configs/sample.json --output-dir out

# 2. 复跑并校验 events.json / report.json 逐字节一致
python3 run.py verify --config configs/sample.json --output-dir out

# 3. 启动只读查询服务（仅 GET/HEAD，写方法返回 405）
python3 run.py serve --output-dir out --host 127.0.0.1 --port 8080

# 4. 单元测试（人工真值、解析分位、SLO 边界、只读 API）
python3 -m unittest discover -s tests -v
```

## 关键口径

- 时间单位为相对时段起点的整数逻辑毫秒，区间统一左闭右开 `[start, end)`。
- 三段分解：`queue = process_start - arrival`；依赖段取依赖区间**并集**；
  `exec = (process_end - process_start) - dependency`；
  入账前强制校验三段之和等于 `process_end - arrival`。
- 分位选择采用整数序号 nearest-rank：序号 `k = ceil(p/100 * n)`（1 基），
  同分按请求标识字典序，报告中给出边界序号、边界请求与相邻取值，无插值。
- 多资源在同一毫秒重叠时按涉及资源数等权分摊，各资源分摊之和恒等于依赖并集长度。
- SLO 以 `端到端时延 > 阈值` 判超时；恰好等于阈值不消耗预算，阈值 +1 消耗 1 毫秒预算。
- 超时主导归因取三段占比最高者；前两名差距小于 `tie_precision` 时标记
  `review` 并列待复核，不强行给唯一结论。

## 只读查询接口

| 路径 | 说明 |
| --- | --- |
| `GET /health` | 存活检查 |
| `GET /api/runs` | 库内运行批次 |
| `GET /api/windows` | 窗口序号列表 |
| `GET /api/anomalies` | 异常请求及不入账原因 |
| `GET /api/interface?interface=&window=` | 某接口某窗口三段明细、预算与窗口内归因 |
| `GET /api/budget?interface=` | 某接口逐窗口预算余额、燃烧率与告警 |
| `GET /api/diff?interface=&window_a=&window_b=` | 同接口两个窗口归因构成差异对照 |
| `GET /api/recommendations` | 按证据强度排序的限流/并发调整建议 |

所有接口支持可选 `run_id` 参数，缺省取最近一次运行。

## 产物

- `out/events.json`：确定性请求事件流（含异常样本原始记录）。
- `out/report.json`：分解校验、窗口尾请求归因、主导切换、SLO 预算、超时归因与建议。
- `out/adjudicator.db`：sqlite3 本地库，表结构见 `tunnel_adjudicator/storage.py`。
