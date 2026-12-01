某传动设备维修中心负责为型号繁多的减速机寻找替换端盖。技术员拿到的只有工单里一句维修描述、配件图册中的部件照片，以及一份机型—部件—版本适配关系表；外观相近的端盖在图册里往往同时存在多款，凭图选件装不上机的情况反复发生，返工与退换成本居高不下。中心希望在一台离线机器上建立检索服务：从工单描述中识别机型、部件类别与版本约束，用图册照片的外观签名和文本关键词两路召回候选，再沿适配关系表逐条核验候选的机型—部件—版本链，把外观相似度与适配可信度融合成订购建议排序，并对断链候选给出可直接引用的不适配证据；同时要让技术员看得出某部件是外观没召回、文本没召回，还是各款适配链全断。

任务环境与准备：
准备 Python 运行环境并安装 NumPy，用于颜色直方图交叠与形状签名距离的向量化计算。
题目自带的样本生成脚本不联网、不使用外部数据，图片以键值与数组形式直接写出到仓库内文件，不依赖图像文件读取库。
在仓库根目录通过脚本生成样本、适配关系表快照与查询—配件相关性样本，再以命令行入口处理工单并输出候选列表、不适配证据与覆盖缺口诊断。

业务要求：
1. 实现工单查询解析：从描述文本中抽取机型代号、部件类别与版本约束三元要素，机型按内置代号别名表归一，部件类别映射到规范类别词，版本约束解析为带上下界的可比较区间，并把解析结果组织为召回与校验共用的条件对象；缺少机型或部件类别时返回业务错误码 E_QUERY 并指明缺失要素。
2. 实现本地确定性样本构造与加载：按固定种子生成配件元数据、机型—部件—版本适配关系表、部件图册照片的颜色直方图与轮廓形状签名，以及人工标注的查询—配件相关性样本，样本须包含至少一条版本区间冲突的断链案例和一条两路召回均未命中的漏召案例；加载时校验关系表引用完整性与签名维度一致性，字段缺失或引用悬空返回 E_SCHEMA。
3. 实现外观签名比对与文本路召回：外观路按直方图交叠与形状签名距离给出相似度，文本路按机型词、部件类别词与描述关键词的加权匹配给出相关度；两路各自按与配件库规模相关的截断取前若干候选项，合并时按配件标识去重并保留每路的得分与名次贡献，结果中要能看到同一配件是否被两路同时召回。
4. 实现适配链逐条核验：对每个候选沿关系表依次检查机型节点、部件类别节点与版本区间是否贯通，区分链路完整、机型不符、类别不符、版本区间不覆盖与多重引用冲突五类情形，核验时以条件对象中的查询版本为基准进行区间包含判断，并把每类判定记录到候选的校验结果中。
5. 实现外观分与适配可信度的融合重排：适配可信度由适配链贯通程度与版本区间覆盖裕度共同决定，重排时须保证链路完整的候选整体排在断链候选之前，同层内再按融合分降序且以配件标识稳定打破平局；对因融合分被下调而落到同层末尾的候选，要能给出该下调由外观路还是适配路主导的归因记录。
6. 实现不适配原因输出与证据引用：对非完整链的候选逐条给出具体不适配原因，原因文本须指明断在哪一跳（机型、类别或版本区间）并引用关系表中的具体适配记录标识与配套的版本区间数值，使技术员能据引用直接查证；冲突候选需要列出全部互相矛盾的适配记录而非仅取第一条。
7. 实现召回覆盖缺口诊断：对最终候选为空或候选不足的情况，判定是外观路未命中、文本路未命中、两路皆未命中，还是两路召回到的配件适配链全部断开；诊断须按配件标识列出各路召回名次与断链类别，使技术员能区分重新换图、补充描述还是更换机型版本约束。
8. 实现基于固定关系表快照的复核重跑：适配关系表以带版本号的快照形式加载，处理每张工单时绑定当时使用的关系表版本；用同一快照对同一批工单重跑时，候选顺序、融合分量与不适配原因清单需逐字段一致，关系表版本变化后旧工单的校验结论仍可回看其绑定的版本依据。

验收：
以人工标注的查询—配件相关性样本核对召回覆盖、断链类别与重排顺序，同一关系表快照重跑结果逐字段一致。

## 实现说明

本仓库提供一个纯离线、确定性的 Python 检索服务，图像只以颜色直方图与形状签名数组保存，不依赖图像读取库。

- `gearbox_retrieval/query.py`：内置机型别名、规范部件类别与版本区间解析。
- `gearbox_retrieval/recall.py`：外观路、文本路及按配件标识去重的两路合并。
- `gearbox_retrieval/validation.py`：沿快照逐条核验机型、类别、版本和多重引用冲突。
- `gearbox_retrieval/ranking.py`：完整链分层优先的融合重排与下调归因。
- `gearbox_retrieval/diagnostics.py`：外观漏召、文本漏召、双路漏召、全断链和候选不足诊断。
- `gearbox_retrieval/service.py`：工单编排、快照绑定与确定性结果落盘。
- `gearbox_retrieval/sample_generator.py`：固定种子的图册、快照、工单和人工相关性标签生成器。

## 安装

```bash
python3 -m pip install -r requirements.txt
# 可选：安装为本地包并启用 gearbox-retrieval 命令
python3 -m pip install -e .
```

## 生成样本

```bash
python3 generate_samples.py --output-dir data
```

生成结果包括：

- `data/catalog.json`：机型别名、类别别名、配件元数据及外观签名。
- `data/adaptation_snapshot_v1.json` / `data/adaptation_snapshot_v2.json`：两版固定关系表快照。
- `data/work_orders.json`：正常、断链、冲突、双路漏召以及 `E_QUERY` 工单。
- `data/relevance_samples.json`：人工标注的查询—配件相关性、断链类别和重排预期。
- `data/manifest.json`：样本数量、快照版本与指纹。

生成器只使用固定随机种子和 NumPy，同一环境下重复生成文件逐字节一致。

## 工单处理

```bash
python3 -m gearbox_retrieval process \
  --orders data/work_orders.json \
  --snapshot data/adaptation_snapshot_v1.json \
  --output-dir data/results/REL-2026.12.02-V1
```

不指定 `--output-dir` 时默认写入 `data/results/<snapshot_version>`，不同快照不会覆盖同一批次结果。每个工单结果都包含绑定快照版本、快照指纹、逐条证据和结果目录中的 `snapshot_used.json` 副本。

单张工单可直接传描述；外观查询签名通过 JSON 文件补给：

```json
{
  "color_histogram": [0.01, 0.02, 0.90, 0.01, 0.01, 0.01, 0.01, 0.01, 0.01, 0.01, 0.01, 0.01, 0.01, 0.01, 0.01, 0.01],
  "shape_signature": [0.4, 0.5, 0.6, 0.5, 0.4, 0.3, 0.2, 0.3, 0.4, 0.5, 0.4, 0.3]
}
```

```bash
python3 -m gearbox_retrieval run \
  --description "RV40E减速机输出端盖渗油，V2-V4批次，需更换端盖" \
  --appearance-file query_appearance.json \
  --snapshot data/adaptation_snapshot_v1.json
```

颜色直方图与形状签名的维度必须与 `catalog.json` 的 `appearance_dimensions` 一致。工单未提供外观签名时，外观路按未命中处理并出现在覆盖诊断中。

## 复核与验收

同一快照重跑并逐字段比较：

```bash
python3 -m gearbox_retrieval replay \
  --orders data/work_orders.json \
  --snapshot data/adaptation_snapshot_v1.json \
  --results-dir data/results/REL-2026.12.02-V1
```

快照 V2 写入独立目录后，旧工单仍可从 V1 目录回看：

```bash
python3 -m gearbox_retrieval process \
  --snapshot data/adaptation_snapshot_v2.json \
  --output-dir data/results/REL-2026.12.02-V2

python3 -m gearbox_retrieval review \
  --order-id WO-001 \
  --results-dir data/results/REL-2026.12.02-V1
```

用人工相关性样本核对：

```bash
python3 -m gearbox_retrieval verify-labels \
  --orders data/work_orders.json \
  --snapshot data/adaptation_snapshot_v1.json
```

运行单元测试：

```bash
python3 -m unittest discover -s tests -v
```

## 判定规则

- 查询条件缺失机型或部件类别时返回 `E_QUERY`，`error.missing` 列出缺失字段；图册/快照字段缺失、签名维度不一致或引用悬空时返回 `E_SCHEMA`。
- 外观分 = `0.65 * 直方图交叠 + 0.35 * 1/(1+形状签名欧氏距离)`。
- 文本分 = `0.45 * 机型匹配 + 0.30 * 类别匹配 + 0.25 * 加权关键词 Dice`。
- 单路截断数为 `max(3, min(20, ceil(1.5 * sqrt(配件库规模))))`。
- 适配链状态为 `complete`、`model_mismatch`、`category_mismatch`、`version_not_covered`、`reference_conflict`。证据逐条包含 `relation_id`、机型、类别、关系表版本区间和查询版本区间。
- 适配可信度 = `0.80 * 链路贯通分 + 0.20 * 版本覆盖裕度`；未指定版本时按版本通配处理，覆盖裕度记为 `0.5`。
- 融合分 = `0.65 * 外观分 + 0.35 * 适配可信度`。完整链整体排在断链链之前；同层按融合分降序、配件标识升序稳定排序。
- `demotion` 记录候选从外观单路名次下沉到融合名次的变化，并用外观差值与适配差值判定主导路；`dropped_to_layer_end` 标记是否降到同层末尾。
- `coverage.status` 明确区分 `covered`、`appearance_miss`、`text_miss`、`both_miss`、`all_chains_broken` 和 `insufficient`；`route_ranks` 按配件标识给出两路名次与断链类别。

## Python API

```python
from gearbox_retrieval import (
    load_catalog,
    load_snapshot,
    load_work_orders,
    process_batch,
    parse_query,
)

catalog = load_catalog("data/catalog.json")
snapshot = load_snapshot("data/adaptation_snapshot_v1.json", catalog)
orders = load_work_orders("data/work_orders.json")
results = process_batch(orders, catalog, snapshot)

conditions = parse_query("RV40E 输出端盖 V2-V4 渗油")
print(conditions.to_dict())
```
