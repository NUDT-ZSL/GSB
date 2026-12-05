# 光伏热像巡检与遮蔽诊断

本项目在单机 Python 3 环境中生成可复现的光伏组件热像序列，把探测器径向暗角、阵列阴影和组件热斑分开处理，并提供交互诊断、SQLite 历史版本、增量一致性核验和异常注入验收。

## 环境

```bash
python3 -m pip install -r requirements.txt
sudo apt-get install python3-tk   # Tkinter 系统组件
```

依赖只有 NumPy 与 Pillow；SQLite 使用标准库 `sqlite3` 并落盘到当前工作目录。无 `DISPLAY`、Tkinter 不可用或显式指定 `--ascii` 时，诊断视图自动回退到标准输出 ASCII 缩略图与偏差清单。

## 快速开始

```bash
# 默认固定种子生成、巡检并把结果写入 pv_inspection.db
python3 main.py

# 显式指定种子与批次
python3 main.py run --seed 20251206 --batch RUN-001

# 导出逐帧 float32 摄氏度、int32 毫开尔文、增益真值和阴影标注
python3 main.py generate --seed 20251206 --output samples

# 四层遮蔽诊断；无图形环境自动走 ASCII
python3 main.py view --component PV-01 --frame 0
PV_THERMAL_FORCE_ASCII=1 python3 main.py view --component PV-01 --ascii

# 调整 PV-01 的逐组件增益参数，核验增量路径与空缓存全量路径
python3 main.py incremental --component PV-01 --gain-scale 1.10 --batch INC-001

# 比较同一组件相邻批次的增益参数变化
python3 main.py trend --component PV-01 --threshold 0.05
```

`main.py` 无子命令时等价于 `run`。运行数据库默认是工作目录下的 `pv_inspection.db`，也可用 `--db` 指定。

## 样本与真值

`generate` 输出 `frames.npz` 与 `manifest.json`。每个帧键由组件编号和帧号组成，包含：

- `raw_c`：`float32` 摄氏度，含暗角、阴影与高斯探测器噪声。
- `raw_mk`：`int32` 毫开尔文，按 `1 C = 1000 mK` 四舍五入归一。
- `gain_truth`：构造暗角径向增益真值。
- `shadow_truth`：物理阴影带真值。
- `shadow_annotation`：随帧阴影标注；异常注入时可能与物理阴影不一致。

固定整数种子下，每个 `(组件, 帧)` 使用稳定的派生随机流；重复生成、重新加载和重新处理均逐帧逐像素一致。

## 处理链路

1. **大尺度形态学开运算**提取低频响应背景，抑制局部热斑与窄阴影带。
2. **偏心径向低阶多项式拟合**估计暗角增益；拟合残差超限时按帧标记并回退到形态学背景直接除法。
3. 平场增益峰值受 `1.2 × 构造暗角真值峰值` 上限约束，避免暗区噪声放大。
4. 发电曲线低功率帧与 Otsu/双峰温度剖面共同定位阴影带；PCA 估计方向，平滑厚度投影约束边界，温度上限阻止真实热斑并入阴影区。
5. 在阴影带内恢复估计温降，得到去影温度分布；逐组件计算均值、标准差、极差和偏度。
6. 按超限幅度降序生成复核清单；同类并列按组件编号升序。疑似类别为 `热斑`、`阴影残留`、`探测器残差`。

`run` 的 JSON 输出包含逐帧增益参数（阶数系数、峰值增益、偏心量、拟合残差、回退状态）、阴影摘要、均匀性指标和复核清单。每帧与每个组件结论均写入 SQLite，并保留所有历史批次。

## 增量一致性

`incremental` 只重新计算目标组件；其他组件从 SQLite `component_cache` 复用，并写入新批次。目标组件还会从空缓存重新计算一次作为全量对照。

- 逐像素最大绝对差 `<= 1 mK`：返回 `0`，比对结果写入 JSON。
- 超过 `1 mK`：stderr 输出 `E_DIFF`、首个不一致像素坐标和两侧取值，程序返回 `4`，不写入新批次。

## 异常验收

异常由生成器参数注入，不修改处理源码：

```bash
# 全零帧：可处理，退出码 0
python3 main.py run --anomaly zero-frame --anomaly-component PV-02

# 增益真值峰值越界：退出码 2，stderr 含 E_GAIN 与组件编号
python3 main.py run --anomaly gain-overflow --anomaly-component PV-01

# 单帧阴影标注与温度完全不符：退出码 3，stderr 含 E_SHADOW 与组件编号
python3 main.py run --anomaly shadow-mismatch --anomaly-component PV-03
```

退出码汇总：

| 退出码 | 含义 |
|---:|---|
| `0` | 正常完成；全零帧按回退路径继续 |
| `2` | `E_GAIN` 等输入/参数越界 |
| `3` | `E_SHADOW` 阴影标注与温度证据矛盾 |
| `4` | `E_DIFF` 增量与全量组件温度图不一致 |

## SQLite

核心表：

- `batches`：巡检批次与配置。
- `components`：组件级增益参数、均匀性指标、复核清单和验证结论。
- `frames`：逐帧增益参数、阴影摘要和拟合回退状态。
- `review_items`：排序后的复核清单明细。
- `shadow_summaries`：逐帧阴影掩码摘要。
- `component_cache`：组件级持久化结论与压缩数组缓存。

组件编号 + 批次、帧编号 + 批次等均建立索引；`trend` 比较同一组件最近两个批次，任一增益参数相对变化超过阈值即标记为需复核趋势项。

## 自动化验收

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖固定种子复现、float32/int32 归一、暗角平场提升、阴影命中率、热斑复核清单、全零帧回退、增量/全量 `<= 1 mK` 一致、E_DIFF 首点报告、三类异常退出码和 ASCII 回退视图。
