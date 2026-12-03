# 书页诊断视图：PAGE-WS-FLIP-001

- 来源：`SRC-EVAL-TARGET` 诊断书页来源·水渍翻转页
- 生成器已知标签：`water_stain`（水渍缺损）
- 修复优先级：**P1-立即修补**

## 两版预测对照

| 版本 | 预测标签 | 水渍概率 | 各类概率 |
| --- | --- | ---: | --- |
| v1 | `water_stain` (水渍缺损) | 0.8024 | normal=0.191 water_stain=0.802 edge_break=0.002 fiber_loss=0.002 color_fade=0.003 |
| v2 | `normal` (否定/无缺损) | 0.0062 | normal=0.992 water_stain=0.006 edge_break=0.001 fiber_loss=0.001 color_fade=0.001 |

翻转判定：**是**；水渍概率变化(v2-v1)=-0.7963
阶段分解：移除样本=-0.7886，权重重标定=+0.0000，新增样本=-0.0077，校验误差=0.00e+00

## 旧版本 v1 主导影响样本（Top 10，按 |影响值| 降序）

| 排名 | 样本 | 来源 | 标签 | 影响值Δ | 方向 | 主导 | 移除后标签 | 构造翻转 |
| ---: | --- | --- | --- | ---: | --- | --- | --- | --- |
| 1 | `TR-WATER-ANCHOR-001` | `SRC-TR-TEX-WATER-OLD` | water_stain | +0.7869 | 样本存在时抬高水渍概率（正向水渍证据） | 是 | `normal` | 是 |
| 2 | `TR-NORMAL-OLD-003` | `SRC-TR-NORMAL-OLD` | normal | -0.0194 | 样本存在时压低水渍概率（反向/正常证据） | 否 | `water_stain` | 否 |
| 3 | `TR-TEXTURE-BG-004` | `SRC-TR-TEXTURE-NORMAL-BG` | normal | -0.0115 | 样本存在时压低水渍概率（反向/正常证据） | 否 | `water_stain` | 否 |
| 4 | `TR-TEXTURE-BG-001` | `SRC-TR-TEXTURE-NORMAL-BG` | normal | -0.0100 | 样本存在时压低水渍概率（反向/正常证据） | 否 | `water_stain` | 否 |
| 5 | `TR-NORMAL-OLD-005` | `SRC-TR-NORMAL-OLD` | normal | -0.0074 | 样本存在时压低水渍概率（反向/正常证据） | 否 | `water_stain` | 否 |
| 6 | `TR-NORMAL-OLD-006` | `SRC-TR-NORMAL-OLD` | normal | -0.0074 | 样本存在时压低水渍概率（反向/正常证据） | 否 | `water_stain` | 否 |
| 7 | `TR-TEXTURE-BG-003` | `SRC-TR-TEXTURE-NORMAL-BG` | normal | -0.0054 | 样本存在时压低水渍概率（反向/正常证据） | 否 | `water_stain` | 否 |
| 8 | `TR-TEXTURE-BG-006` | `SRC-TR-TEXTURE-NORMAL-BG` | normal | -0.0054 | 样本存在时压低水渍概率（反向/正常证据） | 否 | `water_stain` | 否 |
| 9 | `TR-TEXTURE-BG-002` | `SRC-TR-TEXTURE-NORMAL-BG` | normal | -0.0051 | 样本存在时压低水渍概率（反向/正常证据） | 否 | `water_stain` | 否 |
| 10 | `TR-TEXTURE-BG-005` | `SRC-TR-TEXTURE-NORMAL-BG` | normal | -0.0051 | 样本存在时压低水渍概率（反向/正常证据） | 否 | `water_stain` | 否 |

## 新版本 v2 主导影响样本（Top 10，按 |影响值| 降序）

| 排名 | 样本 | 来源 | 标签 | 影响值Δ | 方向 | 主导 | 移除后标签 | 构造翻转 |
| ---: | --- | --- | --- | ---: | --- | --- | --- | --- |
| 1 | `TR-WATER-OLD-005` | `SRC-TR-TEX-WATER-OLD` | water_stain | +0.0020 | 样本存在时抬高水渍概率（正向水渍证据） | 否 | `normal` | 否 |
| 2 | `TR-TEXTURE-BG-004` | `SRC-TR-TEXTURE-NORMAL-BG` | normal | -0.0011 | 样本存在时压低水渍概率（反向/正常证据） | 否 | `normal` | 否 |
| 3 | `TR-WATER-OLD-003` | `SRC-TR-TEX-WATER-OLD` | water_stain | +0.0011 | 样本存在时抬高水渍概率（正向水渍证据） | 否 | `normal` | 否 |
| 4 | `TR-FIB-NEW-BOUND-001` | `SRC-TR-FIB-NEW-BOUND` | normal | -0.0008 | 样本存在时压低水渍概率（反向/正常证据） | 否 | `normal` | 否 |
| 5 | `TR-FIB-NEW-BOUND-002` | `SRC-TR-FIB-NEW-BOUND` | normal | -0.0008 | 样本存在时压低水渍概率（反向/正常证据） | 否 | `normal` | 否 |
| 6 | `TR-FIB-NEW-BOUND-003` | `SRC-TR-FIB-NEW-BOUND` | normal | -0.0008 | 样本存在时压低水渍概率（反向/正常证据） | 否 | `normal` | 否 |
| 7 | `TR-FIB-NEW-BOUND-004` | `SRC-TR-FIB-NEW-BOUND` | normal | -0.0008 | 样本存在时压低水渍概率（反向/正常证据） | 否 | `normal` | 否 |
| 8 | `TR-FIB-SURVEY-003` | `SRC-TR-FIB-NEW-SURVEY` | normal | +0.0005 | 样本存在时抬高水渍概率（正向水渍证据） | 否 | `normal` | 否 |
| 9 | `TR-FIB-LOSS-OLD-001` | `SRC-TR-FIB-LOSS-OLD` | fiber_loss | +0.0005 | 样本存在时抬高水渍概率（正向水渍证据） | 否 | `normal` | 否 |
| 10 | `TR-TEXTURE-BG-001` | `SRC-TR-TEXTURE-NORMAL-BG` | normal | -0.0005 | 样本存在时压低水渍概率（反向/正常证据） | 否 | `normal` | 否 |

## 翻转归因 Top 8

| 排名 | 样本 | 组件 | 来源 | 原始LOO贡献 | 分配贡献 | 方向 |
| ---: | --- | --- | --- | ---: | ---: | --- |
| 1 | `TR-WATER-ANCHOR-001` | v2移除的v1训练样本 | `SRC-TR-TEX-WATER-OLD` | -0.7869 | -0.7907 | removal_lowers_water_probability |
| 2 | `TR-FIB-NEW-BOUND-001` | v2新增训练样本 | `SRC-TR-FIB-NEW-BOUND` | -0.0008 | -0.0025 | addition_lowers_water_probability |
| 3 | `TR-FIB-NEW-BOUND-002` | v2新增训练样本 | `SRC-TR-FIB-NEW-BOUND` | -0.0008 | -0.0025 | addition_lowers_water_probability |
| 4 | `TR-FIB-NEW-BOUND-003` | v2新增训练样本 | `SRC-TR-FIB-NEW-BOUND` | -0.0008 | -0.0025 | addition_lowers_water_probability |
| 5 | `TR-FIB-NEW-BOUND-004` | v2新增训练样本 | `SRC-TR-FIB-NEW-BOUND` | -0.0008 | -0.0025 | addition_lowers_water_probability |
| 6 | `TR-TEX-REVIEW-005` | v2移除的v1训练样本 | `SRC-TR-TEX-REVIEW` | +0.0020 | +0.0021 | removal_raises_water_probability |
| 7 | `TR-FIB-SURVEY-003` | v2新增训练样本 | `SRC-TR-FIB-NEW-SURVEY` | +0.0005 | +0.0017 | addition_raises_water_probability |
| 8 | `TR-FIB-SURVEY-007` | v2新增训练样本 | `SRC-TR-FIB-NEW-SURVEY` | +0.0003 | +0.0009 | addition_raises_water_probability |

## 贡献最大来源

- `SRC-TR-TEX-WATER-OLD` 旧纸张纹理批次·关键原型：样本数 1，绝对分配贡献合计 0.7907，代表样本 TR-WATER-ANCHOR-001
- `SRC-TR-FIB-NEW-BOUND` 新增纤维走向调查·同区间正常纸张：样本数 4，绝对分配贡献合计 0.0101，代表样本 TR-FIB-NEW-BOUND-001, TR-FIB-NEW-BOUND-002, TR-FIB-NEW-BOUND-003
- `SRC-TR-FIB-NEW-SURVEY` 新增纤维走向普查批次：样本数 8，绝对分配贡献合计 0.0054，代表样本 TR-FIB-SURVEY-003, TR-FIB-SURVEY-007, TR-FIB-SURVEY-005
- `SRC-TR-TEX-REVIEW` 旧纹理复核批次·v2整批删除：样本数 5，绝对分配贡献合计 0.0037，代表样本 TR-TEX-REVIEW-005, TR-TEX-REVIEW-001, TR-TEX-REVIEW-002

## 高共现簇与不可同时移除组合

### v1
- `COCLUSTER-V1-001`：9 个样本，高共现对 10，不可同时移除对 10，最大交互增量 0.0197
  - 不可同时移除：`TR-NORMAL-OLD-005` × `TR-NORMAL-OLD-006` （`SRC-TR-NORMAL-OLD` / `SRC-TR-NORMAL-OLD`），交互增量 +0.0197，共现度 0.0197，联合移除翻转=False
  - 不可同时移除：`TR-NORMAL-OLD-003` × `TR-WATER-ANCHOR-001` （`SRC-TR-NORMAL-OLD` / `SRC-TR-TEX-WATER-OLD`），交互增量 -0.0144，共现度 0.0144，联合移除翻转=True
  - 不可同时移除：`TR-TEXTURE-BG-001` × `TR-TEXTURE-BG-004` （`SRC-TR-TEXTURE-NORMAL-BG` / `SRC-TR-TEXTURE-NORMAL-BG`），交互增量 +0.0065，共现度 0.0065，联合移除翻转=False
  - 不可同时移除：`TR-COLOR-OLD-006` × `TR-NORMAL-OLD-007` （`SRC-TR-COLOR-OLD` / `SRC-TR-NORMAL-OLD`），交互增量 -0.0060，共现度 0.0060，联合移除翻转=False
  - 不可同时移除：`TR-GEN-B-005` × `TR-NORMAL-OLD-007` （`SRC-TR-GENERAL-B` / `SRC-TR-NORMAL-OLD`），交互增量 -0.0060，共现度 0.0060，联合移除翻转=False
- `COCLUSTER-V1-002`：3 个样本，高共现对 3，不可同时移除对 3，最大交互增量 0.0087
  - 不可同时移除：`TR-WATER-OLD-004` × `TR-WATER-OLD-006` （`SRC-TR-TEX-WATER-OLD` / `SRC-TR-TEX-WATER-OLD`），交互增量 -0.0087，共现度 0.0087，联合移除翻转=False
  - 不可同时移除：`TR-GEN-B-006` × `TR-WATER-OLD-004` （`SRC-TR-GENERAL-B` / `SRC-TR-TEX-WATER-OLD`），交互增量 +0.0052，共现度 0.0052，联合移除翻转=False
  - 不可同时移除：`TR-GEN-B-006` × `TR-WATER-OLD-006` （`SRC-TR-GENERAL-B` / `SRC-TR-TEX-WATER-OLD`），交互增量 +0.0052，共现度 0.0052，联合移除翻转=False

### v2
- `COCLUSTER-V2-001`：5 个样本，高共现对 4，不可同时移除对 4，最大交互增量 0.0006
  - 不可同时移除：`TR-FIB-LOSS-OLD-005` × `TR-WATER-OLD-003` （`SRC-TR-FIB-LOSS-OLD` / `SRC-TR-TEX-WATER-OLD`），交互增量 +0.0006，共现度 0.0006，联合移除翻转=False
  - 不可同时移除：`TR-FIB-SURVEY-007` × `TR-WATER-OLD-003` （`SRC-TR-FIB-NEW-SURVEY` / `SRC-TR-TEX-WATER-OLD`），交互增量 +0.0006，共现度 0.0006，联合移除翻转=False
  - 不可同时移除：`TR-NORMAL-OLD-007` × `TR-WATER-OLD-003` （`SRC-TR-NORMAL-OLD` / `SRC-TR-TEX-WATER-OLD`），交互增量 +0.0006，共现度 0.0006，联合移除翻转=False
  - 不可同时移除：`TR-FIB-SURVEY-003` × `TR-WATER-OLD-003` （`SRC-TR-FIB-NEW-SURVEY` / `SRC-TR-TEX-WATER-OLD`），交互增量 +0.0006，共现度 0.0006，联合移除翻转=False
- `COCLUSTER-V2-002`：2 个样本，高共现对 1，不可同时移除对 1，最大交互增量 0.0019
  - 不可同时移除：`TR-WATER-OLD-004` × `TR-WATER-OLD-006` （`SRC-TR-TEX-WATER-OLD` / `SRC-TR-TEX-WATER-OLD`），交互增量 -0.0019，共现度 0.0019，联合移除翻转=False

## 修复与训练集取舍建议

- 生成器已知真值为水渍缺损：v1水渍概率=0.802，v2降至=0.006并判为否定。精确阶段分解显示，v2移除样本阶段贡献=-0.7886，新增样本阶段贡献=-0.0077，权重重标定=+0.0000。构造锚点 TR-WATER-ANCHOR-001 的v1 LOO影响值=+0.787，单独移除后目标页翻为normal，是旧纸张纹理来源中的主导样本；新增来源 `SRC-TR-FIB-NEW-BOUND` 含 4 个同纹理×纤维区间正常样本，是最大新增贡献来源，但本次概率下降的最大分解项来自旧样本移除。修复优先级应按已知水渍状态设为P1；训练集应先恢复/复核关键旧纹理原型，同时核查新增纤维样本标签。
- **恢复/加权关键旧纹理水渍原型**：`TR-WATER-ANCHOR-001 / SRC-TR-TEX-WATER-OLD` — v1影响值=0.787，单样本移除后目标页判定翻转；该样本在v2被删除。
- **复核v2删除的旧纹理样本是否符合质量策略**：`TR-TEX-REVIEW-005 / SRC-TR-TEX-REVIEW` — 归因排名6，分配贡献+0.0021，来源：旧纹理复核批次·v2整批删除
- **复核v2删除的旧纹理样本是否符合质量策略**：`TR-TEX-REVIEW-001 / SRC-TR-TEX-REVIEW` — 归因排名10，分配贡献-0.0008，来源：旧纹理复核批次·v2整批删除
- **复核v2删除的旧纹理样本是否符合质量策略**：`TR-TEX-REVIEW-002 / SRC-TR-TEX-REVIEW` — 归因排名14，分配贡献+0.0005，来源：旧纹理复核批次·v2整批删除
- **核查新增纤维走向样本标签与特征提取口径**：`TR-FIB-NEW-BOUND-001 / SRC-TR-FIB-NEW-BOUND` — 归因排名2，分配贡献-0.0025，标签=normal
- **核查新增纤维走向样本标签与特征提取口径**：`TR-FIB-NEW-BOUND-002 / SRC-TR-FIB-NEW-BOUND` — 归因排名3，分配贡献-0.0025，标签=normal
- **核查新增纤维走向样本标签与特征提取口径**：`TR-FIB-NEW-BOUND-003 / SRC-TR-FIB-NEW-BOUND` — 归因排名4，分配贡献-0.0025，标签=normal
- **核查新增纤维走向样本标签与特征提取口径**：`TR-FIB-NEW-BOUND-004 / SRC-TR-FIB-NEW-BOUND` — 归因排名5，分配贡献-0.0025，标签=normal
- **核查新增纤维走向样本标签与特征提取口径**：`TR-FIB-SURVEY-003 / SRC-TR-FIB-NEW-SURVEY` — 归因排名7，分配贡献+0.0017，标签=normal
- **训练集取舍建议**：`SRC-TR-FIB-NEW-BOUND` — 该来源 4 个正常样本与目标同属纹理b4×纤维b2区间，是归因排名最靠前的新增来源；其绝对分配贡献合计=0.0101。应先核对实物标签，再决定保留、降权或补充同区间水渍样本；不应在未核验前删除全部新纤维数据，也不应让关键旧纹理原型永久缺失。
