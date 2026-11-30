# EVENT OPS / 多声部事件算子工作台

面向乐团数字档案转谱结果的本地算子工作台。它把独立演奏事件索引按分析窗分块映射到嵌入表，执行确定性的 Scatter-Add 聚合，同时给出重复索引裁决、低精度误差账目、分块访存账目和独立参考比对。

项目不连接外部服务。事件清单、嵌入表、档位配置和分析结果都在本地生成；NumPy 仅用于向量化 Gather 与数值计算。

## 快速启动（Linux / WSL Ubuntu）

```bash
cd /path/to/project
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
./run.sh --open
```

若不需要自动打开浏览器：

```bash
./run.sh
# 打开 http://127.0.0.1:8000/
```

也可以直接运行：

```bash
python3 app.py --host 127.0.0.1 --port 8000
```

健康检查：

```bash
curl http://127.0.0.1:8000/api/health
```

## 交互视图

- 左侧选择本地样本、导入完整配置 JSON、修改主分块与比较分块列表、累加精度、舍入规则和参考容差。
- “编辑事件清单与嵌入表”打开原始输入编辑器；支持编辑事件索引、分析窗标记和二维嵌入表。
- “执行整批算子”一次性提交整个批次。重新提交会先清除旧结果，再完整替换为本次结果。
- 结果分五个视图：聚合矩阵、重复裁决、误差账目、分块账目、参考比对。
- “复制 JSON”和“下载结果”导出本次完整结果，便于后续聚类或分析记录。

## 输入格式

配置样本位于 `config/`：

```json
{
  "events": [0, 1, 0, 1],
  "windows": [0, 0, 1, 1],
  "embedding_table": {
    "description": "本地嵌入表",
    "row_labels": ["event_0", "event_1"],
    "values": [
      [0.1, 0.25, -0.75],
      [1.25, -0.5, 0.1]
    ]
  },
  "options": {
    "chunk_size": 8,
    "chunk_sizes": [1, 2, 4, 8, 16, 32],
    "precision": "fp16",
    "rounding": "nearest_even",
    "reference_tolerance": 1e-9
  }
}
```

`embedding_table` 也可直接使用二维数组。`windows` 支持整数或非空字符串标记，但必须与 `events` 等长。

支持的精度档位：

| 配置值 | 含义 |
| --- | --- |
| `fp64` | 不做低精度归整 |
| `fp32` | 每次 Scatter-Add 后归整到单精度 |
| `fp16` | 每次 Scatter-Add 后归整到半精度 |

支持的舍入规则：

| 配置值 | 规则 |
| --- | --- |
| `nearest_even` | 就近偶数（RN） |
| `toward_zero` | 向零截断（RTZ） |
| `toward_positive` | 向正无穷（RUP） |
| `toward_negative` | 向负无穷（RDN） |

## 算子语义

1. **分块 Gather**：沿事件维度按 `chunk_size` 分块，使用 `numpy.take` 逐块读取嵌入行。每个块的输出行严格保持输入事件顺序，尾块同样保持对齐。
2. **确定性聚合**：每个分析窗内固定按“索引值升序 → 原事件位置升序”处理事件。分块只改变 Gather 访存结构，不参与 Scatter-Add 顺序，因此改变分块不会改变聚合、裁决或误差账目。
3. **重复裁决**：同一分析窗内同一索引出现多次时，输出参与者位置、1-based 事件号、合并先后次序，以及每次写入前、贡献值和写入后的累加器快照。
4. **低精度账目**：低精度档位在每次 Scatter-Add 后按统一规则归整，再进入下一次累加。账目按分析窗记录每个嵌入维度相对全精度参考的绝对误差、相对误差、RMSE 和带符号偏差。
5. **分块账目**：对每个分块配置记录块数、块内读取行数、块内唯一行数、块内重复行数、跨块重复行数、峰值块字节和 Gather 耗时。跨块重复统计同一索引是否已在更早的块中被读取。
6. **独立参考**：参考实现逐事件 Gather，再按事件到达顺序执行 float64 Scatter-Add。候选全精度路径与参考路径按窗口、按元素比对；超出容差时输出维度差异及参与事件的位置、索引和贡献值。

说明：低精度聚合结果与全精度参考的差异属于显式舍入代价，不视为算子错误；参考视图分别展示“全精度候选是否一致”和“当前低精度配置是否仍有偏差”。

## 业务错误码

所有校验在计算前完成。校验失败时整批拒绝，不返回部分聚合结果。

| 错误码 | 触发条件 | 配置项示例 |
| --- | --- | --- |
| `E_INDEX_OUT_OF_RANGE` | 事件索引越出嵌入表行范围 | `events[12]` |
| `E_LENGTH_MISMATCH` | 事件索引与分析窗标记长度不一致 | `windows` |
| `E_CHUNK_SIZE_INVALID` | 主分块或比较分块不是正整数 | `options.chunk_size` |
| `E_PRECISION_INVALID` | 精度档位不受支持 | `options.precision` |
| `E_ROUNDING_INVALID` | 舍入规则不受支持 | `options.rounding` |
| `E_EMBEDDING_INVALID` | 嵌入表不是非空、等宽、有限的二维数组 | `embedding_table.values[3]` |
| `E_EVENTS_INVALID` | 事件索引不是整数 | `events[7]` |
| `E_WINDOWS_INVALID` | 分析窗标记类型非法 | `windows[2]` |
| `E_REFERENCE_TOLERANCE_INVALID` | 容差不是非负有限数值 | `options.reference_tolerance` |

HTTP API 对业务校验失败返回 `422`，响应形如：

```json
{
  "ok": false,
  "error": {
    "code": "E_INDEX_OUT_OF_RANGE",
    "config_item": "events[1]",
    "message": "事件索引越出嵌入表行范围。",
    "details": {
      "event_position": 1,
      "index": 3,
      "valid_range": [0, 1],
      "embedding_rows": 2
    }
  }
}
```

## 本地 API 与 CLI

```bash
# HTTP API
curl -sS -X POST http://127.0.0.1:8000/api/execute \
  -H 'Content-Type: application/json' \
  --data-binary @config/standard_event_batch.json

# 单次 CLI 运行
python3 -m workbench.cli config/standard_event_batch.json > result.json
```

API：

- `GET /api/health`：本地引擎健康状态。
- `GET /api/bootstrap`：样本、档位和舍入规则。
- `POST /api/execute`：提交完整配置，返回全部结果。

## 验证

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖：

- 标准 64 事件、10 × 6 嵌入表向量与重复裁决。
- 1/2/3/7/13/64 等多种分块下的逐元素一致性。
- 同一配置重复运行的聚合、裁决和误差账目一致性。
- 四种舍入方向的量级关系和低精度归整。
- 索引越界、长度不一致、非正分块等整批拒绝路径。
- 参考差异的索引与事件定位明细。

## 目录

```text
app.py                         Web 入口
run.sh                         WSL / Linux 启动脚本
workbench/core.py              校验、Gather、聚合、量化、参考与账目
workbench/server.py            本地 HTTP 服务
workbench/cli.py               批处理 JSON CLI
config/*.json                  三个确定性本地样本
static/                        无外部依赖的交互式单页工作台
tests/test_core.py             核心验收测试
```

界面字体使用 Noto Sans SC 的本地子集，授权文本见 `static/fonts/OFL.txt`。
