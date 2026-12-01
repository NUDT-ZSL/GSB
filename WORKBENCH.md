# 皮影姿态本地工作台

纯本地、确定性的皮影角色姿态生成与核验工作台。仅依赖 NumPy 与 Pillow，
结果归档使用标准库 sqlite3，无外部服务、无网络调用。

## 目录与数据

- `samples/` 首次运行由样本构造器生成（固定种子 `20260705`）
  - `role_hero_mask.png/.npy` 闭合轮廓掩码（外扩声明余量包络，用于越界判定）
  - `role_hero_play_area.npy` 默认站姿可表演区（用于覆盖召回，区分内部空隙）
  - `role_hero_joints.csv/.npy` 14 关节树真值坐标
  - `role_hero_poses.txt` 目标姿态文本
  - `role_hero_preview.png` 掩码与关节真值叠加预览
- `results/`
  - `gen_records.db` SQLite 归档库
  - 每次生成的 `*_image.png`、`*_labels.npy`、`*_report.json`

## 命令

```bash
pip install -r requirements.txt
python -m shadow_puppet.cli init-samples                 # 构造固定种子样本
python -m shadow_puppet.cli generate --pose "抬左臂持刀亮相" --seed 7
python -m shadow_puppet.cli demo                         # 全部姿态端到端
python -m shadow_puppet.cli extreme                      # 人工极端角度样本
python -m shadow_puppet.cli query --role hero --pose 左臂 # 历史检索
```

## 模块与业务要求对应

| 要求 | 模块 |
| --- | --- |
| 1 确定性样本构造 | `shadow_puppet/samples.py` |
| 2 姿态文本解析 / E_POSE | `shadow_puppet/parser.py` |
| 3 条件张量编码 / E_COND | `shadow_puppet/encoder.py` |
| 4 固定种子逐步生成、越界定位 | `shadow_puppet/generator.py` |
| 5 轮廓一致性核验 / E_OUTLINE | `shadow_puppet/verify.py` |
| 6 关节偏差核验 | `shadow_puppet/verify.py` |
| 7 评分与采用建议 | `shadow_puppet/scoring.py` |
| 8 重复一致性与 SQLite 归档 | `shadow_puppet/archive.py`、`pipeline.py` |

## 关键设计

- **固定种子逐步生成**：每步随机流由 `np.random.SeedSequence([seed, step])`
  派生，三级金字塔（32→64→128）由粗到细细化；未被文本涉及的关节保持默认
  角度且不引入噪声。
- **两类越界**：像素越界（相对掩码外扩 1px 声明余量）与结构性越界（关节末端
  位移超过 8px 活动半径，捕捉摆入躯干包络内的极端姿态），均带肢体段编号与
  首个像素坐标。
- **内部空隙区分**：覆盖召回相对默认站姿可表演区统计；掩码包络内未被角色
  填充的像素计入 `internal_gap_pixels`，不计入越界。
- **关节定位**：生成图为每个关节写入唯一标记值，核验按标记质心精确定位，
  输出像素偏差、8 方向、肢体链与文本角度区间。
- **评分公式**（显式写入报告与数据库 `scoring_detail`）：
  `S = 100*(0.35*recall + 0.35*clip(1-overflow/0.05,0,1) + 0.3*clip(1-rmse/8,0,1))`
  分档：可直接采用 / 需修轮廓 / 需修关节。

## 测试

```bash
python -m pytest tests/ -q
```

33 项测试覆盖逐字节确定性、E_POSE/E_COND/E_OUTLINE、极端样本越界与错位定位、
评分分档、重复生成哈希一致与 SQLite 检索。
