# 步道维护档案 · 巡检记录单分层归档处理台

面向“朱红验收章正压塌方隐患手写描述”的档案场景：在固定种子合成扫描图上完成
**印章/文字 Lab 概率分割 → 笔顺方向场交叉归属 → 被盖笔画重建 → 纸张背景修补 →
分离误差清单 → 掩膜版本留存 → 人工复核裁决与检索库准入 → 真值验收**的完整本机流水线。
仅依赖 **Python 3 + NumPy + Pillow**，可反复运行、结果可复现。

## 快速开始（WSL Ubuntu）

```bash
cd trail_archive_workbench
./setup_env.sh          # 校验 Python3；缺依赖时安装到 .pylibs（无需 root/venv）
./run_all.sh            # 生成样本 -> 分层处理 -> 误差清单 -> 核心验收(指标+错误码)
./run_review_demo.sh    # 模拟管理员裁决(P01采信/P04拒收) -> 台账 -> 检索库 -> 完整验收
```

也可逐条调用：

```bash
./run.sh generate                 # 固定种子生成 5 页样本与全部真值
./run.sh process                  # 处理 data/samples/manifest.json 中全部页面（产生新版本）
./run.sh process --page P01_seal_on_stroke
./run.sh report                   # 汇总 output/reports/separation_error_list.{csv,json} + 仪表盘
./run.sh show P04_whole_stroke_hidden
./run.sh dashboard                # 重新生成 output/dashboard.html
./run.sh review P04_whole_stroke_hidden --decision reject \
    --reviewer "档案管理员" --reason "整笔被盖且无两侧连续性证据"
./run.sh reviews                  # 按 page_id 稳定排序的裁决台账
./run.sh search                   # 生成检索库清单并同步采信页文字底稿副本
./run.sh verify                   # 完整真值验收（含裁决工作流检查）
./run.sh verify --core            # 仅指标门禁 + E_DECODE/E_SCHEMA 自检
```

> 已在本机验证：`python3` 为 Python 3.14，系统与 `.pylibs` 均含 NumPy 2.5.x / Pillow 13.x。
> 若环境无 NumPy/Pillow，`setup_env.sh` 会用 `pip install --target=.pylibs` 安装，`run.sh` 自动加载。

## 样本与真值（固定种子）

生成器 `trail_archive/synthetic.py`（种子 `20261205`，每页派生子种子）产出 5 个页面，
覆盖验收要求的三类样本与两个扩展难例：

| 页面标识 | 场景 | 设计要点 |
|---|---|---|
| `P01_seal_on_stroke` | `seal_covers_stroke`（印章全覆盖笔画） | 长横手写标注线贯穿朱红章，章内段被完全遮断、两侧可见 |
| `P02_seal_blank` | `seal_blank_only`（只盖空白区） | 章置于右下空白，与任何手写笔画不相交 |
| `P03_crease_through_seal` | `crease_through_seal`（折痕穿章） | 斜向折痕亮脊/暗阴影正好穿过章心并横贯页面 |
| `P04_whole_stroke_hidden` | `whole_stroke_covered_review` | 短横整笔位于章面纯色区、两侧无可见笔画（疑似缺笔难例，裁决拒收） |
| `P05_two_stroke_crossing` | `two_strokes_under_seal` | 手写十字（横+竖）在章下交叉，检验多方向连续性 |

每页目录 `data/samples/<page_id>/` 含：
`scan.png`（扫描图：纸张多尺度纹理+纤维、浅色预印表单、矢量手写汉字/数字、
朱红实心印面章（环/星/弧形“验收合格”纹样、斑驳缺墨）、折痕光场、扫描噪声）、
`seal_gt.png`（印章区域真值掩膜）、`text_gt.png`（手写笔画归属真值，含章下被遮段）、
`attribution_gt.png`（0背景/1文字/2印章/3交叉重叠）与着色图、`crease_gt.png`（折痕掩膜）、
`background_gt.png`（无章/无折痕/无手写的干净纸面）、`seal_layer.png`、`crossing_gt.json`（目标轨道中心线/粗细/场景关系）、`meta.json`。
共享资产在 `data/assets/`：`paper_texture_ref.png(.json)` 纸张纹理参考样本、
`stroke_exemplars.png/.json` 人工标注笔顺样例（横/竖/撇/捺/点/横折/横钩/竖提/弯钩，
含 10×10 标注折线与采样方向角库）。
`data/bad_fixtures/` 提供损坏图像与缺字段清单，用于错误码自检。

**可复现性**：全部随机数由固定种子 RNG 派生，生成文件不含时间戳；
实测连续两次 `generate` 后 `data/` 下 59 个文件 SHA256 全部一致。

## 处理流程与业务要求对应

1. **Lab 概率分割（`segment.py`）**：sRGB→Lab(D65)，在 Lab 色相 `atan2(b*,a*)` 与
   饱和度 `C*/(L*+8)` 的 36×24 二维直方图（高斯平滑）+ 明度高斯上为朱红章/黑墨迹
   建立类条件分布；种子仅取自本页图像高置信颜色规则（不读真值）。Bayes 对数似然差
   得初始掩膜；概率接近的歧义像素按饱和度/明度梯度做 5 轮梯度感知邻域松弛。
   每页保存初始掩膜 `seal_mask_init_vN.png`/`text_mask_init_vN.png` 与
   `stats/lab_stats_vN.json`（两类 hue/sat 直方图、种子统计、全页色相/饱和度/明度分位）。
2. **交叉区方向场归属（`crossing.py`）**：由笔顺样例 JSON 构建无向方向角 KDE 先验库；
   用局部明度亏缺 `L_local−L` 与结构张量估计方向场；对手写文字连通域在章边界的
   接触点做 PCA 定向、法向剖面测宽；按“两侧方向与连线角差 + 方向一致性”配对，
   沿中心线带状域逐像素综合方向连续性、结构张量相干性与墨迹亏缺证据判定文字/印章；
   章内孤立高强度脊作为 `interior_unresolved` 候选。每条轨道的接触角、角差、
   匹配样例、置信度与判定依据写入 `decisions/crossing_decisions_vN.json`，
   并输出归属着色图与方向场彩色图。印章掩膜始终保持完整（凭证不被挖洞）。
3. **被盖笔画重建（`reconstruct.py`）**：可见墨迹按 Lab 明度软提取并保留原粗细/端点；
   遮断段沿方向场中心线在两侧接触点间绘制同宽（实测宽度）、带轻微抖动与粗细变化的
   墨迹带，端点圆头与原笔画重叠衔接；最终文字掩膜并入交叉归属像素。
   输出 `layers/text_reconstructed_vN.png`（白底黑字检索底稿）与
   `text_layer_rgba_vN.png`；沿轨道剖面统计断裂数与疑似误删笔画数。
4. **背景修补（`background.py`）**：以印章掩膜（外扩 8px）与折痕掩膜（外扩 6px）
   为约束；块匹配填充按边界优先、在 `paper_texture_ref.png` 的 6889 个候选块中
   以四边上下文 SSD 检索最佳 16×16 块；随后对每个连通组件紧框做红黑 SOR
   泊松（调和）纹理修补消除块缝，回补高频纤维并叠加同统计量颗粒，宽羽化合成。
   `stats/background_stats_vN.json` 输出印章区红度残差（修复前~135 → 修复后~8.6，
   即暖纸底色水平）、折痕带梯度能量及下降比（0.5–0.71）、修补区/参考纹理标准差与明度。
5. **误差清单与复核触发（`report.py`）**：逐页统计印章/文字覆盖率、交叉区归属比例、
   平均置信度/低置信占比、轨道数、重建断裂数、疑似误删数、背景残差；
   按阈值生成 `review_required` 与具体触发指标（`BREAKS/MISSING_STROKE/LOW_CROSS_CONF/
   HIGH_AMBIGUITY/SEAL_COVERAGE/TEXT_COVERAGE/BG_RED_RESIDUAL/CREASE_EDGE_RESIDUAL/
   LAB_SEED_TOO_FEW`）。全局清单 `output/reports/separation_error_list.csv|.json`
   按 `page_id` 稳定排序。
6. **样本与错误码（`synthetic.py` + `errors.py`）**：固定种子生成上述三类场景与真值；
   图像损坏加载抛 `E_DECODE`（带 page_id 与字段路径，如 `scan`）；
   清单/元数据缺字段抛 `E_SCHEMA`（指出页面标识与字段路径，如
   `manifest.pages[0].page_id`、`meta.page_id`）。`verify` 内置三项自检。
7. **持久化与版本（`store.py`、`dashboard.py`）**：每页 `output/pages/<page_id>/` 下
   `masks/ layers/ stats/ decisions/ reports/` 保存当次全部产物；
   `mask_versions.json` 登记每个版本号、时间、参数与各产物 SHA256；重跑产生 v2… 可追溯。
   `output/dashboard.html` 按页展示扫描图、印章/文字掩膜、重建文字、背景、
   归属着色、方向场、指标、触发项与裁决状态。`./run.sh show <page_id>` 回看单页。
8. **复核裁决与检索库（`review.py`）**：裁决追加写入 `output/review/verdicts.jsonl`，
   绑定 `mask_version`（版本不存在返回 `E_SCHEMA`）；`verdicts_sorted.json` 与
   `review_ledger.md` 按 `(page_id, created_at, seq)` 稳定排序；
   `search/search_manifest.json` 规定：当前版本最新裁决 `reject` 的页面
   `excluded_rejected` 且不复制底稿；`accept` 为 `admitted_manual`；
   无触发且无裁决为 `auto_admitted`；触发未裁决为 `pending_review`；
   裁决绑定旧版本为 `stale_verdict`。采信页底稿复制到 `search/library/<page_id>/`。

## 验收结果（`./run.sh verify`，真值核对）

最近一次完整运行（21 项检查全部 PASS，`output/verify/acceptance_report.json|.md`）：

| 页面 | 场景 | 印章 IoU | 文字保留率(Recall) | 章下笔画召回 | 章外笔画召回 | 背景MAE | 结论 |
|---|---|---|---|---|---|---|---|
| P01 | 全覆盖笔画 | **0.9959** | **0.9954** | **0.9041** | 1.0000 | 5.74 | 无触发，管理员裁决采信 |
| P02 | 只盖空白 | **0.9964** | **1.0000** | —（无交叉） | 1.0000 | 11.33 | 无触发，自动入库 |
| P03 | 折痕穿章 | **0.9965** | **1.0000** | —（无交叉） | 1.0000 | 4.93 | 折痕边能量下降 0.71，自动入库 |
| P04 | 整笔被盖难例 | 0.9956 | 0.9942 | 0.6711（低置信） | 0.9997 | 4.19 | 三项触发→裁决**拒收**→禁入检索库 |
| P05 | 双笔画交叉 | **0.9961** | **0.9880** | **0.8820** | 0.9998 | 8.41 | 无触发，自动入库 |

- 三类规定样本（P01/P02/P03）印章 IoU ≥ 0.996、文字保留率 ≥ 0.995，
  章下被遮笔画召回 0.90（P01）/0.88（P05 扩展），P02 章内误判文字像素为 0，
  P03 折痕亮边残差显著下降且印章红残差回到纸色基线。
- `E_DECODE`（损坏 PNG）与两处 `E_SCHEMA`（缺 `page_id` / 缺 `meta.page_id`）自检均按
  页面标识与字段路径正确报错。
- 裁决台账 2 条记录按页面标识稳定排序；P04 的 reject 绑定 v1，
  检索库 `admitted_page_ids=[P01,P02,P03,P05]`，P04 无底稿副本。

> 说明：文字掩膜以**召回/不缺笔**为首要目标，包含 1px 边缘外扩与交叉归属余量，
> 故相对名义 GT 的精确率约 0.71–0.75；归档检索以可辨认、不丢笔画为准，
> 低置信页面（如 P04）由人工裁决兜底。

## 代码结构

```
trail_archive_workbench/
├── setup_env.sh / run.sh / run_all.sh / run_review_demo.sh / requirements.txt
├── trail_archive/
│   ├── config.py        # 路径、页面尺寸、复核阈值
│   ├── errors.py       # E_DECODE / E_SCHEMA 与字段校验
│   ├── lab.py           # sRGB<->Lab、色相/饱和度特征
│   ├── imaging.py       # I/O、滤波、形态学、连通域、EDT、折线工具
│   ├── glyphs.py        # 102 个记录单用字的矢量笔画库
│   ├── strokes.py       # 手写渲染器 + 笔顺样例库/样例表
│   ├── synthetic.py     # 固定种子样本与真值生成器（CLI: python -m trail_archive.synthetic）
│   ├── segment.py       # Lab 双色概率分布 + 初始掩膜 + 梯度细化
│   ├── crossing.py      # 方向场、接触配对、逐像素归属、判定依据
│   ├── reconstruct.py  # 笔画插值重建与断裂/误删统计
│   ├── background.py    # 块匹配 + 泊松纹理修补 + 残差统计
│   ├── store.py         # 按页持久化与掩膜版本台账
│   ├── report.py        # 误差清单与复核触发规则
│   ├── review.py        # 裁决留痕、台账、检索库准入
│   ├── dashboard.py     # HTML 按页回看
│   ├── verify.py        # 真值 IoU/保留率/场景门禁/错误码/工作流验收
│   └── pipeline.py      # CLI 编排
├── data/                # 生成的资产、5 页样本真值、坏夹具、manifest
└── output/              # pages/<id>/ 各层产物与版本、reports、review、search、verify、dashboard.html
```

## 可调参数

复核触发阈值集中在 `trail_archive/config.py::ReviewThresholds`
（断裂数、疑似缺笔数、交叉置信度、歧义占比、覆盖率区间、背景红度/折痕残差、种子下限）；
Lab 直方图箱数在 `segment.py`，块大小/候选步长在 `background.py`，
配对角差阈值在 `crossing.py`。修改后重跑 `./run.sh process` 即生成新版本掩膜，
历史版本与裁决绑定关系保持不变。
