理赔资料员要把一批理赔单证文本化样本整理成可用的训练数据。样本来自医疗发票、事故证明、现场照片说明与流程记录，已经转成字段文本特征并打上事件类型标签。实际核查发现，同一张医疗发票被多次转录进样本集，事故证明的描述也大段重复，常见单证类型的样本数量远超稀有事件类型，若直接送入量化感知训练，模型会严重偏向常见单证。资料员需要在本地离线完成一次样本体检：把近重复的单证归成重复组，按事件稀有度和重复频次给每个样本定权重，产出去重后的样本索引、权重表和前后分布对比，并留下一份可复现的加权采样方案供训练侧直接使用。

任务环境与准备：
准备 Python 运行环境，并安装 NumPy 用于向量范数与余弦相似度计算。
在本地工作目录创建项目，样本清单与采样配置以 JSON 文件形式放在仓库内，由程序入口读取。
服务只监听 127.0.0.1 回环端口，不依赖任何外部数据库、账号或线上资源。

业务要求：
1. 读取理赔样本清单，其中每条样本含样本编号、字段文本特征向量、事件类型标签与来源单证编号，校验向量维度与标签合法性后，用余弦相似度计算两两相似度，并按可配置阈值把样本划分为重复组与独立样本；同一来源单证编号的样本必须始终落在同一组。
2. 对每个重复组统计组内样本数、涉及来源单证数并按来源分布排序，确定组内代表样本（特征范数最接近组中心的样本）与冗余样本；代表样本的选取在相似度并列时按样本编号升序裁定，保证重复执行结果一致。
3. 统计各事件类型的样本数与占比，据此给出事件稀有度系数，与重复频次一起为每个样本计算训练权重，并要求每个重复组的总权重不超过同事件类型独立稀有样本权重上限，超出时按组内样本数比例回缩。
4. 把权重归一化为总和为 1 的分布，并生成固定长度的加权采样方案：给定采样种子与期望批数，按权重抽取批内样本编号，输出每批清单与抽样频次；同一组输入与种子必须产出逐字节一致的方案。
5. 输出去重后样本索引表，每个保留样本一行，记录样本编号、事件类型、是否为代表样本、所属重复组编号与权重，冗余样本必须显式列为被剔除并给出其代表样本编号，供资料员逐条复核。
6. 生成去重前后对比报告，按事件类型给出样本数量、权重总量与有效样本占比的变化，标出权重提升最显著的稀有事件类型与被压缩最多的常见单证类型，用整数计数与保留六位小数的权重呈现。
7. 对非法输入给出业务错误码分离处理：向量维度不一致返回 E_DIM，事件类型为空返回 E_LABEL，相似度阈值越界返回 E_THRESH，种子缺失返回 E_SEED，坏样本跳过时需在结果中记录被跳过样本编号与原因，而不是中断整批处理。
8. 提供本地服务接口，接收样本清单路径与采样配置，返回重复组清单、去重索引、权重表、对比报告与采样方案，并支持同一请求重复提交返回一致结果以便训练侧追溯。

验收：
用人工构造含重复组与稀有事件的单证样本集跑通接口，核对重复组划分、权重上限约束、剔除清单与种子一致采样结果是否符合预期。

---

# 实现说明：理赔单证样本体检与加权采样流水线

本仓库在上述任务要求下交付了一个**纯本地、离线、确定性**的 Python 流水线：对理赔单证文本特征样本做近重复归组、事件稀有度加权、组权重上限回缩、种子可复现加权采样，并提供 CLI 与仅监听 `127.0.0.1` 的 HTTP 服务。核心计算仅依赖 NumPy，HTTP/CSV/JSON/测试均使用标准库。

## 目录结构

- `claim_pipeline/`：流水线包
  - `validation.py`：清单/配置校验、坏样本清洗（错误码与跳过记录）
  - `similarity.py`：NumPy 余弦相似度矩阵与 L2 范数
  - `grouping.py`：并查集阈值连通分量 + 同源单证强制同组 + 代表样本裁定
  - `weights.py`：事件稀有度系数、重复频次因子、组上限回缩与归一化
  - `sampling.py`：固定种子加权抽样（`random.Random` + 累积分布二分）
  - `report.py`：去重前后对比报告与 Markdown 渲染
  - `pipeline.py`：编排与全部产物导出
  - `server.py`：回环 HTTP 服务（`POST /api/v1/analyze`，请求体哈希幂等缓存）
  - `cli.py` / `__main__.py` / 根目录 `main.py`：程序入口
- `data/`：仓库内 JSON 输入
  - `samples_claims.json`：人工构造验收样本集（41 条，9 个重复组 + 1 个独立样本）
  - `samples_with_bad_rows.json`：含空标签/维度不一致/非法向量/缺编号的坏样本集
  - `sampling_config.json`：正式采样配置（阈值 0.88、种子 20261202、10 批 × 12）
  - `config_bad_threshold.json`、`config_missing_seed.json`：错误码演示配置
- `scripts/make_demo_data.py`：确定性生成上述样本集（固定随机种子）
- `scripts/run_demo.sh`：一键全流程（环境检查→造数→CLI→单测→33 项验收→真实服务冒烟）
- `scripts/acceptance_check.py`：题面验收清单（33 项断言，含 HTTP 与 CLI 逐字节复现）
- `scripts/live_check.py` / `scripts/http_smoke.py` / `scripts/start_server.sh`：服务冒烟与启动
- `tests/test_pipeline.py`：11 个 unittest（pytest 亦可直接运行）
- `output/`：已生成的全部产物（可随时由命令重建）

## 环境准备

```bash
bash scripts/setup_env.sh          # 检测/安装 NumPy；CREATE_VENV=1 可创建 .venv
# 或直接：pip install -r requirements.txt
python3 -c "import numpy; print(numpy.__version__)"
```

当前环境已验证：Python 3.14.4 + NumPy 2.5.5；测试同时通过 `python3 -m unittest discover -s tests` 与 `python3 -m pytest tests/ -q`。

## 快速使用

```bash
# 1) 最简单：根入口读取 data/ 下默认清单与配置，产物写入 output/
python3 main.py

# 2) CLI 显式指定输入与输出目录
python3 -m claim_pipeline.cli run \
  --manifest data/samples_claims.json \
  --config   data/sampling_config.json \
  --outdir   output

# 3) 启动本地服务（仅 127.0.0.1；端口被占用时可用 PORT=xxxx）
bash scripts/start_server.sh                # 默认 127.0.0.1:8765
# 或 python3 -m claim_pipeline.server --host 127.0.0.1 --port 8765

# 4) 一键验收（推荐）
bash scripts/run_demo.sh
python3 scripts/acceptance_check.py         # 仅跑 33 项验收断言
python3 scripts/live_check.py               # 拉起真实服务子进程做 HTTP 冒烟
```

## 输入契约

样本清单 JSON（`{"samples": [...]}` 或裸数组），每条样本：

```json
{
  "sample_id": "S001",
  "vector": [0.12, 0.34],
  "event_type": "medical_invoice",
  "source_doc_id": "INV-001"
}
```

清单/配置可选 `vector_dim` 声明维度基准；未声明时取可解析向量长度的众数。采样配置字段：

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| `similarity_threshold` | 0.88 | 余弦相似度阈值，必须在 `[0,1]`，越界 `E_THRESH` |
| `seed` | 必填 | 采样种子，整数或非空字符串；缺失/空 → `E_SEED`（字符串经 SHA-256 派生整数种子） |
| `num_batches` | 10 | 期望批数（≥1 整数） |
| `batch_size` | 12 | 每批样本数（≥1 整数，有放回加权抽取） |
| `rarity_power` | 1.0 | 稀有度系数指数（≥0） |
| `duplicate_decay` | 0.5 | 重复频次衰减指数，因子 `g^(-decay)`，取值 `[0,1]` |
| `vector_dim` | 无 | 可选，强制向量维度基准 |

## 业务规则与算法

1. **校验与清洗**：配置级错误直接返回业务码；样本级坏数据跳过并写入 `skipped_samples`（含 `sample_id`、`source_index`、`reason_code`、`reason`），不中断整批。
2. **分组**：计算两两余弦相似度；`sim ≥ threshold` 连边；同一 `source_doc_id` 无条件并查集合并（业务硬约束，即使相似度低于阈值，组内 `forced_by_source=true` 可追溯）；连通分量即组。组号 `G001…` 按组内最小 `sample_id` 升序分配。
3. **代表样本**：组中心为成员向量均值；取 `‖v_i − center‖₂` 最小者；距离按 `1e-12` 量化并列时，依次按“与中心余弦更高”“`sample_id` 字典序升序”裁定，保证重复执行一致。
4. **权重模型**（全过程在 `weight_table` 留痕）：
   - 事件稀有度系数 `R_e = (N / n_e) ^ rarity_power`（常见单证接近 1，稀有事件显著放大）；
   - 组大小 `g` 的重复频次因子 `D(g) = g^(-duplicate_decay)`；单样本原始权重 `w_raw = R_e · D(g)`；
   - 同事件独立样本权重上限 `cap_e = R_e`（即 `g=1` 时的权重）；组原始总权重 `S_g > cap_e` 时按比例回缩 `w_cap = w_raw · cap_e / S_g`。组内原始权重相等时，回缩后每样本恰为 `cap_e/g`，即按组内样本数均等回缩；
   - 去重索引中代表样本承载**整组回缩后总权重** `training_weight`，再归一化得 `sampling_weight`（总和精确为 1）。
5. **采样方案**：以规范化种子构造 `random.Random`，对去重索引权重做累积分布 + 二分抽取；输出每批 `sample_ids`、`sampling_frequency`（整数频次）、期望/经验概率与 `plan_sha256`。相同输入与种子产出逐字节一致的 `sampling_plan.json` / `result.json`（已由两次 CLI 运行 `cmp` 验证）。
6. **对比报告**：按事件给出前后样本数、有效保留比、前后权重总量（六位小数）、权重份额及变化；亮点规则为“样本数最少三分之一候选中份额提升最大的稀有事件”与“样本数最多三分之一候选中权重绝对压缩量最大的常见单证”。

## 错误码

| 错误码 | 触发条件 | 处理方式 |
| --- | --- | --- |
| `E_DIM` | 向量维度不一致 / 向量缺失或含非数值、NaN | 该样本记入 `skipped_samples`；全部不可用时作为业务错误返回 |
| `E_LABEL` | `event_type` 为空/空白 | 同上 |
| `E_THRESH` | `similarity_threshold` 非数值或超出 `[0,1]` | 请求级错误，CLI 退出码 2，HTTP 400 |
| `E_SEED` | `seed` 缺失、为 null/空串/布尔/非法类型 | 请求级错误，CLI 退出码 2，HTTP 400 |
| `E_BAD_JSON` / `E_MANIFEST_NOT_FOUND` / `E_CONFIG_NOT_FOUND` / `E_BAD_REQUEST` / `E_INTERNAL` | 报文或文件层问题 | 统一 `{"ok":false,"error_code":...,"message":...}` |

## HTTP 接口

服务仅绑定回环地址（`create_server` 拒绝非 loopback host）。

- `GET /healthz` → `{"ok": true, "service": "claim-dedup-pipeline", ...}`
- `POST /api/v1/analyze`，请求体三选一：

```bash
curl -s --noproxy '*' -X POST http://127.0.0.1:8765/api/v1/analyze \
  -H 'Content-Type: application/json' \
  -d '{"manifest_path":"data/samples_claims.json","config_path":"data/sampling_config.json"}'
```

也支持 `{"manifest_path": "...", "config": { ...内联配置... }}` 与 `{"manifest": { ...内联清单... }, "config": {...}}`。相对路径依次相对当前工作目录与项目根解析。

响应 `data` 即完整结果，关键字段：`summary`、`skipped_samples`、`duplicate_groups`（含组统计、来源分布、代表与成员度量、`weight_summary`）、`all_groups`、`independent_samples`、`dedup_index`、`removed_samples`（每条冗余给出 `representative_id`）、`weight_table`、`group_weight_summaries`、`comparison_report`、`sampling_plan`。

**幂等追溯**：服务以请求体 SHA-256 为键缓存首次响应字节；同一请求重复提交返回完全相同的响应体，并带 `X-Request-Hash` 与 `X-Idempotent-Replay: true` 头。流水线本身无时间戳/随机外部状态，因此即使不走缓存，相同输入也得到相同结果。

## 产物清单（`output/`）

- `result.json`：完整结果信封；`duplicate_groups.json` / `all_groups.json`：重复组与全部组
- `dedup_index.csv` / `.json`：去重索引（每行一个保留样本：编号、事件、是否代表、组号、组规模、来源数、权重、归一化采样权重）
- `removed_samples.csv` / `.json`：被剔除冗余样本及代表编号，供逐条复核
- `weight_table.csv` / `.json`：每个原始样本的稀有度、重复因子、原始/上限/回缩权重
- `comparison_report.json` / `comparison_report.md`：前后分布对比与亮点（权重六位小数）
- `sampling_plan.json` / `sampling_batches.csv` / `sampling_frequency.csv`：可直接供训练侧使用的批次清单与频次
- `skipped_samples.json`：坏样本跳过记录；`acceptance_report.txt`：33 项验收记录

## 验收结果（本仓库人工构造集）

`data/samples_claims.json` 含 41 条样本：6 张医疗发票各 4 条转录（6 个大小 4 的重复组）、3 份事故证明共享模板共 12 条（1 个含 3 来源的大组）、2 条现场照片说明成组 + 1 条独立、2 条流程记录完全副本成组。验收脚本核对结果：**33/33 通过，11 个单测全部通过**；关键结论：

- 划分：9 个重复组 + 1 个独立样本，保留 10、剔除 31；同源 12 个单证编号全部同组；
- 代表：完全副本并列组按编号升序，发票组代表为 `S001/S005/S009/S013/S017/S021`，流程组为 `S040`；
- 上限：所有组回缩后总权重 ≤ 同事件 `R_e`，多样本组贴紧上限（回缩因子 0.5 / 1/√12 等）；
- 采样：权重和为 1，10 批 × 12 抽共 120 次，频次自洽；两次运行 `sampling_plan.json`/`result.json` 逐字节一致，`plan_sha256=5f5f42222f87df2c…`；
- 报告亮点：权重提升最显著稀有事件 `scene_photo_caption`（份额 +0.094637），被压缩最多常见单证 `medical_invoice`（压缩量 10.250000）；
- 服务：真实子进程冒烟通过，重复 POST 响应字节一致且命中幂等回放，`E_THRESH`/`E_SEED` 返回 HTTP 400，坏样本清单跳过 4 条不中断。
