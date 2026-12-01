# 陶片 LOF 局部密度筛查内核（离线）

面向陶片特征表的本机离线筛查内核：NumPy 实现，无网络与外部服务依赖。
按器型粗标分组计算 LOF（Local Outlier Factor），输出可复核的离群候选、
逐邻居密度证据、“同组稀有 / 不同器型混入”判定、批次持久化、人工复核
标注、配置版本漂移提示与多配置稳定性比对。

## 环境准备

```bash
bash scripts/setup_env.sh          # 校验 Python 并安装 requirements.txt 中的 NumPy
# 或手动：python3 -m pip install -r requirements.txt
python3 -c "import numpy; print(numpy.__version__)"
```

当前环境：Python 3.14.4 + NumPy 2.5.5（仅需 NumPy）。

## 一键验收

```bash
bash scripts/run_acceptance.sh     # 先跑 unittest，再跑 45 项端到端验收
python3 scripts/acceptance_check.py   # 仅跑端到端验收
python3 -m unittest discover -s tests -v
```

验收脚本会用内嵌固定种子（`GENERATOR_SEED=749`）重新生成
`data/pottery_features.csv` 与 `data/pottery_ground_truth.json`，清空并
重建 `records/` 演示持久化树，然后逐项核对：

- 3 个内嵌“不同器型混入”残片（`S0201/S0202/S0203`）在默认配置下占据
  候选前 3 名，LOF 显著最高，且全部判定为 `different_type_mixed`；
- 4 个内嵌“同组稀有纹饰”样本（`S0101/S0102/S0103/S0401`）LOF 始终远低于
  混入残片；在敏感门限配置下浮现时均判定为 `same_group_rare`，且排名在
  混入残片之后；
- 5 行坏数据分别以 `E1002/E1003` 跳过并保留原始编号；缺列夹具返回
  `E1001`；
- 同一参数快照重复运行，候选集合、排序、LOF 分数与逐邻居证据逐项一致；
- k=3/5/8 与“器型+陶色”组合分组 4 组配置下，3 个混入残片全部稳定入选；
- 人工标注持久化、`readback --verify-repro` 逐项复现、k 变更后旧标注被
  标记为旧配置依据（`stale_config=true`）。

## 生成特征表（固定种子）

```bash
python3 -m pottery_lof.cli generate \
  --out data/pottery_features.csv \
  --ground-truth data/pottery_ground_truth.json --seed 749
```

生成表列：`原始编号, 纹饰类型, 陶色编码, 刻划密度, 断面弧度, 壁厚, 器型粗标`。
真值文件 `pottery_ground_truth.json` 记录 `foreign_mixed` / `rare_same_group`
编号、预期跳过行与稀疏组。生成器与筛查内核均无随机不确定性（筛查本身
不使用随机数），重复生成字节级一致。

## 单次筛查

```bash
python3 -m pottery_lof.cli run \
  --features data/pottery_features.csv \
  --params config/params_default.json \
  --batch-name pottery_features \
  [--records-dir records] [--json] [--no-persist]
```

人类可读报告直接打印候选排名、LOF/稳健 z、判定与支持邻居；`--json` 输出
完整结果 JSON（供脚本/验收消费）。

## 多配置稳定性比对

```bash
python3 -m pottery_lof.cli stability \
  --features data/pottery_features.csv \
  --configs config/params_k3.json config/params_default.json \
            config/params_k8.json config/params_group_fine.json \
  --batch-name pottery_features --json
```

输出每组配置的候选有序清单、候选并集/交集、成员矩阵（每片在各配置下的
排名/LOF/判定）、`stable_all`（全部配置稳定入选）、`single_config`
（仅单一配置出现）与两两交集/差异，并把报告写入
`records/stability/stability_<feature>_<configs>.json`。

## 人工复核标注与回读

```bash
python3 -m pottery_lof.cli annotate --batch pottery_features \
  --shard S0201 --review confirmed_different_type \
  --reviewer liang --note "盆型邻居证据充分"
# review 取值: confirmed_same_group_rare | confirmed_different_type | normal | uncertain

python3 -m pottery_lof.cli readback --batch pottery_features [--snapshot snap_xxxxxxxxxxxx]
python3 -m pottery_lof.cli readback --batch pottery_features \
  --snapshot snap_b1d62aadf814 --verify-repro --json
```

标注保存在 `records/batches/<batch>/annotations.json`，按陶片 upsert 并
追加 history，绑定当时的 `snapshot_id` 与 `config_fingerprint`。回读或
新一次运行时，若标注依据的计算配置指纹与当前快照不一致（器型分组列、
分组方式、k、距离/基线/判定阈值等变更），该标注在输出中标记
`stale_config=true` 并列入“配置版本差异”，避免旧判定被当作当前依据。
`--verify-repro` 用快照内保存的参数与原始特征表重算并逐项比对核心结果。

## 参数文件

JSON，缺省字段由 `pottery_lof/config.py` 的 `DEFAULT_PARAMS` 深度合并：

- `columns.id/group/categorical/numeric`：列名映射（默认中文列名）。
- `grouping`：
  - `{"mode":"column","column":"器型粗标"}`：按单列分组（默认）；
  - `{"mode":"combined","columns":["器型粗标","陶色编码"]}`：组合分组；
  - `{"mode":"mapping","column":"器型粗标","map":{"罐型":"罐盆类",...}}`：粗映射分组。
- `k`：每组 k 近邻数；组内不足时自动取 `min(k, n-1)` 并记录 `k_effective`。
- `min_group_size`：可估计下限（默认 8）；组内样本量更小标记 `sparse`，
  仍产出 LOF 证据但不给出候选排序。
- `distance`：`mixed_weighted`（默认；数值列用组内 z 差平方、类别列用
  0/1 失配加权）或 `euclidean`（直接在导出矩阵上欧氏距离）；
  `categorical_weight/numeric_weight/eps` 可调。
- `baseline`：`z_threshold`（稳健 z 门限，默认 2.5）、
  `lof_absolute_threshold`（LOF 绝对显著下限，默认 1.5；LOF≈1 表示与
  邻域密度相当）、`lof_floor`、`robust_scale_factor`（MAD→稳健标准差
  系数 1.4826；MAD 坍缩时回退标准差）。候选需同时满足
  `robust_z >= z_threshold` 与 `lof >= max(lof_floor, lof_absolute_threshold)`。
- `classify`：归属邻域 `neighbor_k`、异组占比门限
  `cross_group_dominance`、异组/同组最近距离比门限等。

每次运行生成内容寻址快照：`snapshot_id = snap_<sha256(规范化全参数)[:12]>`，
`config_fingerprint = cfg_<sha256(计算相关参数子集)[:12]>`。

## 算法与证据链

1. **读取与校验**（`dataio.py`）：UTF-8 CSV；缺必需列抛 `E1001`；
   数值空/NaN/Inf/不可解析记 `E1002` 跳过；器型粗标缺失记 `E1003`；
   编号为空用行号占位并告警。跳过记录保留原始编号、行号、错误码与原因。
2. **特征矩阵**（`encoding.py`）：类别列按原始字符串 Unicode 序稳定
   整数编码（映射写入 `transform_records.json`）；数值列按分组做
   z-score（总体标准差，零方差回退 scale=1），记录每组 mean/std/scale；
   另建全局 z 矩阵供跨组归属判定。产物 `feature_matrix.csv` 与
   `transform_records.json`。
3. **组内 LOF**（`lof.py` + `distances.py`）：每组 kNN（距离并列按行
   位置确定性破平）→ `k-distance` → 可达距离
   `reach(i,o)=max(kdist(o), d(i,o))` → 局部可达密度
   `LRD(i)=k/Σreach` → `LOF(i)=mean_o LRD(o)/LRD(i)`。每片保存 k 个
   邻居的编号、原始距离、可达距离、邻居 LRD 与逐邻居密度比。
4. **稳健基线与排序**（`baseline.py`）：组内 LOF 中位数为中心、
   `1.4826·MAD` 为离散度（坍缩回退），计算稳健 z；过门限者为候选，
   全局按 `(-robust_z, -LOF, 编号)` 排序并赋名次；稀疏组单独标注。
5. **两类判定**（`classify.py`）：在全局混合距离邻域中统计候选全局
   k 近邻的**器型粗标分布**、最近同标/异标距离与比值、组内 LOF；
   异组占比达标（或最近邻即为异组）判 `different_type_mixed`，否则
   `same_group_rare`；输出规则码、中文依据摘要与 `supporting_neighbors`
   （具体邻居编号+器型+距离）。
6. **持久化与漂移**（`persistence.py` + `pipeline.py`）：
   `records/batches/<batch>/runs/<snapshot_id>/` 保存 `result.json`
   （全量结果）、`snapshot.json`、矩阵/变换/候选/证据/跳过文件；
   `batch.json` 维护快照索引；`annotations.json` 保存人工标注。
7. **稳定性**（`stability.py`）：多配置重跑并生成交集/差异/成员矩阵/
   中文结论报告。

## 目录结构

```
pottery_lof/            内核包（config/dataio/encoding/distances/lof/
                         baseline/classify/persistence/pipeline/stability/
                         generator/cli）
config/                  参数文件（default/k3/k8/group_fine/sensitive）
data/                    固定种子特征表 + 内嵌真值（运行 generate 生成）
tests/                   unittest 套件 + 缺列夹具
scripts/                 setup_env.sh / run_acceptance.sh / acceptance_check.py
records/                 批次持久化、快照、标注与稳定性报告（运行后生成）
USAGE.md                 本文件
```

## 作为库调用

```python
from pottery_lof import load_params, run_pipeline, run_stability

params = load_params("config/params_default.json")
out = run_pipeline("data/pottery_features.csv", params,
                    params_path="config/params_default.json",
                    batch_name="pottery_features", records_dir="records")
result = out.result
for cand in result["candidates"]:
    print(cand["rank"], cand["shard_id"], cand["lof"],
          cand["classification_basis"]["verdict_zh"])
```
