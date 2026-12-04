# FoldBench · 包装彩盒折痕形变桌面工作台

面向印前美工的本机可反复运行的工作台：把确定性生成的彩盒平面展开稿按折痕切分成面板，
建立面板—折痕拓扑与跨折痕图案登记，按折角/面板尺寸建立二维仿射并对跨折痕图案施加
局部弯曲形变，逐面板量化相对折痕定位基准的偏移与两方向拉伸率、以及定位标记相对生成器
真值的残差，按印前容差输出三类错位清单；支持折痕/折角/图案/容差修改后的增量重算与
全量比对、SQLite 版本持久化与版本差异，以及 Tkinter 三栏并列桌面界面。

全部样本由内置确定性生成器按固定种子产出，不依赖任何外部数据；SQLite 仅用标准库
`sqlite3`；图像与数值计算使用 NumPy + Pillow；界面使用 Tkinter。

## 快速开始（WSL Ubuntu）

```bash
# 1) 一键准备环境（检查 Python、必要时安装 python3-tk、pip 依赖、中文字体）
bash setup_env.sh

# 2) 启动桌面工作台（WSLg 下 DISPLAY=:0 已验证可开窗）
python3 main.py

# 3) 运行验收自检（不需要显示器，退出码 0 表示全部通过）
python3 main.py verify

# 4) 运行单元/验收测试
python3 -m pytest tests -q
```

手动准备环境等价于：

```bash
sudo apt-get update && sudo apt-get install -y python3-tk
python3 -m pip install -r requirements.txt   # numpy / Pillow / pytest
```

中文稿面绘制优先使用 Noto Sans SC（自动探测 `~/.local/share/fonts`、
`/mnt/c/Windows/Fonts`、系统 Noto CJK、DejaVu 回退）。界面字体经 fontconfig 回退，
`setup_env.sh` 会把 Windows 侧 Noto Sans SC 复制到用户字体目录并 `fc-cache`。

## 命令行入口

| 命令 | 作用 |
| --- | --- |
| `python3 main.py` | 启动 Tkinter 桌面工作台（启动时自动生成样本并保存 v1） |
| `python3 main.py verify` | 运行 6 项验收自检，写出 `output/acceptance_report.txt` / `.json` |
| `python3 main.py generate` | 仅生成确定性样本到 `data/sample_project/`（`dieline.png` + `dieline.json`） |
| `python3 main.py recompute` | 生成样本 → 全量折叠 → 诊断 → 写入 SQLite 与 `data/versions/vN/` 预览图 |
| `python3 main.py topology` | 打印面板/折痕/相邻拓扑/跨折痕登记 JSON |
| `python3 main.py diff A B` | 对比两个 SQLite 版本的偏移、拉伸、残差与超差面板集合 |
| `python3 main.py ui-smoke` | 无交互构建界面并走查全部回调（含修改/比对/历史/差异对话框） |

所有命令支持 `--config config/default_config.json` 指定配置。

## 桌面界面

窗口三栏并列（默认 1920×1080，可拖拽分隔条）：

- **① 平面展开稿**：显示生成稿位图，叠加面板编号芯片、面板包围盒、红色折痕线与折痕 ID、
  按布局类型着色的图案区轮廓、定位标记；点击面板可选中。
- **② 折叠后图案形变预览**：13 个面板的折叠瓦片联系表（每瓦片以折痕基准边为顶边，
  横轴 `U` 沿折边、纵轴 `V` 垂直折边入板），附基准折痕与最大偏移/拉伸/残差；
  勾选“选中面板大图”可查看单面板形变瓦片；点击瓦片定位面板。
- **③ 错位诊断视图**：展开图示意板上按容差类别着色——红=`偏移超差`、
  橙=`拉伸超差`、紫=`定位残差超差`，紫色十字为超差标记。
- 下方 Notebook：`错位清单`（类别/面板/区域/方向/实测/容差/超差量，行按类别着色，
  点击任一行即把三视图与面板信息定位到对应面板-折痕登记，并显示归属说明）、
  `逐面板数值`（全部登记的偏移/拉伸）、`版本历史`（回看任一历史版本或返回当前稿）。
- 顶部工具栏：生成样本、加载展开稿目录（含 `dieline.json`/`dieline.png`）、
  验收自检、局部/全量比对、版本历史、版本对比；参数行可改折痕坐标/折角并一键应用、
  平移图案区 `dx/dy`、调整三类容差；每次应用都触发增量重算并自动保存一个新版本。
- 状态栏显示当前版本、实体计数、错位计数、容差与“局部重算=全量 ✅ / 首个不一致面板”。

## 样本与三类退化布局

默认配置（`config/default_config.json`，种子 `20261205`）产出一款 4 面板围盒彩盒：

- 13 个面板：`P0–P3` 四个主体板（前/右/后/左）、`T0–T3` 上盖片、`B0–B3` 下盖片、
  `G` 粘口；12 条折痕：竖折痕 `CV1/CV2/CV3/CG` 与横折痕 `HT0–HT3/HB0–HB3`，
  标称折角 90°。
- 4 个图案区：`ART_BRAND`（P0 主品牌对照，不跨缝）、
  `ART_CROSS`（圆心严格落在 `CV1` 上的跨折痕圆标，登记到 P0/P1 两个面板）、
  `ART_NEAR`（贴近 `CV2` 的标签，注入已知沿折边偏移 +16px）、
  `ART_CORNER`（压住 `CV1 × HT0/HT1` 折角的徽章，跨两条折痕线，产生 6 条
  “面板×折痕”登记，其中 P0 沿 `CV1` 与 `HT0` 各登记一次并带归属说明）。
- 18 个定位标记；`M_P0_A/M_P0_B` 注入已知平面移位 `(11,9)px`（残差真值
  `√(11²+9²)=14.2127px`），其余标记与解析边界严格对齐、折叠残差≈0。
- `dieline.json` 内附 `marks[].truth_uv`（生成器参考折叠真值）、
  `panels[].bbox`（解析边界）与 `ground_truth`（全部登记的 golden 指标与标记残差）。

同参数重跑时 `dieline.json` 与 `dieline.png` 的 SHA-256 完全一致（验收 C02 校验）。

## 形变与计量模型（`foldbench/geometry.py`）

1. **折痕坐标系**：对每条“面板×折痕”登记，以折痕段起点为原点 `O`、沿折痕方向为
   `eu`（折叠 `U` 轴）、垂直指向面板内部为 `ev`（折叠 `V` 轴）；flat 点 `p` 得
   `(u,v)`。
2. **面板二维仿射**：`U = u`，`V = k(θ)·v`，`k(θ)=1+sensitivity·(90−θ)`
   （标称 90° 时为 1；折角修改直接进入仿射参数并持久化）。仿射六参数随版本入库。
3. **跨折痕局部弯曲**：弯曲强度 `a(θ)=clamp((180−θ)/90,0,2)`（展平 180° 为 0、
   正交 90° 为 1、更尖锐折角更大）；弯曲带内平滑剖面 `prof(v)`（折边处为 1、
   带宽外为 0）。沿折边应变 `g(v)=strain·boost·a·prof(v)`，使
   `dU/du = 1+g(v)`（沿折边拉长）；垂直漂移 `d(v)=drift·boost·a·prof(v)`
   产生相对尺寸基准的位置偏离。角区额外乘 `corner_boost`。
4. **指标**：在图案区形状内做确定性网格采样（步长可配），拉伸率为局部应变分量的
   区域均值（另报峰值）；偏移为映射后图案锚点相对生成器标称基准坐标的
   `offset_u/offset_v`（沿折边/垂直折边，带符号与方向标签）；标记经所属面板基准
   折痕仿射映射后与 `truth_uv` 求残差。
5. **预览渲染**：对输出瓦片网格做逆映射（漂移方程二分求逆 + 应变解析反解），
   双线性采样原稿 RGBA；面板域外像素透明且 RGB 清零，保证缓存面板哈希稳定。

## 容差与错位清单（`foldbench/diagnose.py`）

容差在 `config/default_config.json -> tolerances`，界面可实时调整：

- `offset_px`（默认 10px）：`|offset_u|` 或 `|offset_v|` 超差 → `offset` 类；
- `stretch_ratio`（默认 0.05，即 ±5%）：`|stretch_u−1|` 或 `|stretch_v−1|` 超差
  → `stretch` 类；
- `mark_residual_px`（默认 6px）：标记残差超差 → `residual` 类。

每条缺陷记录含 `defect_id、类别、面板、区域/标记、折痕/登记 ID、方向标签、实测值、
容差、超差量、单位、归属说明`。跨两条折痕的图案在每个“面板×折痕”登记各产生记录，
归属文本说明其跨面板传播关系。默认样本诊断结果为 19 项：偏移 9、拉伸 8、残差 2，
涉及面板 P0/P1/P2/T0/T1。

## 增量重算与一致性（`foldbench/incremental.py`）

修改折痕坐标/折角或图案位置后：

- 直接脏面板 = 折痕相邻面板 + 该折痕上的登记面板；图案移动 = 该区域的全部登记面板；
  容差修改不改变几何（仅重诊断）；模型参数修改为全量。
- 再沿“同一跨折痕图案共登记”的面板传播图做 BFS 闭包（跨折痕位移传播通道）。
- 仅对脏面板调用 `compute_panel`，干净面板复用上一版本结果；随后**总是**再跑一次
  全量折叠作为参考，逐面板比较预览 PNG 哈希与全部偏移/拉伸/残差/仿射数值，
  输出 `consistent` 与 `first_mismatch_panel`。
- 验收 C05 中把 `CV1` 从 580 移到 592：仅重算 `P0/P1/T0/T1`（4/13），
  三次连续修改（折痕坐标、`CV2` 折角→84°、`ART_CROSS` 平移）局部与全量
  13 个面板像素/指标全部一致，首个不一致面板均为 `None`。

## 版本持久化与差异（`foldbench/storage.py`）

SQLite 库默认 `data/foldbench.db`（标准库 `sqlite3`），表：

- `versions`：版本号、项目、标签、时间、修改摘要、完整 config/spec/容差 JSON、
  一致性报告、缺陷计数与分类摘要；
- `panel_results`：每版本每面板的仿射六参数、全部登记指标与标记残差 JSON、
  汇总、折叠预览 PNG BLOB、哈希与瓦片尺寸；
- `defects`：逐缺陷结构化记录。

同时把每版本预览导出到 `data/versions/v<id>/panel_<PID>.png` 与
`folded_contact.png`。界面“版本历史”可回看任一版本的参数/数值/预览/缺陷；
“版本对比”与 `python3 main.py diff A B` 输出各登记 `offset_u/offset_v/stretch_u/
stretch_v` 的 A→B 与 Δ、标记残差变化、超差面板集合的新增/消除、缺陷 ID 增减与
是否改善。验收 C06 验证 v1→v2（`ART_NEAR` 上移 8px）检出近缝偏移 −8px、
P2 偏移超差消除、缺陷 19→18、`improved=True`。

## 代码结构

```
main.py                  # 入口与子命令（GUI/verify/generate/recompute/topology/diff/ui-smoke）
setup_env.sh              # WSL Ubuntu 环境准备
config/default_config.json  # 种子/版面/弯曲模型/容差/渲染/存储/界面颜色
foldbench/
  config.py               # 配置加载与深度合并、路径解析
  model.py                # 规格文档模型与 Project
  fonts.py                # CJK 字体探测与缓存
  generator.py            # 确定性生成器 + 矢量稿绘制 + 真值挂载
  topology.py             # 切面板、折痕邻接拓扑、跨折痕登记与归属文本
  geometry.py             # 折痕坐标系、仿射、弯曲场、应变、逆映射 warp
  folding.py              # 逐登记指标、标记残差、面板预览、全量折叠、结果比对
  diagnose.py             # 三类容差判定与缺陷清单/汇总
  edits.py                # 折痕坐标/折角/图案位移的纯规格修改（同步重算面板边界）
  incremental.py          # 脏面板传播闭包 + 局部/全量比对
  storage.py              # SQLite 版本存储、历史加载、版本差异
  views.py                # 平面叠加图/折叠联系表/诊断板 PIL 渲染与点击命中矩形
  verify.py               # C01–C06 验收自检与报告
  pipeline.py             # Workbench 编排（生成/加载/编辑/重算/持久化/历史）
  ui/
    image_view.py         # 自适应 PIL Canvas 与点击坐标映射
    app.py                # Tkinter 主窗口、回调、历史/差异/验收对话框、ui-smoke
tests/test_core.py        # 手算公式校验 + 三类布局 + 增量一致 + 完整验收 runner
output/                   # 验收报告等产物（gitignore）
data/                     # 样本工程、SQLite、版本预览（gitignore）
```

## 验收结论

`python3 main.py verify` 六项全部 PASS（退出码 0）：

- C01 环境：Python 3.14 / NumPy 2.5 / Pillow 13 / Tk 可用（WSLg 可开窗）；
- C02 确定性：同参数两次生成的 `dieline.json`、`dieline.png` 哈希一致；
- C03 真值残差：正常标记残差 < 1e-6px；注入角部标记残差 14.2127px 与真值注入量一致；
- C04 三类布局：跨缝圆标双面板检出沿折边拉伸（≈1.087–1.090 > 1.05）与垂直偏移
  （13px > 10）；近缝标签沿边偏移 16px 精确命中；压角徽章 6 条登记、P0 双折痕各
  登记一次且归属完整；三类缺陷齐全；
- C05 局部/全量：三次修改后 13 面板像素哈希与指标全部一致，首不一致面板为 None，
  首次修改仅重算 4/13；
- C06 持久化/差异：13 面板仿射+指标+预览 BLOB 与缺陷清单按版本入库，历史可回看，
  v1→v2 差异与改善判定正确。

`python3 -m pytest tests -q`：9 个测试全部通过。`python3 main.py ui-smoke`：
界面构建、三视图图像、19 条缺陷树、全部修改/比对/历史/差异回调走查通过。

## 说明与边界

- 本工具的“折叠形变估算模型 v1”是显式、确定性、可核对的工程模型：刚性面板仿射 +
  折边局部应变/漂移场，用于印前对位与拉伸的量化诊断；它不是有限元真实折叠仿真，
  但所有数值都由同一套几何函数同时驱动生成器真值、工作台计算与预览渲染，可复算、可测试。
- 加载外部本 schema 的 `dieline.json`（连同 `dieline.png`）可直接诊断；对本生成器
  产出的工程，图案位置编辑会基于矢量记录重绘稿图，保证栅格与规格同步。
- 界面在无显示器的 CI 中不需要启动；`verify` 与 `pytest` 全程无头运行。
