# molekernel：分子模型制品校验与路由内核

本机可反复运行的内核，只用本地文件与 NumPy，不依赖外部服务或真实模型权重。
覆盖确定性样本生成、清单解析、逐分片完整性核对、显存驻留核算、请求路由、
谱系回退裁决、崩溃可读记录与三类边界样本注入。

## 环境准备

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

无虚拟环境时，本机已具备 Python 3 与 NumPy 也可直接运行。

## 目录结构

```text
molekernel/
  hashing.py     # NumPy 定长分块、SHA256、字节计数与逐块求和
  models.py      # 错误码 E_META/E_REF、不符类型、路由类别与数据结构
  generator.py   # 固定种子生成版本制品、特征映射、请求与内嵌真值
  validation.py  # 清单解析、元数据校验、逐分片哈希/形状/配置核对
  residency.py   # 谱系排序、预算核算、装载失败释放与余量复用
  router.py      # 路由、就绪裁决、父版本链回退、等待/不可服务
  records.py     # JSON Lines 追加 + fsync，崩溃后可读，支持回查
  injection.py   # 哈希/形状/预算三类注入，只改样本不改源码
  pipeline.py    # 端到端编排与落盘
  cli.py         # 命令行入口
scripts/boundary_demo.py  # 三类边界样本的可重复验收
tests/test_kernel.py      # 14 个单元/端到端测试
```

## 快速开始

```bash
# 1. 生成确定性工作区（分片、清单、配置、特征映射、请求、预算、真值）
python -m molekernel generate --workspace demo_work --seed 20261206

# 2. 完整执行：校验 -> 驻留核算 -> 装载模拟 -> 路由回退 -> 记录落盘
python -m molekernel run --workspace demo_work --records demo_records

# 3. 回查某请求实际由哪个版本处理及原因
python -m molekernel query --records demo_records --request REQ0010

# 4. 按版本号或序号回查
python -m molekernel query --records demo_records --version 2.0.0

# 5. 验证同种子两次生成逐字节一致
python -m molekernel determinism --workspace /tmp/mkdet --seed 20261206

# 6. 三类边界注入验收（哈希不符、形状配置不符、显存超预算）
python scripts/boundary_demo.py --root /tmp/molekernel-boundary
```

## 生成工作区布局

```text
demo_work/
  artifacts/<version>/manifest.json   # 分片编号、字节数、声明哈希、形状、引用
  artifacts/<version>/config.json     # 声明分片数与层结构/维度
  artifacts/<version>/shards/*.bin    # 参与哈希计算的确定性字节内容
  feature_maps/<version>.json         # 特征映射表
  requests.json                       # 分子推理请求样本
  budget.json                         # 节点显存预算声明
  readiness.json                      # 就绪探测结果
  ground_truth.json                   # 内嵌哈希/形状/谱系/请求真值
demo_records/
  validation_report.json              # 可加载、拒绝条目、损坏分片与逐片审计
  residency_plan.json                 # 装载顺序、驻留集、超预算与余量
  load_events.jsonl                   # 装载/失败/释放事件
  routes.jsonl                        # 逐请求路由表（追加+fsync）
  fallback_decisions.jsonl            # 回退链与裁决依据
  summary.json                        # 汇总结论
```

## 错误码与裁决语义

- `E_META`：版本号重复、分片编号不连续、维度和非正整数、配置分片数不符、
  JSON 无法解析等元数据自身问题。
- `E_REF`：谱系父版本、特征映射表、配置或分片文件等引用无法解析。
- 完整性不符类型：`HASH_MISMATCH`、`SIZE_MISMATCH`、`SHAPE_MISMATCH`、
  `FILE_MISSING`；任一不符即判定该版本不可加载。
- 路由类别：`DIRECT`（直连）、`FALLBACK`（谱系降级）、`WAIT`
  （仅未就绪且无可用祖先，记录等待）、`UNSERVICEABLE`（链上无可用版本）。

异常版本被隔离为问题条目，不中断其余版本解析；任何不可加载或未就绪版本
都不会被直连。谱系链无可用版本时输出不可服务结论与受影响请求，不伪造目标。

## 显存与余量复用

驻留顺序按谱系由新到旧（谱系深度降序，同深度按版本号）。预算不足时
记录所需字节、剩余余量与缺口。`LoadSession` 模拟运行时加载失败：
失败版本释放的字节回到可用池，后续版本可复用，已释放部分不会重复扣减。

## 边界注入（只通过样本与参数）

注入规格放在 JSON 文件中，使用 `inject` 子命令作用于工作区副本：

```json
{"type": "hash_mismatch", "version": "2.1.0", "shard_index": 1}
```

```bash
python -m molekernel inject --workspace demo_work \
  --spec injection.json --target demo_work_fault
```

- `hash_mismatch`：覆写分片字节、保留原声明哈希，触发 `HASH_MISMATCH`。
- `shape_mismatch`：改写配置层维度，触发 `SHAPE_MISMATCH` 并记录声明/实测。
- `budget_override`：压小 `budget_bytes`，使目标版本超预算不可驻留。

## 崩溃可读

`routes.jsonl` 与 `fallback_decisions.jsonl` 每条记录独立成行，写入后
`flush + fsync`。进程异常终止后，已完成请求仍可读回；若末行被截断，
读取时跳过该损坏行而保留此前全部完整记录，不依赖任何进程内状态。

## 测试

```bash
python -m unittest discover -s tests -v
```

覆盖：确定性逐字节一致、真值哈希、谱系顺序、E_META/E_REF、三类注入拒绝与
回退、预算不可驻留、运行时失败释放复用、路由表与驻留集一致、不可服务、
WAIT 分支以及崩溃截断恢复。
