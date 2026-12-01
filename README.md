移动测绘技术员在整理同一测区的点云地物与多帧相机观测时，需要先为每个地物与每帧观测建立候选匹配，并记录每条候选关联的置信度。这些候选关联按观测顺序稀疏散落，各行长度相差悬殊，置信度高低混杂；直接送入位姿求解批量读取时，随机索引访问与无效候选会造成大量浪费。技术员也无法判断哪些地物行的候选被截断、截断后是否还保留着最可信的观测。为此需要在本机构建一个确定性的关联构建与压缩算子组件，把候选关联按地物行重排、做行内TopK选择并生成压缩索引与偏移账本，输出可供批量求解连续访存的关联表。

任务环境与准备：
在 WSL Ubuntu 上准备 Python 3 运行环境，并安装 NumPy 与 PyTorch 用于张量排序、Scatter 写入与压缩存储。
工作目录从空目录开始，按题目要求新建算子组件、合成样本生成器与独立参考核算器的源码文件。
合成测区数据由固定种子生成器产出并写入工作目录下的数据文件，运行前无需外部测绘数据或网络访问。

业务要求：
1. 从点云地物列表、逐帧相机观测记录与定位轨迹构建按地物行组织的候选关联集合，每条关联记录地物编号、观测编号、帧号、置信度与观测时刻，并统计每行候选总数；若某地物无任何候选关联，须保留为空行而非丢弃，缺失的地物或观测引用返回 E_REF 并在诊断中给出引用编号。
2. 对每个地物行按置信度降序执行段内局部排序，并按该行配置的保留上限做TopK选择，输出保留候选集合与丢弃候选集合；置信度相同时按观测编号升序裁决，并把裁决依据写入选择记录，使技术员能核对平局候选的取舍。
3. 由逐行保留数量分段归约出每行起始偏移与前缀和，形成压缩存储的行索引账本；空行与全丢弃行的偏移必须与相邻行连续衔接，不允许出现空洞；偏移总量须等于全部保留候选数，任何不一致返回 E_OFFSET 并定位首个偏离行。
4. 用 Scatter 把选中候选的观测编号、帧号与置信度按行偏移写入压缩行存储，形成连续布局的关联表；写入后须逐行校验行内置信度保持降序、偏移区间不越界且不重叠，并输出异常行清单与首个冲突位置。
5. 核对压缩索引偏移与行分段的单调一致性，检测相邻行偏移非递增、行内索引越界或空洞等异常，输出异常行清单、异常类型与对应地物编号，使技术员能区分截断与布局错误两类问题。
6. 汇总行长度分布（最小值、最大值、分位数）、被截断行数与总丢弃候选数，并统计压缩存储相对原始散落布局的访存连续性指标，供技术员判断每行保留上限配置是否合适。
7. 实现固定种子的合成测区候选关联生成器，按种子生成地物、逐帧观测与置信度，并保证同一配置多次运行产出一致；生成器须同时输出可复算的内容指纹，使技术员在异地重跑时能确认输入未被意外改变。
8. 实现独立于 Scatter 写入路径的逐行参考核算器，按相同规则重新计算每行TopK与前缀和，并与压缩关联表逐行比对；比对不一致时输出首个差异行、字段名与两侧取值，供技术员在送入位姿求解前完成交叉验证。

验收：
以独立参考核算的逐行TopK与偏移为真值，核对压缩索引写入位置与行内降序，并用空行、全丢弃行及行长度悬殊样本检查偏移衔接与越界。

---

## 交付实现：确定性关联构建与压缩算子组件

以上述题目为需求，工作目录中新建了完整的 Python 组件（本机已验证环境：WSL2 Ubuntu 26.04、Python 3.14.4、NumPy 2.5.5、PyTorch 2.15.0+CPU）。全部数据由固定种子生成器本地产出，运行不依赖外部测绘数据或网络。

### 源码结构
- `assoc_compress/generator.py`：固定种子合成测区生成器（点云地物、定位轨迹/帧时刻/位姿、逐帧相机观测、按观测顺序散落的候选关联与置信度），并输出对配置与全部数组做 SHA-256 的可复算内容指纹。
- `assoc_compress/builder.py`：从地物/观测/轨迹构建按地物行组织的关联，补全帧号与观测时刻，统计每行候选数；缺失地物/观测/帧引用返回 `E_REF` 并在诊断 `details` 中给出全部引用编号；无候选地物保留为空行。
- `assoc_compress/operator.py`：PyTorch 三次稳定排序实现行内“置信度降序、同置信度观测编号升序”，按行配置 TopK；前缀归约生成 `offsets` 偏移账本（不一致返回 `E_OFFSET` 并定位首个偏离行）；用 `scatter_` 把观测编号/帧号/置信度/时刻/源位置按行偏移写入连续压缩表；写入后逐行校验降序、平局次序、区间越界/重叠与引用范围，并输出异常行清单和首个冲突位置；`check_ledger_monotonic` 单独检测 `offset_regression`、`offset_hole`、`interval_overlap`、`index_out_of_bounds`。
- `assoc_compress/reference.py`：独立参考核算器，仅用标准库与 NumPy 且直接读取落盘文件，以独立 Python 排序/前缀和重算每行 TopK 与偏移，再与压缩 NPZ 逐行逐字段比对；不一致时输出首个差异行、字段名与两侧取值。
- `assoc_compress/metrics.py`：行长度 min/max/分位数、截断行/空行/全丢弃行/总丢弃统计，以及原始散落布局 vs 压缩连续布局的连续段数、相邻顺序访问对比例、跨度密度等访存连续性指标。
- `assoc_compress/report.py`、`assoc_compress/pipeline.py`、`assoc_compress/cli.py`：CSV/JSON/NPZ 产物落盘、结构化报告与端到端编排、命令行入口。
- `tests/test_acceptance.py`：82 项断言式验收检查（可直接运行，也可被 pytest 收集为 7 个场景），覆盖空行、全丢弃行、25:0 悬殊行长、平局截断边界、`E_REF`、`E_OFFSET`、布局冲突检出、参考差异定位、种子确定性/指纹篡改检测、端到端文件核对与 8 组随机性质样本。
- `setup_env.sh`、`requirements.txt`：WSL Ubuntu 环境准备脚本与依赖清单。

### 运行方式
```bash
python3 run_pipeline.py                         # 默认种子 20261202，产出 data/ 与 outputs/
python3 -m assoc_compress --seed 7              # 等价模块入口
python3 run_pipeline.py --n-features 12 --n-frames 6 --n-obs-per-frame 6 13
python3 tests/test_acceptance.py               # 独立验收（82 项检查）
python3 -m pytest tests/test_acceptance.py -q   # pytest 方式（7 场景）
bash setup_env.sh                               # 可选：创建 .venv 并安装 NumPy / CPU 版 PyTorch
```

### 数据与产物
- `data/survey_data.npz`：地物、轨迹帧、观测、候选关联与每行 TopK 配置数组。
- `data/generator_config.json`、`data/fingerprint.json`：生成配置与内容指纹（含逐数组 SHA-256）；`verify_data_dir()` 可异地复算比对。
- `outputs/compressed_assoc.npz`：连续压缩关联表，列 `row/fid/oid/frame/conf/time/source_pos`；行 `r` 的区间为 `offsets[r]:offsets[r+1]`。
- `outputs/offset_ledger.npz` 与 `outputs/row_ledger.csv`：偏移账本与逐行账本（候选数/保留数/丢弃数/起止偏移/是否截断/平局组数）。
- `outputs/kept_associations.csv`、`outputs/dropped_candidates.csv`、`outputs/selection_records.csv`：保留集合、丢弃集合与全量选择记录（含 `rank_in_row`、`keep_cap`、`selection`、`tie_basis`）。
- `outputs/tie_decisions.json`：每个等置信度组的平局裁决记录（置信度、平局观测编号、裁决后顺序、规则）。
- `outputs/reference_check.json`、`outputs/continuity_metrics.json`、`outputs/row_length_distribution.json`、`outputs/build_report.json`：交叉验证、连续性与分布指标、总报告。

### 默认样本结果（种子 20261202，可复现）
- 48 个地物行、24 帧、232 条观测、532 条原始候选；保留 112 条、丢弃 420 条；截断行 41、空行 3（FEAT-0003/0017/0041）、全丢弃行 2（FEAT-0008/0029，`keep_k=0`）。
- 行候选长度 min=0、p50=7、p90=11、max=120（密集行 FEAT-0001=120、FEAT-0022=119）。
- 偏移账本 `offsets` 总长 112，零长度行与相邻偏移相等衔接，无空洞；布局校验 0 异常；独立参考核对 48 行/112 记录全部一致。
- 访存连续性：行内相邻访问位置连续对比例由散落布局的 0.053 提升到压缩布局的 1.000；加权跨度密度由 0.032 提升到 1.0；重复运行（含换目录）全部数组与指纹逐位一致。

### 错误码契约
- `E_REF`：候选引用了不存在的地物/观测/帧，诊断给出缺失编号列表，不产出压缩表。
- `E_OFFSET`：偏移长度/首偏移/前缀和/段长/总量不一致，诊断给出 `first_row` 与期望值、实际值。
- `E_LAYOUT`：压缩表存在降序破坏、平局次序错误、越界、重叠、倒退或空洞，报告异常行清单、类型与地物编号及首个冲突位置。
- `E_REFERENCE`：独立参考与压缩表不一致，`reference_check.first_mismatch` 给出首个差异行、`feature_id`、字段名与两侧取值。
