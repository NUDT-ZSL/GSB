细胞增殖实验的研究员按批次处理培养皿显微时序图像，逐帧独立分割得到的细胞数忽高忽低：贴壁细胞彼此粘连，悬浮细胞进出视野频繁，某帧计数突然下降分不清是真实消失还是被邻细胞遮挡后误并。研究员手头有明场与荧光两路通道的连续帧、培养条件与细胞密度梯度记录，希望组件先把每帧粘连细胞分成带置信度的实例掩码，再把相邻帧里同一个细胞串成轨迹，把进入视野、离开视野和分裂单独列为事件，并对遮挡后重新出现的细胞依据历史位置与外观作出恢复判定。缺少生成器与持久化回看时，轨迹编号每次不同，研究员无法确认某个分裂事件是否真实。

任务环境与准备：
安装 Python 3 与 NumPy、Pillow 两个第三方包，用于数组运算与图像读写。
在空白工作区建立项目，按固定种子运行生成器产生本地显微时序样本，无需任何真实显微设备或外部数据。
使用 Python 标准库 sqlite3 建立本地数据库文件存放掩码与轨迹记录，无需外部数据库服务。

业务要求：
1. 提供确定性显微时序图像生成器：按固定种子在指定尺寸与位深上合成明场与荧光两路通道，放置带椭圆的贴壁细胞核、带胞质的悬浮细胞以及已知时刻发生分裂、进入视野、离开视野与遮挡后重现的事件，并输出每个细胞的像素真值掩码、质心、所属轨迹编号与事件类型，同一参数下逐像素可复现。
2. 对每一帧分别用背景估计、阈值分割与基于距离变换的分水岭分离粘连细胞，按面积、荧光强度与圆度把实例划为贴壁或悬浮类别，为每个实例输出掩码、类别、置信度与分割依据，掩码仅可落在本帧图像范围内。
3. 在相邻两帧之间以分割掩码交并比、质心位移和面积变化构成匹配代价，用贪心匹配把下一帧实例接到已有轨迹编号上，代价超过阈值时保持未匹配并进入事件判定，且为每条匹配输出该帧的交并比、位移与代价数值。
4. 对未匹配实例结合上下帧位置与类别判定为进入视野、离开视野或分裂事件，分裂需满足母细胞一帧对应两个子实例且子实例与母实例掩码重叠面积之和占母掩码较大比例，输出事件清单、关键帧与支撑像素证据。
5. 对在遮挡或短暂丢失后重现的实例，若其位置落在历史轨迹的预测邻域且外观描述符距离低于阈值，则续用原轨迹编号并记录恢复依据；否则声明新轨迹并记录未续接原因，不得把两条已有轨迹合并。
6. 为每条轨迹汇总存活帧数、分裂次数、平均位移与遮挡次数，并输出可直接用于增殖与迁移统计的轨迹摘要，摘要中的计数须与事件清单逐项对账一致。
7. 把逐帧实例掩码与轨迹记录写入 SQLite，按批次版本号、轨迹编号与帧号组织查询，使研究员能按版本回看某个轨迹在每帧的掩码变化与事件判定依据，不得返回被后续版本覆盖的旧记录。
8. 提供掩码与轨迹一致性核对清单：检查同一轨迹各帧掩码是否落在合理位移范围内、单帧实例是否被多条轨迹占用，列出可疑条目与对应帧、轨迹编号和建议复核动作。

验收：
以生成器内嵌的已知分裂与进出视野事件核对轨迹与事件清单的覆盖和误报，并按批次版本回看掩码序列确认同轨迹对应同一细胞。

## 实现与运行说明

本仓库在上述任务之外提供了一个可直接运行的 Python 包 `cellflow`，使用 NumPy/Pillow 处理数组与图像，使用标准库 `sqlite3` 持久化，不依赖外部显微数据、数据库服务或 scipy/OpenCV。

**环境准备**

```bash
python3 --version
python3 -m pip install -r requirements.txt
```

已在 Python 3.14.4、NumPy 2.5.5、Pillow 13.0.0 环境验证；代码也使用标准库 `unittest` 覆盖关键路径。

**一键复现**

```bash
bash scripts/run_tests.sh
python3 -m cellflow.cli verify-determinism
python3 -m cellflow.cli run-all --batch-version demo-v1
```

默认样本为固定种子 `20261207`、`400×260`、24 帧、8 位；生成器同时支持 `--width`、`--height`、`--frames`、`--seed` 和 `--bit-depth 16`。两次同参数生成的明场、荧光与真值掩码逐数组一致。

**主要模块**

- `cellflow/generator.py`：确定性双通道路径生成器、脚本化轨迹、已知事件、像素真值掩码、质心和培养条件记录。
- `cellflow/segmentation.py`：背景高斯估计、明场暗对比/荧光亮对比融合、Otsu 阈值、形态学清理、Chamfer 距离变换、距离峰标记和洪水分水岭。
- `cellflow/features.py`：面积、周长圆度、通道对比度和外观描述符，以及贴壁/悬浮规则分类和置信度。
- `cellflow/tracking.py`：IoU、质心位移、面积变化代价，贪心匹配，跨帧丢失后的预测邻域与外观恢复。
- `cellflow/reconciliation.py`：分裂分组校正，避免母细胞被贪心接到一个子体后延续，确保母轨迹在分裂前终止并生成两个子轨迹。
- `cellflow/events.py`：进入、离开、分裂和遮挡恢复事件；分裂包含重叠面积、比例、RLE 像素证据和关键帧。
- `cellflow/checks.py`：位移异常、实例多轨迹占用、掩码越界、端点未解释、计数对账和跨轨迹掩码重叠检查。
- `cellflow/acceptance.py`：预测轨迹与生成器真值的一对一映射、事件覆盖/误报核对和逐帧掩码回放确认。
- `cellflow/storage.py`：SQLite 版本化表结构、掩码 PNG BLOB、匹配数值、事件证据、核对清单和按版本/轨迹/帧查询。
- `cellflow/visualization.py`：帧叠加图和按轨迹导出的掩码/叠加回放。

**产物位置**

- 数据库：`data/cell_tracking.sqlite3`
- 原始合成通道与真值：`data/samples/demo-v1/`
- 报告与表格：`outputs/runs/demo-v1/acceptance_report.json`、`events.json`、`events.csv`、`track_summaries.json`、`track_summaries.csv`、`consistency_checklist.json`、`consistency_checklist.csv`、`instances.json`
- 帧叠加图：`outputs/runs/demo-v1/overlays/`
- 关键轨迹回放：`outputs/runs/demo-v1/track_replay/T001`、`T005`、`T007`、`T008`、`T009`、`T010`、`T011`、`T012`

**查询示例**

```bash
python3 -m cellflow.cli list-batches
python3 -m cellflow.cli query-events --batch-version demo-v1
python3 -m cellflow.cli query-events --batch-version demo-v1 --event-type division
python3 -m cellflow.cli checklist --batch-version demo-v1
python3 -m cellflow.cli query-track --batch-version demo-v1 --track-id T007 \
  --export-dir outputs/runs/demo-v1/track_replay/T007
```

SQLite 中所有业务表都以 `batch_version` 隔离；`demo-v1` 已存在时再次写入同名版本会抛出 `BatchExistsError`，不会更新或覆盖旧批次。需要重新运行时使用新的 `--batch-version`，或使用新的 `--db` 路径。

**本次验收结果**

正式 `demo-v1` 批次得到 12 条轨迹、228 个逐帧实例掩码、6 个事件：

- `EV-001`：第 4 帧 `T009` 从左边界进入，对应真值 `GT-SUSP-ENTER-1`。
- `EV-002`：第 7 帧 `T010` 从下边界进入，对应真值 `GT-SUSP-ENTER-2`。
- `EV-003`：第 8 帧母轨迹 `T005` 分裂为 `T011`、`T012`，子体与母掩码重叠比例合计 `0.6264`。
- `EV-004`：`T007` 在第 10–11 帧被邻细胞遮挡，第 12 帧按预测位置和外观描述符恢复原编号；位置误差 `8.94 px`，描述符距离 `0.1054`。
- `EV-005`：`T008` 第 14 帧从右下边界离开。
- `EV-006`：`T001` 第 17 帧从左上边界离开。

`outputs/runs/demo-v1/acceptance_report.json` 的结果为 `passed=true`：6/6 已知事件命中、0 漏报、0 误报、12/12 轨迹一对一映射、12/12 掩码序列通过同细胞回放确认。一致性清单仅含 1 条 `info` 级遮挡恢复复核提示，无 critical/warning；轨迹摘要的分裂次数、遮挡次数与事件清单逐项对账一致。
