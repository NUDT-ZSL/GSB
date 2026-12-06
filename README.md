# 电池可靠性试验优先级推荐服务

本机离线服务将电池批次台账、充放电曲线摘要、历史试验案例与失效模式映射连成可检索的推荐依据。服务只用 Python 标准库 `sqlite3` 和 `http.server` 持久化、查询并提供接口，不引入额外数据库或 Web 服务进程。

## 快速启动

要求 Python 3.10 及以上。

```bash
python3 -m pip install -r requirements.txt
python3 generate_samples.py
python3 -m battery_lab.server --host 127.0.0.1 --port 8000
```

打开 `http://127.0.0.1:8000/` 使用只读演示页。

首次启动会自动创建 `data/battery_lab.sqlite3`、建表并导入 `data/samples/*.json`。样本文件缺失时，服务也会按 `battery_lab/config.json` 中的固定种子自动生成。

常用参数：

```bash
python3 -m battery_lab.server --port 8000 --reset-db
python3 -m battery_lab.server --db /tmp/battery_lab.sqlite3
python3 -m battery_lab.server --config /path/to/config.json
```

## 本地样本

`generate_samples.py` 和 `battery_lab/sample_generator.py` 使用固定随机种子 `20261207` 生成以下确定性数据：

- `data/samples/batches.json`：批次台账、曲线摘要、循环区间、容量保持率与内阻。
- `data/samples/history.json`：往期试验项目、失效模式、工况、循环区间与异常特征。
- `data/samples/failure_modes.json`：失效模式与异常特征映射。
- `data/samples/test_items.json`：试验项目、工位类型与占用代价。
- `data/samples/association_rules.json`：化学体系、循环区间等关联/排除规则。
- `data/samples/known_failure_labels.json`：人工批次已知失效模式与建议核对试验项，仅供验收参考，不参与排序。

样本包含正常批次、平台电压下移、内阻增长、热异常、异常尖峰、无同体系历史案例、缺少温度记录、循环过少以及缺少完整曲线等场景。

## 特征与归一化

服务从曲线摘要中提取四项特征：

| 字段 | 含义 |
| --- | --- |
| `platform_voltage_offset_mv` | 放电中段平台电压相对该化学体系参考值的偏移，单位 mV |
| `resistance_rise_rate_mohm_per_100_cycles` | 内阻随循环次数的线性上升速率，单位 mΩ/100 循环 |
| `abnormal_spike_frequency_per_100_cycles` | 基于局部中值残差的孤立电压尖峰频次，单位次/100 循环 |
| `temperature_rise_rate_c_per_cycle` | 按归一化循环时序拟合的温升速率，单位 °C/循环 |

温升使用归一化时间轴，且平台电压、尖峰与内阻特征不依赖绝对时间轴，因此同一体系内将 `elapsed_s` 等时序定量缩放不会改变特征向量与相对排序。

每个化学体系独立使用其历史案例的中位数与四分位距做稳健归一化：

```text
z = (raw - median) / IQR
```

IQR 退化时依次回退到 MAD、标准差和单位尺度，归一化参数与样本数随响应输出，便于核查。

## 推荐逻辑

1. 批次必须存在，且曲线裸数据满足完整结构；不存在返回 `404 E_BATCH_MISSING`，缺曲线返回 `422 E_CURVE_INCOMPLETE`。
2. 只用同化学体系历史案例生成候选试验项。若一个同体系案例都没有，响应显式给出 `NO_SAME_CHEMISTRY_EVIDENCE`。
3. 案例相似度同时使用归一化特征距离与循环区间重叠度：

```text
feature_similarity = 1 / (1 + RMS(feature_z_distance))
case_similarity = 0.72 * feature_similarity + 0.28 * cycle_overlap
```

4. 关联规则逐项审计。化学体系不符、循环区间与规则适用区间不相交的候选被排除，响应记录命中的 `rule_id`、`reason_code` 与说明。
5. 存活候选按配置权重排序：

```text
total = similarity_weight * similarity
      + urgency_weight * urgency
      - cost_weight * cost_penalty
```

6. 总分为 6 位小数；同分严格按 `test_item_id` 升序打破并列。
7. 低于 `low_confidence_threshold` 的推荐标记 `low_confidence=true`，并输出补测建议。

权重、工位代价、低置信阈值与化学体系参考平台均在 `battery_lab/config.json` 中读取。

每条推荐都包含 `score_breakdown` 的相似度分、紧迫度分、代价惩罚、权重与加权贡献；`evidence_chain` 包含采纳的案例编号、案例相似度、命中异常特征及其归一化值、失效模式标签和原始异常描述。

## HTTP 接口

所有 JSON 响应使用排序键、紧凑分隔符和固定小数位，不含动态时间戳；同一批次相同数据与配置的推荐响应体逐字节一致，并会写入 `recommendation_snapshots` 表。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/`、`/demo` | 只读演示页 |
| `GET` | `/health` | 健康检查 |
| `GET` | `/api/batches` | 批次列表 |
| `GET` | `/api/batches/{batch_id}` | 批次台账详情 |
| `GET` | `/api/batches/{batch_id}/recommendations` | 推荐、证据链与排除审计 |
| `GET` | `/api/recommend?batch_id={id}` | 推荐接口查询式别名 |
| `GET` | `/api/recommendations/{batch_id}` | 推荐接口路径式别名 |
| `POST` | `/api/recommend` | JSON 请求体 `{"batch_id": "..."}` |
| `GET` | `/api/cases/{case_id}` | 回查历史案例及失效模式 |
| `GET` | `/api/failure-modes` | 失效模式映射 |
| `GET` | `/api/failure-modes/{failure_mode_id}` | 单个失效模式 |
| `GET` | `/api/rules` | 关联与排除规则 |

推荐响应主要字段：

- `feature_vector`：原始特征、归一化值、可用性原因、循环区间与归一化参数。
- `recommendations`：按序推荐、三项分值明细、采纳案例、特征命中、失效模式、低置信标记与补测建议。
- `excluded_candidates`：被排除候选、支撑案例、`exclusion_rule_ids` 与逐规则原因。
- `basis_status` / `basis_message`：同体系依据状态。
- `acceptance_reference`：人工标签核对信息，明确标注不参与排序。

示例：

```bash
curl http://127.0.0.1:8000/api/batches/B-2026-003/recommendations
curl http://127.0.0.1:8000/api/cases/CASE-002-NMC
curl -X POST http://127.0.0.1:8000/api/recommend \
  -H 'Content-Type: application/json' \
  -d '{"batch_id":"B-2026-003"}'
```

## SQLite 表

- `batches`：批次台账与曲线摘要 JSON。
- `history_cases`：历史案例、工况、特征、失效模式与循环区间。
- `failure_modes`、`test_items`、`association_rules`：映射、项目与规则。
- `feature_normalizers`：各化学体系四项特征的中位数、IQR、尺度与回退方式。
- `known_failure_labels`：人工验收标签。
- `recommendation_snapshots`：按批次保存的确定性响应体。

页面和 API 数据均来自同一服务进程对 SQLite 的读取，不启动第二个服务。

## 验收与测试

```bash
python3 -m pip install -r requirements-dev.txt
python3 generate_samples.py
python3 -m pytest -q
```

测试覆盖：

- 固定种子样本逐文件字节一致。
- 四项特征值与人工模式核对。
- 曲线时序整体缩放后特征值不变。
- 化学体系稳健归一化与参数回查。
- 规则排除编号、无同体系依据、低置信补测提示。
- 推荐证据链案例和失效模式可从 SQLite 回查。
- HTTP `404 E_BATCH_MISSING`、`422 E_CURVE_INCOMPLETE`、GET/POST 推荐响应以及重复请求字节一致。
