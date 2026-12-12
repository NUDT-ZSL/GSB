# 釉色配方筛选与试制裁决内核

本仓库提供一套完全本地、可重复运行的釉色配方筛选工具。它先按需求逐项校验色差、单件成本、烧成温度、透明度、含铅、库存与缺陷率，再分别生成色相优先和成本优先的前 20 位候选；每个色差结论都能回查到具体试片与烧成批次。

实现只依赖 Python 3、NumPy 与标准库 `sqlite3`。满载 15 万配方、60 万试片、6000 原料、1200 需求的实测结果见文末。

## 快速开始

```bash
# 1. 生成一套可复现的满载演示资料（也可直接使用业务方文件）
python3 tools/generate_demo.py --out /tmp/glaze-demo

# 2. 自动发现 recipes/samples/materials/demands 并运行
python3 main.py run /tmp/glaze-demo \
  --db /tmp/glaze-results.sqlite3 \
  --json /tmp/glaze-results.json \
  --summary /tmp/glaze-summary.json \
  --deep-verify

# 3. 从 SQLite 重新计算硬性不变量
python3 main.py validate --db /tmp/glaze-results.sqlite3

# 4. 按配方回看色差证据
python3 main.py query evidence --db /tmp/glaze-results.sqlite3 --recipe R000001

# 5. 回看一条需求的两种排序、拒绝原因与放宽项
python3 main.py query demand --db /tmp/glaze-results.sqlite3 --demand D00001
```

也可显式指定四张表：

```bash
python3 main.py run \
  --recipes recipes.csv \
  --samples samples.csv \
  --materials materials.csv \
  --demands demands.csv \
  --db results.sqlite3 --json results.json --summary summary.json
```

输入目录也可放置 `manifest.json`，其键为 `recipes`、`samples`、`materials`、`demands`、`config`，值为文件路径或内嵌数组。

## 输入契约

读取器接受 CSV、TSV、JSON、JSONL/NDJSON 与 gzip 压缩文本，兼容中英文字段名。字段名会忽略大小写、空格、下划线、连字符与常见标点。

### 历史配方

至少包含配方编号、氧化物/原料组分与配比。组分可写成 JSON 对象、JSON 数组、`原料:配比;原料:配比` 文本，也可使用宽表列或 `material_id + ratio` 长表。常用字段包括：

- `recipe_id` / `配方编号`
- `components` / `composition` / `组分` / `配比`
- `firing_temperature` / `烧成温度`
- `transparency` / `透明度`
- `contains_lead` / `含铅`
- `piece_mass_kg` / `单件质量kg`
- `defect_rate` / `缺陷率`

配比会按每条配方归一化。单件成本按 `Σ(归一化配比 × 原料单价) × 单件质量` 计算。原料价格支持元/kg、元/吨，库存支持 kg、吨；未标明单位时分别按元/kg 与 kg 处理。

### 试片呈色

每条试片至少包含试片编号、配方编号、烧成批次与颜色测量值。支持 Lab 或 LCh：

- `sample_id` / `试片编号`
- `recipe_id` / `配方编号`
- `batch_id` / `烧成批次`
- `l,a,b` 或 `lightness,hue,chroma`
- `transparency` / `透明度`
- `crazing` / `冰裂`、`pinhole` / `针孔`

同一配方先按烧成批次求 Lab 均值，再对批次均值求配方中心色。色差默认使用 CIE76：`sqrt((L-L*)²+(a-a*)²+(b-b*)²)`。缺失 Lab 的试片不参与色差估计，但仍参与缺陷与透明度统计。

每个配方保留最多 12 张离中心色最近的试片作为证据，并同时记录其烧成批次。证据按 `(配方编号, 试片编号)` 写入 `recipe_evidence`，可按配方号直接回查。

### 原料

至少包含原料编号、单价与库存。也支持 `oxide` / `氧化物`、`name` / `名称`、别名和含铅标记；配方中的组分名可按原料编号、氧化物式或别名匹配。

### 选釉需求

需求支持：

- `demand_id` / `需求编号`
- `preference` / `偏好`：色相优先或成本优先
- `target_l,target_a,target_b` 或目标 LCh
- `allowed_delta_e` / `允许色差`
- `cost_cap` / `单件成本上限`
- `temp_min,temp_max` / 温度带
- `transparency_requirement` / 透明度要求
- `allow_lead` / 是否允许含铅
- `max_defect_rate` / 缺陷率上限
- `quantity_kg` / 本次库存核算的投料公斤数

## 裁决语义

### 1. 全约束筛选

一条配方只有同时满足以下条件才可进入候选：

- 有可用试片色值，配方中心色差不超过允许值；
- 单件成本不超过上限；
- 烧成温度落在需求温度带内；
- 透明度等级不低于要求；
- 不允许含铅时配方不含铅；
- 原料库存覆盖本次需求投料量；
- 缺陷率不超过上限。

被列入不可投产清单的候选只保留“恰好违反一项”的近失候选，因此每条只有唯一受限原因。多约束同时失败的配方不会生成含混的互斥原因。

### 2. 双偏好短名单

每条需求都输出两套短名单：

- 色相优先：按色差升序，成本与配方编号用于稳定并列；
- 成本优先：按单件成本升序，色差与配方编号用于稳定并列。

当需求同时声明允许色差与成本上限时，短名单使用题面要求的决策包络：

```text
色差 <= 允许色差 / 2
0.6 × 成本上限 <= 单件成本 <= 成本上限
```

两种偏好从同一份包络候选中选择并排序，因此同一候选在两种偏好下的四项指标完全一致；两套前 20 位的交集会完整写入 `overlap` 表。包络不足 20 条时按实际可取得条数输出。

### 3. 空结论与放宽

没有任何可投产候选时：

- 两种偏好短名单和不可投产候选清单均为空；
- 输出明确 `empty_conclusion=1`；
- 对每个已声明约束，保持其他约束不变，只放开该项并求最近可取得阈值；
- 仍无候选的项标为 `not_relaxable`；
- 温度带只向最近的一侧扩展，并裁剪到输入中实际出现过的温度范围；
- 库存是输入事实，不能通过放宽需求阈值改变，因此始终标为不可放宽。

### 4. 性能设计

- 配方组分先计算成本、库存覆盖与含铅结论，随后立即释放嵌套组分字典；
- 试片按批次均值与批量向量化聚合，不逐配方循环扫描全部试片；
- 每条需求用 NumPy 掩码完成全约束筛选，再只对短名单回填证据；
- 证据、排序、拒绝、放宽与审计元数据批量写入 SQLite；
- JSON 与 SQLite 同时保存完整可复核结果。

## 输出

`run` 生成三个文件：

- `*.sqlite3`：主审计库；
- `*.json`：逐需求完整结果；
- `*_summary.json`：耗时、峰值常驻内存、存储统计与验收结论。

SQLite 主要表：

- `recipes`：配方成本、温度、透明度、含铅、缺陷率、中心色与证据摘要；
- `demands`：需求约束、可投产数量、决策包络数量与空结论标记；
- `rankings`：两种偏好逐位置候选、四项指标、状态与证据；
- `rejections`：唯一受限原因及实际越界值/边界值；
- `relaxations`：空结论需求的逐项放宽结论；
- `overlap`：两种偏好均进入前 20 位的候选及两处位置；
- `recipe_evidence`：按配方号回查的试片编号与烧成批次；
- `run_meta`：运行元数据。

## 验收命令

```bash
python3 -m unittest -v tests.test_kernel
python3 main.py validate --db /tmp/glaze-results.sqlite3
```

`--deep-verify` 会在写出结果后重新核对源数据中的试片归属、批次、所有候选约束、前 10 偏移一致率、均值区间、拒绝原因、空结论与放宽范围。该步骤只用于审计，不计入排序耗时档位的起止点。

## 满载实测

演示数据规模：

- 配方 150,000 条；
- 试片 600,000 条；
- 原料 6,000 条；
- 需求 1,200 条，色相优先与成本优先各 600 条。

本机 WSL Ubuntu、Python 3.14、NumPy 2.5 实测：

- 读取至写出全部需求结果：约 40.4 秒；
- 排序进程峰值常驻内存：约 462 MiB；
- 可投产候选约束违例：0；
- 色相/成本前 10 可比对一致率：均为 1.0；
- 两类需求前 10 色差与成本均值越界：0；
- 拒绝原因不符、缺失或互斥：0；
- 证据引用不存在、跨配方或缺失：0；
- 空结论被填入不可投产候选：0；
- 放宽值超出来源范围：0；
- 双偏好交集漏列与指标不一致：0。

结果落入“耗时不超过 90 秒且峰值内存不超过 512 MiB”档位。包含 `--deep-verify` 的整条命令约 45.8 秒、峰值约 461 MiB。
