# 楼宇能耗运行记录用语规范化与复核环境

纯离线、单进程、仅依赖 Python 3 + NumPy。整批 22000 条记录处理约 1 秒、
峰值常驻内存约 32 MiB，同时满足 90s/384MiB 与 150s/256MiB 两种资源组合。

## 目录

- `src/segmenter.py` 切分引擎：DAG + Viterbi；版本化词表/扩展声明；
  序号+设备名、数值+单位、型号串按声明处置；未登录词识别；域内歧义检测。
- `src/generate_data.py` 确定性数据生成器（固定种子）。交付工作区未随附原始
  语料，本模块按任务书描述的分布生成语料、两版词表、两版扩展声明与金标；
  若拿到真实底料，按 `data/` 下同格式替换即可，流水线与验收无需改动。
- `src/pipeline.py` 整批处理：输出带字符偏移的规范化用语序列与词类、
  未登录词清单、歧义清单、按分项口径 x 运行工况的聚合、版本差异标注、
  耗时/内存报告。
- `src/evaluate.py` 验收：对照业务要求 1~8 逐项核算并给出 PASS/FAIL。
- `src/view.py` 分析员复核视图（CLI），支持版本切换与对比。

## 数据格式

- `data/corpus.jsonl` 每行 `{"id", "text"}`，22000 条，每条 8~200 字。
- `data/lexicon_v{1,2}.json` 领域词表：`entries: [{term, pos, freq}]`，
  词类含 EQUIP/SUBITEM/COND/PARAM/UNIT/MEDIUM/GEN/PUNC 等。
- `data/extension_v{1,2}.json` 扩展声明：`compounds`（新增复合用语）、
  `unsplittable`（不可切开固定搭配）、`number_unit_policy`
  （序号设备合并、合并/拆分单位清单、型号串合并）。
- `data/gold.jsonl` 1800 条人工标注金标：逐词 `{s,e,t,p,kind}` 及分项/工况键。

## 运行

```bash
bash run_all.sh                 # 生成数据 -> 整批处理 -> 验收
python3 -m src.pipeline         # 仅整批处理（默认 v2+v2）
python3 -m src.evaluate         # 仅验收（读取 out/ 结果）
```

## 复核视图（要求 8）

```bash
python3 -m src.view --list                              # 各分项口径总览
python3 -m src.view --subitem 空调通风                  # 该口径按工况分组
python3 -m src.view --subitem 空调通风 --lexicon v1 --extension v1
python3 -m src.view --subitem 空调通风 --compare v1:v1 v2:v2
```

切换版本后各工况条数合计与该版本下用语序列的实际聚合结果一致
（视图内置合计校验，`src/evaluate.py` 要求 8 逐项复核）。

## 输出（out/）

- `result_{lex}_{ext}.jsonl` 逐条：版本标注、带偏移的词语序列与词类、
  未登录词、歧义条目、分项/工况键、版本差异对照（如有）。
- `oov_{lex}_{ext}.json` 未登录词清单；`ambiguity_{lex}_{ext}.json` 歧义清单
  （每条 >=2 个候选，候选字符区间与原文一致，最终序列只含被选中候选）。
- `aggregation_{lex}_{ext}.json` 分项口径 x 运行工况聚合条数及未登录/歧义分布。
- `version_diff.json` 版本差异：敏感用语两版对照 + 受影响记录，
  记录可定位到具体版本组合（v1+v1 vs v2+v2）。
- `run_report.json` 耗时与峰值常驻内存。
