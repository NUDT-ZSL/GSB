# 永字捺笔 · 离线字形笔画工作台（stroke-workbench）

面向字体设计师的离线工作台：只对编辑指令圈定的目标笔画区间逐步生成新轮廓，
区间外的轮廓点逐点保持原值；并对重绘笔画相对同字库未编辑字形做宽度/曲率风格
核验、间距安全闸门、固定画幅排版预览与参数快照回读。全程仅依赖 Python 标准库
与 NumPy，可在 WSL Ubuntu / Linux 离线运行。

## 环境准备

```bash
# Linux (WSL Ubuntu) + Python 3
python3 --version
python3 -m pip install numpy          # 任务指定依赖；本环境实测 NumPy 2.5.5 / Python 3.14
# 或： python3 -m pip install -r requirements.txt
```

所有命令均在工程目录 `stroke-workbench/` 下执行（`python3 -m strokebench.cli`
从当前目录导入包）。

## 一键复现验收

```bash
cd stroke-workbench
python3 scripts/build_fixture.py      # 由确定性参数重建 data/glyph_draft.json
python3 scripts/verify_acceptance.py # 跑 CLI + 47 项验收断言，写 output/acceptance_report.json
python3 -m unittest discover -s tests -v   # 9 个单元测试
python3 scripts/preview_png.py        # 可选：把样张栅格化为 PNG 供肉眼核对
```

`verify_acceptance.py` 会自己以子进程执行 CLI 入口、篡改快照验证 E_SNAPSHOT，
最后打印 `47/47 通过`。

## 目录结构

```
stroke-workbench/
├── data/
│   ├── glyph_draft.json        # 人工字形草稿：5 字（永/水/木/禾/本）轮廓点列 + 笔画区间 + 字距表
│   └── edit_instructions.json  # 6 条自然语言编辑指令（正常/风格越界/间距冲突/3 类 E_EDIT）
├── strokebench/               # 实现模块
│   ├── geometry.py            # 包围盒、环间距、曲率/宽度样本、脊线恢复、平滑、稳健 z
│   ├── draft.py               # 草稿加载、闭合轮廓/笔画对象、逐字逐笔画清单（要求1）
│   ├── nlparse.py             # 中文指令 -> 目标字/笔画 + 方向/粗细/曲率槽位 + 系数（要求2）
│   ├── generator.py           # 固定种子逐步潜变量 -> 脊线形变 -> 闭合轮廓解码（要求3）
│   ├── synth.py               # 定点替换、逐点来源标记、不可变审计、E_SPACING 闸门（要求4）
│   ├── style.py               # 参照集、宽度/曲率偏离度、降序异常清单（要求5/7）
│   ├── layout.py               # 字距表落位、包围盒不相交保证、SVG 描边样张（要求6）
│   ├── snapshot.py             # 参数+轮廓快照持久化与回读校验 E_SNAPSHOT（要求8）
│   ├── pipeline.py            # 编排与 result_report / verification_checklist 写出
│   ├── cli.py                  # 命令行入口：run / readback
│   └── codes.py                # E_EDIT / E_SPACING / E_SNAPSHOT 业务码
├── scripts/
│   ├── build_fixture.py        # 确定性人工草稿生成器（已知笔画区间与几何）
│   ├── verify_acceptance.py   # 验收脚本（47 项断言）
│   └── preview_png.py          # 纯 NumPy+zlib 的 SVG 同源 PNG 预览
├── tests/test_strokebench.py  # 解析/几何/生成/快照单元测试
└── output/                     # 运行产物（报告、清单、样张、快照）
```

## 数据契约

草稿 `glyph_draft.json`（坐标原点为字形基准点，x 右 y 上，单位 pt）：

- `glyphs[].contours[]`：`{contour_id, points: [[x,y],...], closed:true}`，
  每个点列为一条闭合轮廓环（末点隐含回到首点；也接受显式重复首点）。
- `glyphs[].stroke_intervals[]`：`{stroke_id, name, kind, order, contour_range:[i,j]}`，
  笔画按**闭合轮廓编号的包含区间**标注（本夹具每笔恰好一个轮廓，`永` 的捺为
  `order=8, contour_range=[7,7]`）。
- `kerning_table`：`glyph_advances_pt`（逐字前进量）、`pair_kerning_pt`（字偶距）、
  `stroke_safe_gap_pt`（重绘笔画与相邻笔画的安全间距，本夹具 2.0 pt）、
  `char_safe_gap_pt`（样张字间最小净距）、可选 `stroke_pair_safe_gap_pt` 逐对覆盖。

指令 `edit_instructions.json`：`commands[]` 每条含 `id`、`text`（中文自然语言）、
可选 `seed`、`steps`、可选 `coefficients`（确定性系数覆盖，用于压力场景）；
`sample_sheet` 指定主预览指令、参照字与固定画布。

## CLI 用法

```bash
# 完整流水线：读草稿+指令 -> 生成 -> 核验 -> 写出全部结果
python3 -m strokebench.cli run \
  --draft data/glyph_draft.json \
  --instructions data/edit_instructions.json \
  --out output

# 快照回读（按参数复现并逐点校验；不一致返回码 2 + E_SNAPSHOT + first_diff_index）
python3 -m strokebench.cli readback \
  --snapshot "output/snapshots/永__yong-na__cmd-yong-na-normal.json"
```

`output/` 产物：

- `inventory.json`：要求1 的逐字逐笔画区间/包围盒/闭合性/笔画对间距清单。
- `style_reference.json`：要求7 的参照集成员、逐笔画宽度/曲率样本与统计量、阈值。
- `synthesized_glyphs.json`：每条成功指令的完整合成字，每个轮廓带
  `point_sources`（`original`/`redrawn`）。
- `result_report.json`：全部命令的结构化结果、业务码、偏离度、异常清单、落位与回读。
- `sample_layout.json` + `sample_sheet.svg`：要求6 的逐字落位坐标与全部轮廓描边数据。
- `snapshots/*.json` + `snapshot_index.json`：要求8 的参数槽位/种子/步数/系数/源轮廓/
  合成轮廓快照与 SHA256。
- `verification_checklist.md`：面向设计师的中文核验清单；`acceptance_report.json` 为验收结果。

## 方法要点

- **解析（要求2）**：先定位目标字（`X字`/字库字符匹配/显式字段），再定位笔画
  （`第N笔` 中文数字、笔画名与书体别名如 捺/磔、显式 stroke_id）；槽位覆盖
  方向（上挑/下压/顺向）、粗细（粗/细/适中，含“粗细适中”等中性习语屏蔽）、
  曲率（夸张扭曲/平直/自然）、收锋尖锐度与强度修饰词。同指令内或同批次同笔画
  出现粗/细对立即 `E_EDIT`，`conflict_fields=["thickness"]` 并列证据，不进入生成。
- **生成（要求3）**：从目标原环恢复中心脊线与半宽剖面（直径两端为两笔尖，
  并按“更尖锐的帽端”规范朝向，使收锋/上挑作用于捺的末端）；用
  `np.random.default_rng(seed)` 按固定调用顺序抽取 `steps` 个二维潜变量，
  每步偏移按 `width_scale / curvature_scale / direction_scale / latent_scale`
  缩放，经边缘保持平滑解码为左右链闭合环；曲率连续性以解码脊线的相邻转角跳变
  判定（阈值 0.9 rad，超标则加平滑迭代）。同一 seed/steps/系数逐点一致。
- **合成与间距（要求4）**：仅替换目标区间轮廓，其余轮廓按同一数组逐点拷贝并标记
  `original`；`audit_immutability` 逐轮廓 `np.array_equal` 举证。随后计算重绘环与
  每个相邻笔画环的最小距离，低于字距表安全间距即抛 `E_SPACING` 并返回冲突笔画对，
  该结果不写快照。
- **风格核验（要求5/7）**：参照集 = 同字库中未被任何编辑命令目标触及的字形
  （本批次为 水/木/禾/本，18 个笔画）。每笔画提取脊线全宽样本与物理曲率样本；
  重绘笔画相对参照“笔画级中位数分布”算 MAD 稳健 z，并统计落在参照池 5%–95%
  分位之外的样本比例。`|z|≥3.0` 或尾部分数 ≥0.5 判越界；异常记录按
  `deviation_score=max(|z_w|,|z_c|)` 降序，标注 `width`/`curvature`。
- **排版（要求6）**：按 `glyph_advances_pt` + `pair_kerning_pt` 计算字距表笔位，
  再用实际轮廓包围盒做碰撞/净距强制（必要时右移并记录 `placement_shift_pt`），
  最后独立复算任意两字包围盒不相交；输出画布坐标描边数据与 SVG（重绘捺红色高亮）。
- **快照（要求8）**：快照自包含源轮廓、参数槽位、种子、步数、系数与合成轮廓；
  回读时按参数重新生成并逐点比较，不一致返回 `E_SNAPSHOT` 与首个差异点序号。

## 本夹具批次的实测结果

| 指令 | 场景 | 结果 |
| --- | --- | --- |
| `cmd-yong-na-normal` | “捺笔收锋更尖锐、末端轻微上挑，粗细适中、曲率自然” | 成功；范围外 424 个原值点逐点未变；W z=1.05、C z=2.72，在界内；快照回读一致 |
| `cmd-yong-na-style-out` | “极度粗重、曲率夸张扭曲、末端大幅上挑”（系数加压） | 成功且间距合格（最近 na-短撇 2.51 pt ≥ 2.0）；异常清单第 1 名，W z=4.23、C z=8.26，宽度+曲率双越界 |
| `cmd-yong-na-spacing` | “无限制加粗、剧烈膨胀”（width_scale=3.6） | `E_SPACING`：`yong-na`↔`yong-zhuo` 0.03 pt < 2.0 pt，拒绝且无快照 |
| `cmd-edit-unknown-char` | 目标字 `龘` 不在字库 | `E_EDIT`，`conflict_fields=['target_char']` |
| `cmd-edit-unknown-stroke` | “永字第9笔”（永仅 8 笔） | `E_EDIT`，`conflict_fields=['target_stroke']` |
| `cmd-edit-conflict-thickness` | 同一捺“既要明显加粗，又要非常纤细” | `E_EDIT`，`conflict_fields=['thickness']` |

验收脚本 `scripts/verify_acceptance.py` 共 47 项断言全部通过；
`tests/test_strokebench.py` 9 个测试全部通过。视觉预览见
`output/sample_sheet_preview.png`（五字样张）与 `output/yong_zoom.png`（永字放大，
红色为重绘捺）。

## 业务码

| 码 | 含义 | 关键载荷 |
| --- | --- | --- |
| `E_EDIT` | 目标字/笔画不存在，或同笔画粗细（/曲率/挑向）描述矛盾 | `conflict_fields`、`conflicts`、`available_chars/strokes` |
| `E_SPACING` | 重绘笔画与相邻笔画最小间距低于字距表安全间距 | `conflict_pairs:[{pair,min_distance_pt,safe_gap_pt}]` |
| `E_SNAPSHOT` | 快照轮廓与参数复现不一致（含外部轮廓比对/篡改） | `first_diff_index` |

本工作台不做任何网络调用；随机源仅为 `numpy.random.default_rng(seed)`，
不使用系统时间或全局随机态参与轮廓生成，因此同输入可跨进程逐点复现。
