# 固定样本目录 batch_demo

所有文件均为 UTF-8 编码，仅用于本地离线验收，不依赖第三方包。

## 目录结构

- `records/record_001.txt`：跨段落、省略主语与“该/其/此”回指混排样本。
- `records/record_002.txt`：含行首缩进、行内空格与换行，并故意给出与规则切分不一致的分句标注。
- `records/record_003.txt`：同一句出现两个带测绘编号构件，用于强制拒判。
- `records/*.annotation.json`：原记录分句标注，供边界核对。
- `component_instances.json`：构件实例清单（测绘编号、类型、全称与别名）。
- `lexicons/trigger_2025.1.json`、`lexicons/trigger_2026.1.json`：两版变化触发词表。
- `lexicons/component_2025.1.json`、`lexicons/component_2026.1.json`：两版构件类型词典。
- `lexicons/attribute_terms_*.json`：方位/程度词、测绘编号与范围正则、分句边界标点。

## 版本差异设计

- 触发词 `起壳`：2025.1 归为“空鼓”，2026.1 改归“剥落”。
- 构件回指 `该柱`：2025.1 属于“檐柱”，2026.1 改由新增类型“金柱”接管。

因此同时传入两版参数时，台账构件行会出现变化类型差异与构件类型/归属差异，
用于核对不同批次巡检记录。
