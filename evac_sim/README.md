# evac_sim — 离线警情疏散推演内核

纯本地、确定性、可复核的疏散演练推演器。工程样本由固定种子生成器在本地
产出，不依赖外部数据或网络服务。运行环境：Python 3 + NumPy（栅格与射线
向量计算），pytest 用于验收测试。

## 快速开始

```bash
pip install -r requirements.txt

# 1. 由固定种子生成确定性工程文件
python -m evac_lab.cli generate --seed 42 --out run/scenario.json

# 2. 按回合运行：输出指派表、移动/蹲伏指令、冲突与裁决、约束证据，
#    每回合记录写入 run/store/round_NNN.json（后续回合以此为基线）
python -m evac_lab.cli run --scenario run/scenario.json --store run/store --rounds 15

# 3. 从上次存储的回合记录继续推进
python -m evac_lab.cli run --scenario run/scenario.json --store run/store --rounds 20 --resume

# 4. 逐格 / 逐工人诊断视图（与最终指令同一数据来源：存储的回合记录）
python -m evac_lab.cli diagnose --store run/store --round 0 --cell 3,7
python -m evac_lab.cli diagnose --store run/store --round 0 --worker w2

# 5. 修订后局部重算 vs 全量重算的一致性报告
python -m evac_lab.cli revise --scenario run/scenario.json --store run/rev \
    --rounds 6 --worker-move w1=9
python -m evac_lab.cli revise --scenario run/scenario.json --store run/rev2 \
    --rounds 6 --threat-pos t0=6,4
```

## 验收测试

```bash
python -m pytest -q
```

- `tests/test_occlusion.py` — 手算射线交点高度核对 FULL/PARTIAL/EXPOSED 分档与合成得分
- `tests/test_loader.py` — E_SCHEMA / E_RANGE 错误码与字段定位、加载原子性
- `tests/test_reachability.py` — MOVE_BUDGET / BLOCKED_VOLUME / DISCONNECTED 原因码逐格追溯
- `tests/test_assign.py` — 争用格按工人优先级裁决、访客暴露触发安全优先、无法裁决返回 E_CONFLICT
- `tests/test_revision.py` — 修订后局部重算与全量重算逐工人逐回合一致

## 模型约定

- **遮蔽三档**：对每个候选格与每个威胁源，从威胁视点向格中心做射线，
  对每个被穿越的工位包围体（AABB）取射线进入/离开处的高度，与包围体
  遮挡高度比较：站姿（1.6）被挡 → `FULL`；仅蹲姿（0.7）被挡 →
  `PARTIAL`；否则 `EXPOSED`。超出射界距离/扇角记为 `FULL`
  （`out_of_range` / `out_of_sector`）。合成得分 = 各威胁源档位分
  （1.0 / 0.5 / 0.0）之和。
- **可达性**：4-邻域 BFS，按工人当前移动力过滤；不可达格给出
  `MOVE_BUDGET`（移动力不足）、`BLOCKED_VOLUME`（包围体阻挡）、
  `DISCONNECTED`（隔断不连通）原因码。
- **指派**：硬约束为访客当前格与下一路径格的 8-邻域至少一名工人环护、
  任意两工人不同格；目标序为访客安全优先 → 按工人优先级字典序最大
  化遮蔽得分 → 按格坐标确定性破平，保证唯一指派。争用与访客暴露写入
  冲突清单，裁决结论、被拒方案及理由随回合记录持久化；无可行方案时
  抛出 `E_CONFLICT` 并列出争用对象。
- **蹲伏指令**：指派格对任一威胁源为 `PARTIAL` 时下发蹲伏。
- **修订一致性**：改单名工人移动力只重算该工人的可达集合；改威胁源
  位置只重算该威胁源的遮蔽列，并定位候选得分受影响的工人；随后重求
  全队唯一指派，与从原始输入全量重算的结果逐工人逐回合比对指派格与
  遮蔽档位。
