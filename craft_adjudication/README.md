# 工艺候选偏好裁决工程

本工程完全自包含：工序样本、候选响应、术语表与步骤真值均由固定整数种子在
本地合成，不读取任何真实工序文本，也不依赖线上服务。它完成装载校验、术语
一致性证据、步骤完整性证据、可解释接受/拒绝裁决、同组偏好配对与适配器合并
准入报告，并通过 FastAPI 在回环端口暴露四类接口。

## 目录结构

```
craft_adjudication/
├── terminology.py   # 工艺域术语表、别称、误用面、跨域合法映射、步骤模板
├── models.py        # 样本/候选/待补录数据模型
├── generator.py     # 固定种子合成器（含三类矛盾与边界样本）
├── evidence.py      # 术语证据 + 步骤证据构建
├── adjudication.py  # 接受/拒绝裁决、拒绝理由、PyTorch 复合分
├── pairing.py       # 同组偏好配对与不可配对标记
├── report.py        # 适配器/工序统计与合并准入裁决
├── pipeline.py      # 端到端编排、校验、落盘
├── api.py           # FastAPI 四类接口与 E_ 错误体
├── main.py          # CLI：run 离线跑 / serve 起服务
├── data/            # 落盘 JSON 结果
└── logs/            # 服务与运行日志
```

## 快速开始

```bash
pip install -r requirements.txt

# 离线全流程（生成 + 判定 + 配对 + 报告，结果写入 craft_adjudication/data）
python3 -m craft_adjudication.main run --seed 20241207

# 回环端口启动服务
python3 -m craft_adjudication.main serve --host 127.0.0.1 --port 8107
```

如环境配置了 HTTP 代理，回环调用请绕过代理：

```bash
export NO_PROXY='*' no_proxy='*'
curl -s http://127.0.0.1:8107/health
```

## 四类接口

| 接口 | 方法 | 作用 |
| --- | --- | --- |
| `/api/load` | POST | 按种子装载样本包/候选包并校验、登记待补录 |
| `/api/judge`、`/api/judge-all` | POST | 单条内联判定 / 全量判定 |
| `/api/pair` | POST | 同组偏好配对 |
| `/api/report` | POST | 适配器合并准入裁决报告 |

业务错误统一返回 `E_` 前缀错误码与整数 HTTP 状态码，不返回异常堆栈：

| 错误码 | 状态码 | 触发情形 |
| --- | --- | --- |
| `E_UNKNOWN_PROCESS` | 404 | 未知工序编号 |
| `E_BLANK_CANDIDATE` | 422 | 空白候选文本或缺文本字段 |
| `E_INVALID_THRESHOLD` | 422 | 误用阈值为负数或非整数 |
| `E_NO_PACKAGE` | 409 | 未装载即调用后续接口 |
| `E_LOAD_FAILED` | 400 | 样本/候选结构校验失败 |
| `E_DUPLICATE_CANDIDATE` | 409 | 候选标识重复 |

## 合成数据覆盖的矛盾情形

- 术语正确但步骤缺失（如 `drop`、`merge_drop`）
- 步骤齐全但术语误用（如 `misuse`，陶瓷域“熄火”替代“焖火”）
- 两者皆错（如 `both`、`all_bad`）
- 相邻步骤错位（`swap`）、真值外多余步骤（`extra`）、同句合并两步（`merge*`）
- 术语降级为中性关键词（`soften`），用于产生可信配对分差
- 缺失步骤真值工序（P06）、无样本孤儿候选（P99）、空白候选，全部进入待补录

## 跨域判定规则

同一词面在不同工艺域身份不同（如“焖火”在陶瓷域是规范词，在金属域是
“退火”的误用）。证据构建只使用候选所属工序的域内术语表，并在每条误用证据
中显式记录其在其他域的合法身份与“不跨域套用”策略，保证同一候选在不同域下
规则一致、可由术语表与步骤真值直接复核。

## 可复现性

`python3 -m craft_adjudication.main run --seed <整数>` 重跑同一 seeds 时，
`data/` 下偏好集与裁决报告逐字段一致；测试中以两次落盘的完整 JSON 比对固化
该约束。运行测试：

```bash
python3 -m pytest -q
```
