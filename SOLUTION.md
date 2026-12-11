# 配置发布传播引擎 — 方案说明

纯 Python 标准库实现（无第三方依赖、无外部服务），解决片区调度终端的
配置差异拉取、确认进度、生效视图与未收敛清单的零误差复算问题。

## 组件

- `config_sync/model.py` — 输入文件加载与校验（发布事件、快照、订阅者、回执流）
- `config_sync/engine.py` — 传播引擎：版本/键双索引、回执处理、差异拉取、
  生效视图摘要、未收敛清单、值班员回看
- `config_sync/verifier.py` — 独立复算器：不复用引擎索引，按完整发布序列
  以逐键历史 + 二分定位重算全部结论并逐项比对
- `config_sync/generator.py` — 输入生成器（同键连续覆盖、删除后重写、
  跨数十版本滞后、落后/重复/越界/未知订阅者回执）
- `config_sync/bench.py` — 性能与规模基准（耗时/峰值 RSS/增幅/保留结果上限）
- `main.py` — CLI：`generate` / `run` / `verify` / `review` / `bench`
- `tests/test_engine.py` — 单元测试 + 多种子随机化交叉验证

## 语义约定

- 发布版本为连续整数 `1..N`，快照对应 `base_version=0` 的全量状态。
- 订阅者状态 =（已确认版本 `confirmed`，拉取位点 `position`），`position >= confirmed`。
- 回执仅在指认版本严格大于当前 `confirmed` 时推进；落后/重复为陈旧回执
  （不推进、不计无效）；越过最新发布、未知订阅者、版本 `<1`（落在已发布
  范围之外）显式标记为无效回执。
- 本轮差异窗口为 `(position, latest]`，逐键类别：
  - `add` 新增：窗口内最终为写入、窗口内无删除、位点处该键不存在
  - `overwrite` 覆盖：窗口内最终为写入、窗口内无删除、位点处该键已存在
  - `delete` 删除：窗口内最终事件为删除
  - `rewrite` 删除后重写：窗口内最终为写入且此前出现过删除，
    可见性以重写的逻辑时刻为准
  - 同键连续多次覆盖只取最后一次写入
- 生效视图 = 快照 + 应用 `confirmed` 及之前的全部事件；被删除的键不出现
  （无墓碑残留）。视图一致性以规范化 SHA-256 摘要逐键等价比对。

## 用法

```bash
python3 main.py generate --out artifacts/input --events 300000 --keys 5000 --subs 800 --versions 5000
python3 main.py run      --input artifacts/input --out artifacts/output
python3 main.py verify   --input artifacts/input --results artifacts/output
python3 main.py review   --input artifacts/input --results artifacts/output --subscriber term-0001
python3 main.py bench    --work artifacts/bench
python3 -m unittest discover -s tests
```

`run` 的保留结果（`artifacts/output/`）：`diffs.jsonl`（逐订阅者本轮差异键
及类别）、`progress.json`（确认版本/滞后/未收敛清单/未收敛数序列）、
`invalid_acks.jsonl`、`view_digests.json`、`diff_summaries.json`（含墓碑冲突）、
`summary.json`（耗时与峰值 RSS）。

## 验收映射

| 要求 | 实现与证据 |
| --- | --- |
| 2 差异键零误差 | `verify` 对逐订阅者差异与独立复算逐键比对，`retained_diff_mismatch=0` |
| 3 生效视图零误差 | 视图摘要比对 `view_digest_mismatch=0`，墓碑残留 `tombstone_residue=0` |
| 4 确认进度零误推进 | 回执规则见语义约定，`confirmed/progress/invalid` 比对均为 0 |
| 5 未收敛清单 | `unconverged_mismatch=0`，未收敛数序列单调不增且全员收敛时为空 |
| 6 终端回看 | `review` 输出本轮差异/确认版本/滞后/无效回执/墓碑冲突，并与保留结果一致性校验 |
| 7 资源组合 | 大规模端到端 ≈0.42s（≤70s），峰值 RSS ≈157MiB（≤480MiB），保留结果 ≈20MiB（≤256MiB） |
| 8 规模增幅 | 800 订阅者/5000 键 vs 100/500：单轮差异耗时 ≈40x（≤60x），峰值 RSS ≈4.9x（≤8x） |

## 复杂度

- 建索引：`O(E)`；单键状态查询：`O(log E_k)`（二分）
- 单订阅者单轮差异：`O(窗口内事件数)`，与总键数无关
- 生效视图摘要：全部订阅者共用一次顺序重放 `O(E + 不同确认版本数 × K)`
- 峰值常驻内存由事件索引（`O(E)`）主导，差异结果流式落盘不驻留
