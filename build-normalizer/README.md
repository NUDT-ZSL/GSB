# build-normalizer：多版本工作负载资源请求整形工具

本地运行、无需 Kubernetes 集群。读取固定种子生成的多版本工作负载清单，按
`apiVersion` 解析 Pod 模板中的容器级 `resources.requests`，统一换算为内部整数
模型，识别超额请求并分级截取，输出可逐字段审计的差异与兼容报告。

## 环境准备

```bash
python3 -m pip install -r requirements.txt   # PyYAML、jsonschema
```

## 目录结构

```text
build-normalizer/
├── config/
│   ├── rules.yaml                 # 默认值、上限阈值、超额分级、版本解析规则
│   └── schemas/                   # 规则与工作负载的 JSON Schema
├── normalizer/
│   ├── units.py                   # 单位词法与精确整数换算（Decimal，ROUND_HALF_UP）
│   ├── config.py                  # 规则加载、Schema 校验、阈值预换算
│   ├── generator.py               # 固定种子确定性清单生成器
│   ├── parser.py                  # 按 apiVersion 解析、错误码、默认填充、超额截取
│   ├── reports.py                 # 归一化/超额/差异/跨版本兼容四类视图
│   ├── aggregate.py               # 指纹增量聚合视图
│   ├── io_utils.py                # 确定性 YAML 读写
│   └── cli.py                     # 命令行入口
├── data/workloads.yaml            # 生成的多文档清单（20 个工作负载）
├── output/                        # 全部输出文件
└── tests/                         # unittest 用例（15 个）
```

## 使用方式

```bash
# 1. 生成固定种子清单（重复运行逐字节一致）
python -m normalizer.cli generate

# 2. 整形并产出全部报告与聚合视图
python -m normalizer.cli run

# 3. 仅重算增量聚合视图（指纹未变的工作负载直接复用）
python -m normalizer.cli aggregate

# 运行测试
python -m unittest discover -s tests -t .
```

## 内部模型与换算

| 维度 | 清单写法 | 内部单位 | 说明 |
| --- | --- | --- | --- |
| cpu | `2`（核）、`1500m`（毫核） | 毫核 millicores | `1` = 1000m |
| memory | `2Gi`、`512Mi`、`1.5G`、`250M` | MiB | 支持二进制 Ki/Mi/Gi 与十进制 K/M/G |
| ephemeral-storage | 同内存 | MiB | 旧版缺失时按规则兜底 |

换算全程使用 `decimal.Decimal`，按 `ROUND_HALF_UP` 取整，不使用浮点；
例如 `1.5G -> 1431 MiB`、`250M -> 238 MiB`。

## 稳定业务错误码

| 错误码 | 触发条件 |
| --- | --- |
| `E_UNIT` | 数字可解析但单位后缀无法识别（如 `500u`、`8XYZ`） |
| `E_INVALID` | 值非法（非数字、空值、负数、结构/Schema 校验失败、无匹配解析规则） |
| `E_MISSING` | Pod spec、容器列表或容器 `resources.requests` 资源段缺失 |

每个错误都带稳定的 `field_path`（如
`spec.template.spec.containers[0].resources.requests.cpu`）。字段级缺失不视为
错误，而是按版本规则填默认值并在差异清单中留痕。

## 超额分级（阈值见 `config/rules.yaml`）

阈值：cpu 4000 毫核、memory 8192 MiB、ephemeral-storage 20480 MiB。
请求值 / 阈值达到 `1.5`、`2`、`4` 倍分别标记 `L1`、`L2`、`L3`，并把有效值
截取到上限；原因文本指明维度、请求值、阈值、比值与等级。

## 输出文件（`output/`）

- `normalized_requests.yaml`：调度器消费的规范化请求，含工作负载标识、容器名、
  来源 `apiVersion`、整形后有效值、原始请求值与逐字段溯源。
- `overage_markers.yaml`：超额标记清单（等级、触发维度、截取结果、原因）。
- `diff_report.yaml`：逐字段前后差异，含旧值、新值、变更类型
  （`unit_conversion` / `default_fill` / `overage_clamped`）与变更来源，
  遍历顺序固定。
- `compatibility_report.yaml`：按 `build-equivalence-group` 标签做跨版本一致性
  判定；等价量整形后内部模型必须相同，旧版不支持的语义差异（如
  `apps/v1beta1` 无 ephemeral-storage）逐字段列出原因，不静默丢弃。
- `parse_errors.yaml`：三类业务错误码明细。
- `aggregate_view.yaml`：按工作负载与维度聚合的整形前后总量、总量变化与超额项
  数量；纯数据视图，重复运行字节一致。
- `aggregate_ledger.yaml`：本次增量重算/复用/新增/删除的工作负载账本。
- `aggregate_state.json`：工作负载指纹与历史聚合值，支撑增量重算。

## 确定性保证

- 生成器固定种子（`SEED = 20261205`），手工边界案例 + 固定种子随机案例，
  YAML 统一 `sort_keys` 输出，重复生成逐字节一致。
- 所有输出走统一的确定性 dump，无时间戳、无随机顺序；资源维度、容器、工作负载
  均按固定顺序遍历。
- 增量聚合以整形后内部模型的 SHA-256 指纹判定：未变化工作负载复用历史聚合值，
  仅重算新增或修改的工作负载。
