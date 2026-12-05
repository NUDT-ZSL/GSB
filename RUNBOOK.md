# 群舞多机位排练复盘工作台 · 运行手册

本仓库是一套完全在本机运行的多机位群舞排练复盘工作台：固定种子生成三机位
排练素材（帧元数据、舞谱动作标记、队形坐标、音乐节拍标记、16-bit PCM 音频），
完成整数毫秒时基对齐、换位节点切换裁决、前排遮挡冲突检测，以及起录时刻
修订后的依赖闭包增量重算，并通过 Flask 提供可复核的 JSON 诊断接口。

所有处理均在本机完成，不依赖外部服务或真实账号；仅需 Python 3 + NumPy + Flask。

## 1. 环境准备（WSL Ubuntu）

```bash
cd /home/liang/feedback/uid42a8691e-default-967
bash scripts/setup_env.sh            # 复用已装 numpy/flask 的解释器；缺包时自动 pip 安装
# 或使用独立虚拟环境：USE_VENV=1 bash scripts/setup_env.sh
```

当前评测环境的 `python3` 已指向含 NumPy 2.5 / Flask 3.1 的解释器，可直接运行。

## 2. 一键运行（推荐）

```bash
python -m dance_workbench.cli all
```

该命令按固定种子 `20261206` 生成素材到 `data/rehearsal/`，运行全量分析，
执行一次丙机位起录修订的闭包局部重算，对照内嵌真值做验收，并做两次重跑
确定性核对。产物全部写入 `output/`：

- `output/offset_table.json`：各机位相对参考机位的整数毫秒偏移、方向、音频/节拍双路互相关结果与节拍配对。
- `output/mapping_table.json`：逐机位帧采样时刻、节拍标记、动作标记映射前后的整数毫秒时刻表。
- `output/action_alignment.json`：逐动作标记的跨机位时刻对照与容差判定。
- `output/switch_list.json`：DP 最优切换清单（时刻/前机位/后机位/节点）、独立按节点贪心核对、穷举最优核对与约束违反项。
- `output/conflict_list.json`：遮挡冲突片段（起止整数时刻、涉及机位、被遮挡队列、遮挡演员、建议替代机位）。
- `output/sight_audit.json`：全部节点×机位视线几何扫描（误报核对）。
- `output/incremental_report.json`：修订闭包、局部重算单元、局部 vs 全量逐片段对照与首个分歧片段。
- `output/determinism_report.json`：生成两次字节一致 + 分析两次 JSON 逐项相同。
- `output/acceptance_report.json`：对照生成真值的全部验收项。
- `output/diagnosis.json`：沿统一时间线合并的诊断记录（含冲突→队形坐标→机位视线定位）。

## 3. 分步命令

```bash
python -m dance_workbench.cli generate          # 仅生成/重生素材（可重复，结果一致）
python -m dance_workbench.cli run               # 全量分析并写 7 份报告
python -m dance_workbench.cli revise --camera cam_C --offset 2200 \
    --reason "复核丙机位起录时刻"               # 起录修订 + 闭包局部重算
python -m dance_workbench.cli verify            # 重新全量并输出验收报告（失败返回非零）
python -m dance_workbench.cli determinism       # 双跑稳定性核对
python -m unittest discover -s tests -v         # 单元/集成测试
bash scripts/run_checks.sh                      # 以上全部 + Flask HTTP 冒烟
```

## 4. Flask 诊断接口

```bash
python -m dance_workbench.cli serve --host 127.0.0.1 --port 8765
# 浏览器打开 http://127.0.0.1:8765/ （零依赖诊断页面）
curl -s http://127.0.0.1:8765/api/health
curl -s http://127.0.0.1:8765/api/diagnosis | python -m json.tool | less
curl -s http://127.0.0.1:8765/api/conflicts
curl -s http://127.0.0.1:8765/api/diagnosis/conflict/CF-N01-cam_B
curl -s http://127.0.0.1:8765/api/formation/N01
curl -s http://127.0.0.1:8765/api/acceptance
curl -s -X POST http://127.0.0.1:8765/api/revise \
  -H 'Content-Type: application/json' \
  -d '{"camera_id":"cam_C","revised_start_offset_ms":2200,"reason":"复核"}'
```

接口清单：`/api/health`、`/api/config`、`/api/offsets`、`/api/mapping`、
`/api/action-alignment`、`/api/switches`、`/api/conflicts`、`/api/sight-audit`、
`/api/timeline`、`/api/diagnosis`、`/api/diagnosis/conflict/<id>`、
`/api/formation/<node_id>`、`/api/acceptance`、`POST /api/revise`。

## 5. 时间基与偏移约定

统一时间基为从舞谱零点起算的整数毫秒 `T`。机位 `c` 的偏移定义为
`offset_ms[c] = 该机录制零点在统一基上的时刻 - 参考机位（cam_A）录制零点时刻`，
映射公式 `T = t_local_ms + offset_ms[c]`；参考机位恒为 0，负值表示早起录。
FFT 互相关峰值的有符号滞后（毫秒）与该定义同号，估计结果四舍五入为整数毫秒，
并与节拍脉冲串互相关交叉验证，验收阈值 2 ms。

## 6. 判对基准（生成时内嵌真值）

- `data/rehearsal/ground_truth.json`：三机位起录偏移真值（cam_A=0、cam_B=-1370、cam_C=+2450 ms）、
  节点时刻/约束、3 个注入遮挡样本（OC-01/OC-02/OC-03，含节点/机位/队列/时间窗/遮挡演员）。
- 队形坐标在 `data/rehearsal/score/formations.json`，遮挡演员按注入样本精确布置在
  对应机位到目标队列的视线上；其余切换点无遮挡，用于零误报核对。
- 验收报告 `output/acceptance_report.json` 逐项给出 PASS/FAIL 与明细。

## 7. 目录结构

```
configs/rehearsal.json      固定种子与全部场景/约束参数
dance_workbench/            工作台包（生成/时延/时基/几何/切换/冲突/增量/API/CLI）
tests/                      unittest 集成测试
scripts/                    环境准备与一键自检
data/rehearsal/             生成的素材（首次运行自动生成）
output/                     稳定 JSON 报告与诊断记录
```
