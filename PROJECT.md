# 公益服务点主题覆盖推荐（离线流水线）

面向新登记服务点开站的离线选品：在保留既有排序模型相关性的同时，保证多个
需求主题都能获得推荐，并对零覆盖主题给出可复核的缺口归因与补足方向。

## 环境准备

- Python 3.10+（开发验证使用 3.14），NumPy 用于覆盖统计矩阵运算
- `sqlite3` 为标准库内置模块，无需额外安装

```bash
pip install -r requirements.txt
```

## 一键运行

```bash
PYTHONPATH=src python3 run_demo.py
```

脚本按固定种子 `20261208` 在 `data/` 下生成：

| 文件 | 内容 |
| --- | --- |
| `resources.csv` | 资源目录：标识、主题标签、服务对象、适用地区、历史使用、冷启动标记 |
| `base_scores.csv` | 既有排序模型给出的基础排序分 |
| `demands.json` | 三类需求样本（含人工标注主题真值） |
| `coverage_config.json` | 覆盖约束配置（top_k、地区距离上限、覆盖权重、加分上限等） |
| `coverage.db` | SQLite 覆盖记录库（覆盖清单、缺口归因、推荐明细、召回证据） |

运行测试：

```bash
PYTHONPATH=src python3 -m pytest tests/ -q
```

## 处理流程与业务要求对应

1. **需求解析** `recsys/demand_parser.py`：从文本抽取主题词与服务对象，经
   `recsys/config.py` 内置同义词表归一到规范主题；`recsys/region.py` 把适用
   地区解析为省/市/县三级并计算行政层级距离（0 同县、1 同市、2 同省、3 跨省、
   4 不可比较），输出主题集合与 `HardConstraints` 硬约束对象。
2. **多路召回** `recsys/recall.py`：主题精确匹配路（`exact`）与同义主题扩展路
   （`synonym`），按资源标识合并，逐路保留命中依据；地区与服务对象硬约束不满足
   的资源不进入候选。
3. **联合重排** `recsys/rerank.py`：NumPy 构建候选×主题 0/1 覆盖矩阵，逐位贪心
   计算“补入候选后新增覆盖主题数 / 需求主题数”的边际增益，与归一化基础分按
   `coverage_weight` 联合排序，平手依次按边际增益、原始基础分、资源标识裁决。
4. **覆盖统计** `recsys/coverage.py`：逐主题输出已推荐资源标识与位次，零覆盖主题
   显式标出。
5. **缺口归因**：在全量目录复核匹配资源——满足硬约束的匹配数为 0 判为
   `resource_shortage`（资源不足）；存在匹配资源但无一入选判为
   `ranking_squeeze`（排序挤压），并给出匹配计数、最高基础分、最高分资源与
   补足建议；被硬约束拦截的匹配资源单独计数。
6. **冷启动加分** `recsys/coldstart.py`：仅对无历史使用记录的资源，按活跃主题数、
   标签完整度、地区匹配度三因子加权，加分受 `coldstart_bonus_cap` 上限约束；
   `rerank` 同时执行首位保护——冷启动资源不得占据推荐首位。
7. **持久化** `recsys/storage.py`：5 张表（批次、推荐明细、主题覆盖、缺口归因、
   召回证据），同一服务点批次号自增、历史不覆盖；`theme_history(theme)` 支持按
   主题回看历次批次覆盖变化。
8. **真值验证** `tests/`：
   - 集中样本 `S-CONC-01`：纯基础分前 5 名全为热门包，重排后儿童陪伴在前 4 位
     内被补足，热门资源位次后移；
   - 分散样本 `S-DISP-01`：8 个需求主题超过 `top_k=6`，`legal_aid` 触发资源不足、
     `child_companion` 触发排序挤压，两类归因同时出现；
   - 固定种子重跑（含数据重新生成）推荐列表逐项一致。

## 代码结构

```
src/recsys/
  config.py         规范主题、同义词表、默认覆盖约束
  data_gen.py       固定种子合成目录/需求/基础分/配置
  region.py         行政层级解析与距离
  demand_parser.py  需求文本解析与硬约束对象
  recall.py         精确路 + 同义扩展路召回与合并
  coldstart.py      冷启动曝光加分
  rerank.py         覆盖矩阵 + 边际增益联合重排
  coverage.py       覆盖统计与缺口归因
  storage.py        SQLite 持久化与主题回看
  pipeline.py       端到端编排
tests/              pytest 真值与回归测试（28 个用例）
run_demo.py         演示入口
```
