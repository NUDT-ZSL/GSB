# 园林植被逐机位可见性预演系统（gardenvis）

面向风景园林方案汇报前的植被观感预演：沿既定游览路径逐机位完成
**视锥球面粗剔除 → 遮挡体深度金字塔层级遮挡查询 → 树种/材质实例化批次组织
→ 独立解析参考核对与差异清单 → 增量重算 → 俯视可视化 → 版本化快照**
的完整闭环。仅依赖 NumPy（可视化用 matplotlib，校验图片用 Pillow，均为可选）。

## 运行方式

```bash
pip install -r requirements.txt          # 环境已自带 numpy/matplotlib 时可跳过
python3 run_pipeline.py                   # 全量：garden + massive + nearfield + 全部验收
python3 run_pipeline.py --quick          # 冒烟：garden + nearfield，降低参考采样
python3 run_pipeline.py --profiles nearfield
python3 -m unittest discover -s tests -v # 9 项单元/集成测试
python3 verify_acceptance.py              # 等价于 run（流水线 + 验收断言，失败退出码 1）

# 只生成固定种子场景与解析参考
python3 -m gardenvis.cli generate --profile all

# 视图应用：加载快照并渲染俯视图（自动校验遮挡体版本，过期返回码 2）
python3 -m gardenvis.cli view --snapshot output/snapshots/runs/garden_<ver>_<ts>

# 比较两轮快照的逐视角可见差异
python3 -m gardenvis.cli compare --old output/snapshots/incremental/run_A_camera_v1 \
                 --new output/snapshots/incremental/run_B_camera_v2
```

所有路径默认相对仓库根目录（配置见 `config/default_config.json`）。

## 目录结构

```
config/default_config.json   全部参数（种子、分辨率、采样数、批次容量、剖面开关）
gardenvis/
  model.py          场景/相机/遮挡体/实例/结果数据结构与版本标识
  rng.py            FNV-1a 种子派生、规范 JSON/SHA-256 版本哈希
  config.py         JSON 配置加载
  camera.py         相机基、视图/投影矩阵、Gribb-Hartmann 六视锥平面、投影
  frustum.py        六平面批量球面判交（outside/inside/crossing）+ 退化处理
  rasterize.py      遮挡体三角网格软件深度光栅化（透视正确、双面、逐遮挡体）
  pyramid.py        深度金字塔（2×2 保守 max 下采样）
  occlusion.py      粗→细层级遮挡查询，三类标签 + 提前终止统计
  reference.py      独立解析参考：高度场射线求根 + 精确 Möller–Trumbore 射线-三角形
  batches.py        树种+材质分组、容量切块、容量-批次数取舍表
  diff.py           三类可见性差异清单（稳定排序）CSV/JSON
  impact.py         增量受影响视角判定（深度贡献 + 新旧包围球-视锥）
  engine.py         逐视角纯计算链编排、全量/增量引擎、粗糙基线
  snapshot.py       快照目录（snapshot.json + visibility.npz）、版本校验、轮次比较
  visualize.py      俯视分类图/批次着色图/差异位置图/多视角总览/HTML 图库
  generator.py      固定种子三剖面生成器 + 场景/参考落盘与重载
  pipeline.py       端到端产物编排、粗糙基线对照、增量演示
  acceptance.py     验收断言套件 → output/acceptance_report.json
  cli.py            generate/run/verify/view/compare 命令
run_pipeline.py     运行入口
verify_acceptance.py 验收入口
tests/test_gardenvis.py  单元/集成测试
data/scenes/<profile>/  生成的场景数组、元数据与解析参考（npz/json）
output/              差异清单、地图、图库、快照、报告、验收报告
```

## 场景剖面（固定种子 `20261203`，可复现）

- `garden`（11,340 株、10 机位）：路径近景乔木群（含刻意跨越视锥边界的大树冠
  探针）、人工坡地脊线（带鞍部缺口）、脊后整片坡地灌木、远处背景林带，以及
  矮墙（增量移动/缩放目标）、亭、门楼三个构筑物。
- `massive`（52,000 株、6 机位）：单视角（`m_v00`，72° 宽视场）候选实例数万，
  验证批量向量化管线的规模性能。
- `nearfield`（约 1.5k 株、4 机位）：44m 宽、10m 高、紧贴机位的大遮挡墙，
  带角色标记的探针簇：墙后完全遮挡、墙顶以上清晰、墙顶边缘半遮挡、
  墙侧/墙边、墙前近景乔木，用于核对层级遮挡查询。

重复生成的数组字节与 `occluder_version`/`view_set_id` 完全一致（测试覆盖）。

## 关键设计与验收对应

- **视锥粗剔除（要求 1）**：球心到六个归一化平面的有符号距离配合半径判交；
  `d+r < -eps` 为完全在外，`d-r >= -eps`（六平面）为完全在内，其余为跨越并
  一律保留为候选。球心恰在平面、零半径点在边界、近裁剪面极近、巨大近球等
  退化情形均有显式归类与测试。
- **深度金字塔层级遮挡（要求 2）**：基础深度缓冲由三角网格光栅化得到；上采样
  层取 2×2 块 **max**，使粗层“整块完全遮挡”结论可靠（块内每个基础像素的最近
  遮挡体都在球的最近点之前），粗层证明即提前终止；否则下钻到基础层，在球投影
  圆盘上做确定性分层采样核实，输出 `fully_occluded / partial_visible /
  unoccluded`。近景大墙在粗层仍是连续大片瓦片，不会因稀疏采样漏挡；边界情形
  一律下钻。验收用近景样本与“粗层证明 vs 稠密精确射线”一致性核对（测试与
  `acceptance_report.json` 记录）。
- **实例化批次（要求 3）**：严格按 `(species_id, material_id)` 分组，同批
  共享树种材质并携带 `[x,y,z,yaw,sx,sy,sz]` 变换；默认每批上限 8192 实例，
  超容按稳定顺序切块。报告给出 1024/2048/4096/8192/16384/不切块的
  “键数-批次数-最大批大小”取舍表：不切块批次数最少（=活跃键数），切块换取
  有界实例缓冲。
- **差异清单（要求 4）**：以生成器独立解析参考（地形高度场解析求根 + 构筑物
  精确射线-三角形；与金字塔光栅化完全不同的算法路径）为基准，输出
  `ref_visible_but_culled`、`ref_fully_occluded_but_retained`、
  `ref_partial_but_wholly_culled` 三类记录，含实例 id、视角、类别、参考状态、
  管线决策、树种材质、坐标、分区/角色与参考遮挡比例；按
  `(视角序号, 类别固定序, 实例 id)` 稳定排序，写出 UTF-8-SIG CSV（Excel 可直接
  打开）与 JSON。`garden_naive_visibility_diff.csv` 是“球心视锥 + 无遮挡”
  粗糙基线的对照清单，复现题目描述的两类错误及其空间位置图。
- **增量重算（要求 5）**：相机参数变化只重算对应视角；遮挡体变化时，对每个
  未改相机的视角，若改动遮挡体上一轮写入过深度，或其旧/新包围球与该视角
  六视锥相交，才纳入受影响集合；其余视角复用已提交结果。该规则是保守上界，
  保证不漏。`output/reports/incremental_equivalence.json` 记录两阶段（改相机 /
  再移动缩放矮墙）的受影响视角、判定原因，以及增量结果与全新全量重算的
  逐视角可见集合、候选集合、批次签名完全一致（单元测试亦覆盖）。
- **可视化（要求 7）**：每视角一张俯视地图：灰点=视锥外，红×=被遮挡剔除，
  保留实例按 `(树种,材质)` 批次稳定配色并附图例；另有全视角总览、差异位置
  专题图、粗糙基线差异图和 `gallery.html`/顶层 `output/index.html` 图库
  （含中文统计表与版本徽章；无中文字体环境自动回退英文标注）。
- **快照与版本（要求 8）**：每次预演写 `output/snapshots/runs/<profile>_<版本>_<时间>/`
  （`snapshot.json` 元数据 + `visibility.npz` 逐视角可见/候选 id、标签、批次
  归属与变换），快照带 `view_set_id` 与 `occluder_version`（几何字节 SHA-256）。
  `gardenvis.cli view` 加载时校验遮挡体版本，不一致抛 `StaleSnapshotError`
  并以退出码 2 拒绝显示；相机路径调整演示保留 A/B/C 三轮快照并生成
  `camera_path_comparison.json`、`occluder_change_comparison.json` 轮次差异。

## 验收产物

运行 `python3 run_pipeline.py` 后查看：

- `output/acceptance_report.json`：全部验收断言（产物完整性、确定性、参考核对、
  近景角色簇、视锥退化、批次不变量、差异排序与基线检出、增量等价、快照版本守卫）；
- `output/reports/*_report.json`：逐视角计数、批次统计、金字塔提前终止、耗时；
- `output/diffs/*.csv|json`：正式管线与粗糙基线差异清单；
- `output/maps/**/*.png` 与 `*/gallery.html`、`output/index.html`：可视化；
- `output/snapshots/`：正式快照与增量 A/B/C 快照及比较；
- `data/scenes/*/`：可复现场景与独立解析参考。

## 确定性说明

所有随机数来自按 `(主种子, 用途, 剖面)` FNV-1a 派生的 `np.random.Generator`，
绘制与排序均使用稳定顺序；版本标识只依赖几何/相机规范字节。固定种子下重复
运行生成的实例坐标、参考清单与统计一致（`TestGeneratorDeterminism`）。
