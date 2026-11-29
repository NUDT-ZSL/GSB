# 市级公共服务大厅远程手语导览工程

这是一个从零实现的确定性导览工程原型。它把逐句讲解稿、字幕事件、热区多边形、双臂骨骼与逐帧关节旋转关键帧组织为 JSON 工程，完成整数帧时间轴、四元数插值、前向运动学、可达性与穿插诊断、字幕/热区竞态裁决、局部增量重算，以及带版本守卫的 SQLite 逐帧快照。

## 快速开始

```bash
cd /home/liang/feedback/uid42a8691e-default-570
python3 -m pip install -r requirements.txt
sudo apt-get update
sudo apt-get install -y python3-tk tk8.6 tcl8.6 libxft2

python3 main.py demo
python3 -m unittest discover -v
python3 main.py gui
```

默认入口是 `demo`，也可以省略：

```bash
python3 main.py
```

若当前用户没有 `sudo` 权限，可把 Tk 运行库解包到工作目录，程序会自动预加载：

```bash
bash scripts/setup_tk_local.sh
python3 main.py gui
```

诊断窗口支持 `←/→` 单帧、`PgUp/PgDn` 跳 30 帧。画面同步显示骨骼、手部位置、展板/躯干包围体、热区多边形、字幕状态、穿插深度排序和越界原因。

## 固定种子与输出

`demo` 每次清理默认演示库并从种子 `20261130` 重建：

- 工程版本：`artifacts/guide_project_v1.json`、`v2`、`v3`
- 验收报告：`artifacts/demo_report.json`
- SQLite：`data/guide.sqlite3`

固定种子只控制骨骼姿态的细小可复现偏移；句子时长始终由译文非空白字符数、手语节奏权重、FPS 和最短帧数共同决定。

## 声明规则

### 时间轴

- 帧号为 0 基整数。
- 句身时长：
  `ceil(非空白字符数 / chars_per_second * rhythm_weight * fps)`，再取 `min_sentence_frames` 下限。
- 句间过渡帧放在句身之后，归前一句所有，并指向后一句。
- `frame_segments` 覆盖整个帧轴，任意帧恰属于一个句身或过渡段，不允许空洞或重叠。
- 字幕和热区锚点是句身内的归一化 `[start, end]`，换算后一定落在该句句身内。

### 四元数与 FK

- 四元数顺序为 `[w, x, y, z]`。
- Slerp 先做半球一致处理，再做最短弧球面插值，并在输出前单位化。
- 骨骼按父级拓扑求值：
  - 世界旋转：`parent_world * local`
  - 世界位置：`parent_position + rotate(parent_world, local_offset)`
- `signguide/reference.py` 是不导入生产四元数/FK 代码的纯 Python 独立实现，用于逐帧核对局部旋转、世界旋转和手部世界位置。

### 竞态

工程内显式声明 `race_policy`。固定样本采用：

> 热点拥有所有争用整数帧；字幕在自身锚点内收缩，必要时分裂或被抑制。

每个裁决包含争用帧、胜负事件 ID、裁决前后区间和动作依据。每帧的 `subtitle` 与 `hotspot_states` 都可由最终区间复现。

### 可达性与穿插

- 单关节越界：
  - 手到当前肩的距离超过 `reach.<arm>.radius`
  - 手到当前肘的距离超过 `reach.<arm>.forearm_limit`
- 根位移越界：
  - 根关节相对 `reach.root_origin` 的位移超过 `reach.root_limit`，记录全身根因并列出受影响的双手关节。
- 碰撞体为 OBB。手为球体，检查其与躯干、展板包围体的穿透深度。
- 同帧多条穿插按深度降序编号；`rank=1` 为主因。

## 样本验收结果

固定种子 v1 共 308 帧：

| 句子 | 句身帧 | 过渡帧（归属） |
| --- | --- | --- |
| S1 | 0–59 | 60–66（S1） |
| S2 | 67–125 | 126–131（S2） |
| S3 | 132–180 | 181–185（S3） |
| S4 | 186–245 | 246–251（S4） |
| S5 | 252–307 | 无 |

v1 检测到：

- 196 条穿插，116 个穿插帧，最大穿透深度约 `0.116257034451`。
- 285 条越界记录，其中根位移 76 条、单关节/可达球 209 条。
- 3 次字幕/热点同帧竞态裁决；v3 扩展 H2 后变为 4 次。
- 独立参考 FK 最大旋转误差约 `2.22e-16`，最大手部位置误差约 `2.78e-16`。

两次局部编辑：

1. 修改 S3 讲解与字幕文本，不改变时长：闭包 `[132, 180]`，复用 259 帧、重算 49 帧。
2. 扩展 H2 热区锚点：闭包 `[67, 125]`，复用 249 帧、重算 59 帧。

两次增量结果都与同输入全量重算逐帧一致，首个分歧帧为空。若人为篡改某一帧手部位置或字幕状态，`compare_runs` 会返回该帧及字段列表，例如 `hands.left`、`subtitle`、`hotspot_states`、`collisions`。

## SQLite 版本守卫

数据库包含：

- `project_versions`：版本、内容指纹、完整工程 JSON
- `snapshot_meta`：版本对应的快照指纹和帧数
- `frame_snapshots`：每版本、每帧一行 JSON
- `store_meta`：当前版本指针

`ProjectStore.commit_version(...)` 在一个事务中同时提交工程版本、当前版本指针和整份逐帧快照。局部编辑必须携带 `expected_base_version`；若数据库已被其他提交推进，会抛出 `OptimisticLockError`。装载快照时同时检查当前版本指针、工程指纹和快照帧轴完整性，任何陈旧版本都会抛出 `StaleSnapshotError`。

## 常用命令

```bash
# 全量验收
python3 main.py demo

# 单元测试
python3 -m unittest discover -v

# 对任意工程做全量分析
python3 main.py analyze artifacts/guide_project_v1.json \
  --output artifacts/analysis_v1.json

# 打开最新版本快照
python3 main.py gui

# 打开指定版本（仅当前版本可装载）
python3 main.py gui --version 3
```

## 代码结构

| 路径 | 职责 |
| --- | --- |
| `main.py` | CLI、演示流程、报告 |
| `signguide/sample.py` | 固定种子工程生成器 |
| `signguide/timeline.py` | 时长、帧轴、锚点、竞态 |
| `signguide/quaternion.py` | 四元数运算与 Slerp |
| `signguide/skeleton.py` | 关键帧采样与 NumPy FK |
| `signguide/reference.py` | 独立纯 Python FK 参考实现 |
| `signguide/collision.py` | 球–OBB 相交与深度 |
| `signguide/analysis.py` | 逐帧姿态、字幕、热区、越界、穿插 |
| `signguide/incremental.py` | 局部编辑、依赖闭包、增量/全量比对 |
| `signguide/storage.py` | SQLite 工程历史与快照守卫 |
| `signguide/diagnostics.py` | Tk 逐帧同步诊断视图 |
| `tests/test_signguide.py` | 14 项验收测试 |

