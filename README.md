# 道路连续带缺损修复复核工作台

本机可反复运行的 Tkinter 桌面工具，用于夜间检测车连续带样本的路面纹理方向估计、缺损各向异性补全、接缝风险定位、按桩号展开拼接和纹理连续性复核。样本由固定种子生成，包含沥青纹理、连续裂缝、修补块、弱纹理区和车灯遮挡真值，不依赖外部站点或真实采集数据。

## 快速开始

环境为 WSL Ubuntu + Python 3，已使用 NumPy、Pillow 和 Tkinter。全新 Ubuntu 可先执行：

```bash
sudo apt-get update
sudo apt-get install -y python3 python3-pip python3-tk
python3 -m pip install -r requirements.txt
```

若当前 Python 运行时缺少 `libtk8.6.so` 且无法交互式 `sudo apt`，可在项目内解包 Tk 运行库：

```bash
bash scripts/setup_tk_vendor.sh
```

`run.py` 会自动将 `.vendor/tkroot` 加入动态库和 Tcl/Tk 数据路径。

启动桌面工作台：

```bash
python3 run.py
```

无显示环境或只生成报告：

```bash
python3 run.py --headless
```

强制重建固定种子样本后生成报告：

```bash
python3 run.py --headless --rebuild-sample
```

运行自动验收：

```bash
python3 -m unittest discover -s tests -v
```

主要输出：

- `outputs/report.json`：完整结构化报告，包含统一帧/桩号索引、参数、修复标记、风险区段、评分、超限清单和真值验收。
- `outputs/report.md`：检测员快速复核摘要。
- `outputs/unfolded_repaired.png`：整段路面展开修复图。
- `outputs/unfolded_repair_overlay.png`：缺损掩码投影与修复标记叠加图。
- `outputs/unfolded_direction.png`、`outputs/unfolded_confidence.png`：展开方向场与置信度图。
- `outputs/frames/`：逐帧修复前/后图、方向场、置信度图、降级掩码、边界带、方向替代记录与 NPZ 数组。
- `outputs/boundary_index.csv`：每个边界带像素的帧号、行列和桩号。
- `outputs/direction_replacements.csv`：逐像素的候选方向、边缘约束方向与置信度。
- `outputs/unfolded_source_index.csv`：每个展开列的唯一源帧、局部列、桩号与重叠候选数。

## 工作台操作

左栏桩号滑杆按轨迹桩号浏览当前帧，主区同时显示：

- 结构张量方向场（修正后），品红像素为被边界结构约束替代方向的像素。
- 结构张量置信度图，红色为缺损边界带。
- 修复前含车灯遮挡原图。
- 各向异性扩散补全结果。

“展开图”页可切换修复后、修复标记、方向场、置信度、接缝风险五个视图，滚轮横向浏览整段。

右栏实时显示当前桩号窗口的纹理连续性评分、修复区域数、复核项和接缝超限段，并列出可双击跳转的桩号位置。

“仅重算当前区段”只重新分析与该桩号窗口相交的帧，再按统一轨迹索引重新拼接和评分。“全量重算”用于报告前统一所有帧参数。“生成结构化报告”会执行固定种子真值验收并更新 `outputs/`。

## 处理流程

1. 统一索引：读取 `road_sample.npz`、`masks.npz`、`trajectory.csv`、`smoothness.csv` 和 `manifest.json`，逐帧建立图像列到桩号的映射；掩码为 0 的像素不进入结构张量支撑区，缺损邻域边界带单独记录。
2. 方向场：在独占有效像素上计算多尺度结构张量，取主特征向量对应纹理梯度轴并转为纹理切向，方向角采用 `[0, π)` 周期。置信度由特征值相干性、纹理能量和有效支撑比例组成；低纹理、单侧遮挡和空支撑像素使用传播方向并按阈值降级标记。
3. 补全：沿修正方向场执行“主方向长、垂直方向窄”的扩散核；缺损边界附近仅在可信暗裂缝边缘触发方向替代，超过边缘容差时将候选方向替换为边界边缘切向，并记录逐像素替代前后的角度。
4. 接缝风险：在补全图像边界带计算法向梯度与两侧局部梯度均值之比，将超限像素聚成桩号区段，输出每段起止桩号、最大跳变比和像素强度跳变。
5. 展开拼接：按轨迹桩号将每帧投影到统一展开列；重叠区以帧中心优先的单源所有权消除同桩号重复；桩号不连续处保留空白列并标记。修复掩码、边界带、接缝风险和源帧位置均同步投影。
6. 连续性评分：每个修复区域与有效环带以双角度置信度加权平均比较方向，输出方向偏差、低置信比例、证据因子和评分。低置信度偏差单列为 `low_confidence_uncertain`，高置信方向反转单列为 `texture_direction_conflict`。
7. 真值验收：以解析裂缝方向、解析遮挡掩码和输入轨迹核对方向中位误差、置信度一致性、边界跳变下降、修复标记桩号 IoU，并对调参后的局部重算与全量重算做逐数组 SHA-256 一致性检查。

## 固定种子样本

- 种子：`20261203`
- 展开带：`160 × 1600` 像素，`32 px/m`，桩号 `0.000 - 49.969 m`
- 帧：7 帧，帧宽 256 像素，帧间重叠 32 像素
- 病害与遮挡：弯曲纵向裂缝、旋转纹理修补块、弱纹理区、椭圆灯影与竖向暗带
- 真值文件：`gt_orientation`、`gt_confidence`、`gt_patch`、`gt_crack`、`gt_channel`、`occlusion_mask`

## 当前验收结果

固定种子默认参数下：

- 有效可靠区方向中位误差：`3.506°`
- 裂缝贯穿缺损区方向中位误差：`3.534°`
- 缺损边界平均跳变下降：`93.8%`
- 修复掩码桩号投影 IoU：`1.000000`
- 最大桩号映射误差：`0.000 m`
- 重叠列去重：重叠候选列全部只保留一个源帧
- 调参后局部重算与全量重算：`corrected_direction / repaired / seam_ratio / direction_replaced` 哈希完全一致
- 综合真值验收：通过

## 代码结构

```text
run.py                         命令行与无显示回退入口
road_inspection/sample.py      固定种子样本与真值生成
road_inspection/io.py          样本、轨迹、平整度、掩码统一读取
road_inspection/direction.py   结构张量方向场与置信度降级
road_inspection/completion.py  边界约束与各向异性扩散
road_inspection/seams.py       边界跳变检测与风险区段聚合
road_inspection/stitching.py   桩号展开、重叠去重、修复标记
road_inspection/scoring.py     纹理连续性评分与超限分类
road_inspection/pipeline.py    全量/局部重算引擎
road_inspection/validation.py  解析真值与重算一致性验收
road_inspection/report.py      PNG/CSV/NPZ/JSON/Markdown 报告
road_inspection/gui.py         Tkinter 桌面工作台
tests/test_acceptance.py       端到端验收测试
```

所有结果可由固定种子重复生成；报告中的桩号来自 `trajectory.csv`，展开图中的每个列都能通过 `unfolded_source_index.csv` 追溯回源帧与局部列。
