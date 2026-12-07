# 离线巡检批次合并裁决内核

本地、无外部服务、可反复运行的合并裁决内核。输入 `batch_inputs/` 下的离线批次
清单与 `rules/merge_rules.json` 的合并规则，输出依赖诊断、合并顺序、统一制品、
提升账目与断点续算一致性核对，全部状态持久化在本地 SQLite 文件中。

## 环境准备

```bash
pip install numpy pytest
python scripts/generate_fixtures.py   # 固定种子生成 20 份批次清单与规则
```

## 运行方式

```bash
# 默认：全量重跑 + 第 4 轮中断 + 断点续算，并逐字段核对一致性
python -m arbiter.cli

python -m arbiter.cli --mode full                       # 仅全量重跑
python -m arbiter.cli --mode interrupt --stop-after 3   # 模拟第 3 轮后进程中断
python -m arbiter.cli --mode resume                     # 从 SQLite 检查点续算
python -m arbiter.cli --mode resume-check --stop-after 5
```

默认产物：

* `artifacts/merge_state.sqlite3`：依赖图、合并日志、根因、提升账目的检查点；
* `artifacts/full_run_report.json`：从零全量重跑报告；
* `artifacts/resumed_report.json`：中断后续算报告；
* `artifacts/consistency_report.json`：两份报告的逐字段一致性核对结果。

## 业务要求与代码对应

| 业务要求 | 实现位置 |
| --- | --- |
| 1. 批次-制品依赖图、节点/边/入度/前置集合 | `arbiter/graph.py`、`arbiter/parser.py` |
| 2. Tarjan 强连通分量循环检测与入环侧标注 | `arbiter/graph.py::detect_cycles` |
| 3. 就绪/阻塞判定（制品缺失、版本不匹配） | `arbiter/diagnosis.py::evaluate_dependencies` |
| 4. 沿依赖边反向追溯首个非传递性根因 | `arbiter/diagnosis.py::trace_root_causes` |
| 5. 就绪时刻+终端优先级+等待轮次加权调度 | `arbiter/scheduler.py` |
| 6. 统一制品合并、同版去重、多版本择优/冲突 | `arbiter/merger.py` |
| 7. 消费完整性/冲突/最低版本三项提升裁决 | `arbiter/promotion.py` |
| 8. SQLite 检查点、断点续算、一致性核对 | `arbiter/checkpoint.py`、`arbiter/pipeline.py` |

## 裁决口径

* **边**：批次 `dst` 声明依赖制品 `a`，每个产出 `a` 的批次 `src` 形成一条
  `src -> dst` 有向边，附带产出版本与 `dst` 的版本范围及是否满足。
* **循环依赖**：多节点强连通分量，或带自指回边的单节点分量；循环批次不进入
  合并候选，诊断中标注每个批次在环上作为 `src`/`dst` 的具体边。
* **阻塞类型**：无任何产出者（或合格产出者均未完成合并）记为 `artifact_missing`；
  有产出者但版本全部越界记为 `version_mismatch`。
* **加权分数**：`w1*就绪时刻 + w2*终端优先级 + w3*已等待轮次`，权重在
  `rules/merge_rules.json` 配置；平局按终端优先级降序、批次标识升序，保证确定性。
* **版本择优**：在所有已合并消费方版本范围的交集内取最新版本；交集为空登记
  未解决版本冲突并回退到全局最新版本。
* **提升条件**：全部声明依赖批次都在本次合并中消费、无未解决冲突、最终版本
  达到类别最低版本；任一不满足则保持待提升并登记具体条件与规则编号。

## 测试与验收

```bash
python -m pytest
```

`tests/reference_merger.py` 是独立过程式重写的全量合并器（Kosaraju 环检测、
独立调度/择优/提升逻辑），由 `tests/test_checkpoint.py` 逐批次交叉核对主内核的
合并顺序与提升裁决；测试同时覆盖循环依赖、版本冲突、重复上传去重、制品缺失
与多个中断点的续算一致性。
