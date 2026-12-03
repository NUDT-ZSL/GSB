签署合规审核员面对一批只有整页"含印章/含签署栏"弱标注的合同扫描件，需要在没有框级标注的条件下自动框出印章区域与签署栏区域，并与合同模板版面比对，提示缺失签署、印章越界或盖章位置错误。合成页面按固定种子生成，含印章色块、签署栏线框、正文文字干扰与位置偏移，并保留已知区域真值仅用于校验。审核员还需要在新增单页到达时只重算该页并核对与整批重算结果一致。

任务环境与准备：
准备 Python 运行环境，并安装 NumPy 与 Pillow 用于样本生成、嵌入计算与图像读写。

业务要求：
1. 按固定种子生成签署文档页面图像与页级弱标签：每页为固定分辨率灰度图，含正文文字行干扰、签署栏横线与印章圆块，印章存在随机位置偏移与贴边越界，签署栏可能缺失；同时记录印章与签署栏的已知区域真值、页面边距与印章尺寸先验，生成结果须可复现且真值与图像一致。图像或标签损坏时返回 E_DECODE，字段缺失返回 E_SCHEMA 并指出页面标识与字段路径。
2. 将每页图像切成固定网格分块，对每块提取梯度方向直方图与灰度统计组成的视觉嵌入向量，按多示例学习把块嵌入聚合为页级包表示，用页级弱标签训练印章与签署栏两个二分类判别器，输出每页两类是否存在的判定概率。训练中印章正负页比例失衡时需对损失加权，使两类页级判定都能被区分。
3. 由训练好的判别器对每块嵌入反传梯度，得到印章类与签署栏类的类激活热图，在热图上采用高低双阈值分割，把高于高阈值的种子块与介于两阈值间的相邻块合并为连通域，输出候选区域集合及其激活峰值。阈值须可配置，且不同类的热图分别处理，不得因一类热图阈值过激而把另一类的候选吞掉。
4. 用印章尺寸先验、长宽比范围与页面边距约束对候选区域打分，分数融合激活峰值、区域面积与先验吻合度，按分数排序并对重叠候选做跨阈值去重，保留同一印章或签署栏的最佳候选，输出候选框、类别与置信度。被去重丢弃的候选需记录被哪个保留候选吸收，便于复核。
5. 把选定候选框与合同模板版面中签署栏与印章位的参考坐标比对，按容差判定缺失签署、印章越界、盖章位置偏移，生成每页异常提示清单，每条提示关联对应候选框或标注缺失，供审核员逐条复核。
6. 对同一页面同时给出印章候选与签署栏候选时，依据候选的长宽比、面积与边缘密度区分二者，避免签署栏文字区域被误判为印章或印章圆块被判为签署栏，输出两类候选互斥且各带来源依据的标注。若两类候选显著重叠则标记为冲突待人工确认。
7. 新增页面到达时仅对该页重算嵌入、热图与候选框，更新结果并核对增量候选框集合与整批重算结果逐框一致，不一致时定位到具体页面与候选框差异。
8. 将每页判定、候选框与异常清单持久化，支持按批次回读并复现当时候选排序与复核状态；回读时若先验配置或模板版本已变更，须标出哪些旧记录依据旧配置，避免把旧判定当作当前依据。

验收：
合成页面的印章与签署栏候选须覆盖已知真值区域并达成交并比要求，越界与压字样本的异常提示正确，增量候选与整批重算逐框一致。

---

## 实现与运行说明（`contract_review/` 包）

上述需求已实现为纯 NumPy + Pillow 的 Python 包，无其他重依赖（见 `requirements.txt`）。

一键端到端验收（固定种子生成 → 训练两个 MIL 判别器 → 整批处理与持久化 → 新增单页增量 → 与整批重算逐框核对 → 真值 IoU / 场景异常 / 错误码 / 配置漂移 / 复核状态校验）：

```bash
python3 -m pip install -r requirements.txt
python3 run_acceptance.py output/contract_review
# 等价入口：
python3 -m contract_review.cli acceptance --work output/contract_review
```

机器可读报告写入 `output/contract_review/acceptance_report.json`，全部检查通过时进程退出码为 0。默认种子 `20261204`、64 训练页 / 36 批处理页 / 1 新增页的实测结果：

- 印章真值 34/34 被候选覆盖（IoU≥0.5），平均 IoU `0.917`，最小 `0.885`；
- 签署栏真值 32/32 覆盖，平均 IoU `0.966`，最小 `0.966`；
- 正常 / 偏移 / 越界 / 压字 / 缺失签署 / 缺失印章六类场景的异常提示判定准确率 `1.0`；
- 新增页仅触发 1 次单页重算，37 页增量结果与整批重算候选框集合逐框一致（差异为空）；
- `E_DECODE`（损坏图像/标签 JSON）与 `E_SCHEMA`（字段缺失，带 `page_id` 与字段路径）用例全部按码返回；
- 配置或模板版本变更后，回读批次会把旧记录标记为 `stale` 并给出原因；复核状态与候选排序可持久化回读。

分步命令：

```bash
python3 -m contract_review.cli generate --out data/contract_review --seed 20261204
python3 -m contract_review.cli train   --data data/contract_review --model output/model.npz
python3 -m contract_review.cli run-batch --data data/contract_review --split batch \
    --batch-id B1 --model output/model.npz --store output/store
python3 -m contract_review.cli incremental --data data/contract_review --batch-id B1 \
    --model output/model.npz --store output/store \
    --page-dir data/contract_review/incoming/pages/P-INCOMING-000
python3 -m contract_review.cli verify --data data/contract_review --split batch \
    --batch-id B1 --model output/model.npz --store output/store \
    --extra-page-dir data/contract_review/incoming/pages/P-INCOMING-000
python3 -m contract_review.cli read-batch --store output/store --batch-id B1 --summary-only
python3 -m contract_review.cli validate --page-dir data/contract_review/batch/pages/P-BATCH-000
python3 -m pytest tests/ -q
```

模块与需求对应：

- `contract_review/synthetic.py`：固定种子灰度页面生成（正文行干扰、签署栏线框、印章圆块、随机偏移/贴边越界/压字、签署栏缺失），记录弱标签、真值框、页边距与印章尺寸先验，生成可复现。
- `contract_review/ingest.py`：页面包读取与 schema 校验；损坏产物抛 `E_DECODE`，字段缺失抛 `E_SCHEMA`（含 `page_id` 与 `field_path`）。
- `contract_review/features.py`：32×24 固定网格分块，每块提取 2×2 空间梯度方向直方图（9 方向）+ 灰度统计（均值/分位数/暗像素/边缘/水平主导/最长暗游程），并做训练集标准化。
- `contract_review/model.py`：注意力多示例学习包表示，印章/签署栏两个独立二分类器；类别均衡加权 BCE（`w_pos=N/(2N_pos)`、`w_neg=N/(2N_neg)`）、Adam、训练/验证划分与早停；精确反传得到每块梯度，构造 Grad-CAM 风格梯度激活与梯度×输入归因热图；模型可保存/加载（`.npz`）。
- `contract_review/heatmap.py`：类专属高低双阈值（可在 `Config.heat_high/heat_low` 配置），高阈值种子块与介于两阈值间的相邻块经 8 连通合并为域，输出候选域与激活峰值；两类热图独立处理。
- `contract_review/candidates.py`：热图域经图像证据精修（印章多尺度外圆搜索 + 外环选择；签署栏全底带长水平线重建），按激活峰值/面积先验/长宽比/边距融合打分，按分排序并对重叠候选去重，被吸收候选记录 `absorbed_by` 与原因。
- `contract_review/disambiguate.py`：依据长宽比、面积、边缘密度、水平边缘主导、长水平游程与圆周响应做印章/签署栏仲裁与改判；跨类显著重叠标记 `CLASS_CONFLICT` 待人工确认，输出互斥且带来源依据的标注。
- `contract_review/template.py`：与 `TemplateLayout`（`template-v1` 参考坐标、页边距、容差）比对，产出 `MISSING_SIGNATURE` / `MISSING_SEAL` / `SEAL_OUT_OF_BOUNDS` / `SEAL_POSITION_OFFSET` / `SEAL_OVER_TEXT`（正文文字行带投影检测）/ `CLASS_CONFLICT`，每条提示关联候选框或缺失参考位。
- `contract_review/storage.py`：批次 `manifest.json` + `records.jsonl` 持久化判定、候选（含排序/吸收审计）、异常、复核状态；回读时按当前 `Config` 指纹与模板版本标出旧配置记录。
- `contract_review/pipeline.py` / `acceptance.py` / `metrics.py`：编排、单页增量重算、候选框集合逐框一致性核对（定位页面与框差异）、真值 IoU/覆盖与场景异常评测、一键验收报告。
