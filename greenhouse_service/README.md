# 温室试验站可中断汇总查询服务

本机 FastAPI 服务：把汇总 SQL 的执行计划切分为可中断检查点区段，按逻辑时刻推进逐语句进度，
在取消请求到达时给出中断裁决，核验回滚可见性与资源回收，并以独立参考状态机逐检查点比对。

## 运行

```bash
pip install -r requirements.txt
uvicorn app.main:app --port 8000
```

启动时按固定种子（42）自动生成：

- `data/greenhouse.db`：SQLite 试验数据库（4 区组 × 5 品种 × 6 重复 = 120 条产量/含水率记录）
- `samples/dataset_seed42.csv`：同一数据集的 CSV 样本
- `samples/query_events.json`：三条多指标汇总 SQL 与取消请求到达的整数逻辑时刻（覆盖三类裁决分支）

## 接口

- `POST /queries`：提交汇总 SQL，返回语句标识与逐语句检查点序列（含每段预期行数、不可中断区段原因）
- `POST /queries/{statement_id}/cancel`：按逻辑时刻取消，立即返回裁决结论与可识别完成状态
- `GET /queries/{statement_id}`：执行轨迹、裁决结论、资源回收账目与一致性结论
- `POST /scenario/run`：按 `samples/query_events.json` 重放事件序列，报告写入 `samples/scenario_report.json`
- `GET /verify`：独立参考状态机与本机服务输出逐语句逐检查点比对，偏差项指明语句与检查点编号

## 校验

```bash
python3 scripts/run_scenario.py
```

预期输出：STMT-101 `INTERRUPTED`、STMT-102 `PENDING_SEGMENT_END`、STMT-103 `COMPLETED_NOT_CANCELLABLE`，
资源账目归零、重提结果与全量一致、`verify: PASS deviations=0`。

## 结构

- `app/dataset.py`：确定性数据集生成（固定种子）
- `app/planner.py`：SQL 解析（分组列/排序键/窗口函数/过滤谓词）与检查点切分
- `app/executor.py`：逻辑时钟推进、取消裁决、回滚可见性核验、资源回收账目
- `app/reference.py`：独立参考执行状态机与比对
- `app/samples.py`：确定性查询事件序列
- `app/main.py`：FastAPI 入口
