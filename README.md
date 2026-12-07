某园林设计团队在方案汇报前发现，同一景观方案在正视、左斜、右斜与俯瞰四个设计视角下的植被纹理颜色与密度明显不一致，评审专家无法判断哪一视角的纹理可信；同时团队刚修改了一处林缘植被配置，却不知道是否需要重新生成全部视角的贴图。设计师手头有场地高程与坡向网格、带种类和位置的植被配置清单、逐时日照方位与强度记录、四个设计视角的相机内外参，以及固定随机种子与生成步数。团队希望在本机离线完成条件编码、逐步潜变量生成、参数化贴图解码与跨视角重投影核验，并在局部修改后仅重生成受影响的纹理块。

任务环境与准备：
确认 Linux（WSL Ubuntu） 工作目录可写，准备 Python 3 运行环境。
安装 NumPy 用于地形网格、条件向量、潜变量迭代与重投影矩阵运算。

业务要求：
1. 从地形高程与坡向网格、植被配置清单和逐时日照条件构建条件编码：按坡向网格计算每块纹理的坡向分量，按植被条目汇总密度与种类，按日照方位与强度合成逐块日照分量，输出带纹理块编号、坡向、植被密度和日照方位分量的条件向量记录，并保证同一输入重复编码结果逐位一致。
2. 以条件向量为引导，按固定随机种子在纹理潜变量上逐步迭代更新，每一步的噪声由种子与步骤号确定派生，迭代结束后输出逐块潜变量；同一条件与种子重复生成必须逐位一致，并把种子、总步数、每步潜变量摘要与颜色均值写入生成参数快照。
3. 在统一参数化空间把潜变量解码为地表纹理与植被材质贴图，按坡度与植被密度决定各地表类型的混合比例，记录每块贴图对应的参数化坐标范围与来源植被条目，使贴图中同一植被条目在不同纹理块处保持色调一致。
4. 依据四个设计视角的相机内外参，将参数化贴图重投影回各视角图像，在视角边界与纹理块接缝的邻域上计算纹理颜色差与植被密度差，逐视角输出一致性报告，报告需列出超差接缝位置、差异数值与涉及的纹理块编号。
5. 在植被配置清单发生局部修改后，依据纹理块与植被条目的依赖关系圈定受影响的纹理块，仅重生成这些块的潜变量与贴图，并与全量重生成结果逐像素比对，输出差异清单，清单包含受影响块编号、重生成块数与不一致像素数。
6. 提供按固定种子生成园林场地样本的生成器，输出高程网格、坡向网格、植被配置清单、日照条件与四个视角相机参数，并支持生成两类规模样本：单视角数千纹理块的常规场地与含大遮挡体近景的场地，作为没有真实景观资产时的唯一输入来源。
7. 将每块贴图、条件向量记录、生成参数快照与一致性报告持久化到本地文件，支持按方案编号与种子回读，回读后的贴图与报告需与生成时逐字节一致，便于评审中复现某一视角的纹理来源。
8. 提供多视角重投影可视核对视图，在各视角图像上叠加接缝位置与差异数值，标注超差块编号，并在异常输入（缺失坡向、植被条目越界、视角参数维度不符）时给出业务错误码与可读说明。

验收：
以人工构造的单一植被解析纹理核对坡向与日照分量及重投影颜色；检查两次生成逐像素一致；局部修改后增量结果与全量结果逐像素比对。

---

## 离线实现与运行方式

本仓库已实现一个仅依赖 `NumPy` 与 `Pillow` 的离线园林纹理条件生成和多视角核验管线，代码位于 `landscape_texture/`。所有随机过程均由种子、步骤号和稳定块编号派生，不访问网络，也不依赖真实景观资产。

### 环境与命令

```bash
python3 scripts/check_env.py
python3 -m pip install -r requirements.txt

# 生成两类内置样本：regular=60x60=3600 块；occluder=24x24=576 块且含近景大遮挡体
python3 main.py generate-sample --kind regular --seed 20261208 \
  --scheme-id garden-regular --output outputs/samples/garden-regular.json
python3 main.py generate-sample --kind occluder --seed 20261208 \
  --scheme-id garden-occluder-close --output outputs/samples/garden-occluder-close.json

# 全量运行：条件编码 -> 逐步潜变量 -> 参数化解码 -> 四视角重投影 -> 接缝审计 -> 叠加视图
python3 main.py run \
  --sample outputs/samples/garden-regular.json \
  --output outputs/runs/garden-regular/seed_20261208/base

# 按方案编号与种子回读并校验 SHA-256、PNG/NPY 像素一致性和报告字节
python3 main.py readback \
  --scheme-id garden-regular --seed 20261208 \
  --runs-root outputs/acceptance/runs --run-name base

# 自动化验收：解析纹理、两次生成一致性、3600 块增量比对、遮挡样本、错误码
python3 run_acceptance.py
pytest -q
```

完整验收报告写入 `outputs/acceptance/acceptance_report.json`。当前本地验收结果为 18 项检查全部通过；`pytest -q` 为 8 项通过。常规样本中修改 `V_EDGE_FOREST_01` 密度后，依赖闭包圈定 34 个纹理块，增量结果与全量修改结果的图集、逐块贴图、四视角渲染和叠加图像素不一致数均为 0。

### 模块职责

- `landscape_texture/generator.py`：固定种子生成常规数千块场地、近景遮挡场地和单植被解析样本。
- `landscape_texture/conditions.py`：坡向圆周分量、坡度/高程归一化、植被足迹重叠汇总、物种权重、逐时日照强度加权方位合成与块-条目依赖图。
- `landscape_texture/latent.py`：每块独立的条件引导迭代；噪声由 `SeedSequence([seed_low, seed_high, step, block_index, latent_dim])` 确定性派生。
- `landscape_texture/decoder.py`：统一参数化图集解码；按 `rock/soil/grass/plant` 混合比例和共享物种调色板生成 RGB 贴图与密度图。
- `landscape_texture/cameras.py`：相机内外参校验、世界坐标到相机坐标、图集角点坐标到图像坐标的单应矩阵。
- `landscape_texture/reprojection.py`：逐相机逆映射、双线性采样、地形平面参数化重投影和盒体遮挡绘制。
- `landscape_texture/audit.py`：枚举纵向/横向块接缝，在投影后接缝邻域计算颜色差和密度差，输出逐视角超差记录及跨视角 spread。
- `landscape_texture/visualize.py`：四视角叠加 PNG、Top 15 可读标注、全量 marker 图例、每视角 CSV、联系表和 `review.html`。
- `landscape_texture/storage.py`：原子写入、SHA-256 manifest、逐块 NPY/PNG、报告/JSONL/CSV、回读与像素校验。
- `landscape_texture/pipeline.py`：全量运行、局部修改依赖圈定、仅受影响块重生成、增量/全量目录逐像素比对。

### 坐标与确定性约定

- 世界坐标为 `X` 向东、`Y` 向北、`Z` 向上；坡向角度为自正北顺时针的下斜坡方位，`0=北、90=东、180=南、270=西`。
- 地形数组第 0 行对应场地北侧；图集/UV 原点在左上角，块 `(row, col)` 的参数范围为 `u∈[col/Bx,(col+1)/Bx]`、`v∈[row/By,(row+1)/By]`。
- 相机坐标采用 `X` 右、`Y` 下、`Z` 前；图像坐标使用左上角原点的像素角点约定，像素中心为 `(col+0.5, row+0.5)`。
- 同输入、同种子、同步数和同代码版本下，条件向量、潜变量、PNG/NPY 与规范化 JSON 均可重复； manifest 保存每个产物的 SHA-256。

### 运行目录产物

每个 run 目录包含：

- `input_snapshot.json`：本次使用的完整输入样本快照。
- `conditions.json`、`condition_vectors.npy`：逐块条件记录、依赖关系和固定顺序条件向量。
- `generation_snapshot.json`：种子、总步数、潜变量维度、算法、每步潜变量摘要和颜色均值、最终哈希。
- `latents.npy`：逐块最终潜变量。
- `atlas_rgb.npy/png`、`density_atlas.npy/png`：统一参数化图集和植被密度图。
- `tiles/Bxxxxx.npy/png`、`density_tiles/Bxxxxx.npy`、`tile_index.json`：每块贴图、参数范围、来源条目、混合比例和文件哈希。
- `views/view_<id>_texture.png`、`view_<id>.png`、对应 `.npy` 与遮挡掩膜：无遮挡重投影、含遮挡合成图、密度和遮挡掩膜。
- `audits/consistency_report.json`、`audits/seam_metrics.jsonl`、`audits/consistency_findings.csv`：逐视角报告、全接缝指标和超差清单。
- `overlays/review_<id>.png`、`review_<id>.legend.json`、`review_<id>.findings.csv`、`review_overview.png`：可视核对视图与完整标注数据。
- `review.html`：离线多视角核对页面。
- `incremental_plan.json`、`incremental_comparison.json`：仅增量运行时的受影响块和逐像素比对清单。
- `manifest.json`：全部文件大小与 SHA-256。

### 业务错误码

| 错误码 | 含义 |
| --- | --- |
| `LT-E1001` | 缺失坡向网格，或坡向维度/数值非法。 |
| `LT-E1002` | 植被条目坐标、矩形足迹或其他位置超出场地范围。 |
| `LT-E1003` | 相机 `K/R/t` 维度不是 `3x3/3x3/3`，或宽高/矩阵非法。 |
| `LT-E1004` | 样本缺少必需字段、字段类型错误或网格/日照/植被参数非法。 |
| `LT-E1005` | 种子、步数、块网格或贴图尺寸非法。 |
| `LT-E1006` | 增量基线无效，或网格变化导致不能按旧块索引拼接。 |
| `LT-E1007` | 回读文件缺失、大小/SHA-256 或 PNG/NPY 像素校验失败。 |
| `LT-E1008` | 重投影矩阵或采样失败。 |
