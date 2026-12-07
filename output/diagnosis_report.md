# 骨骼动画生成与问题归因报告

- 记录号/版本：`JUMP-SAMPLE-001` v3
- 快照：`SNAP-JUMP-SAMPLE-001-v3-f677f61b1cfdda35`
- 骨架版本：`gsb-humanoid-v1`
- 种子 / 生成步数：`20261208` / `120`
- 帧数：120（fps 30）
- 骨架哈希：`f677f61bb935bd6c`
- 文本哈希：`1cfdda352ff8c065`

## 文本阶段对齐

- ordinal 0 `prepare`（预备）：帧 0..29，朝向 正前方（yaw 0.0°），幅度 1.0（充分）
- ordinal 1 `takeoff`（起跳）：帧 30..43，朝向 正前方（yaw 0.0°），幅度 1.0（有力）
- ordinal 2 `flight`（腾空）：帧 44..73，朝向 正前方（yaw 0.0°），幅度 1.0（充分）
- ordinal 3 `landing`（落地）：帧 74..119，朝向 正前方（yaw 0.0°），幅度 0.75（适中）

- 对齐告警：无（四个阶段齐全且顺序一致）

## 标记点遮挡与噪声

- 遮挡区间 3 段；噪声标记帧 9 条
  - `OCC-wrist_l-81-88` wrist_l 帧 81..88，缺口 8 帧，补全 8 帧
  - `OCC-knee_l-20-27` knee_l 帧 20..27，缺口 8 帧，补全 8 帧
  - `OCC-ankle_r-60-67` ankle_r 帧 60..67，缺口 8 帧，补全 8 帧
  - `NOISE-chest-96` 加速度 0.108041，肢段长度偏差 0.492459
  - `NOISE-chest-97` 加速度 0.107765，肢段长度偏差 0.507039
  - `NOISE-heel_l-25` 加速度 0.448234，肢段长度偏差 0.066193
  - `NOISE-elbow_r-14` 加速度 0.059613，肢段长度偏差 0.261715
  - `NOISE-elbow_r-15` 加速度 0.102429，肢段长度偏差 0.50585
  - `NOISE-elbow_r-16` 加速度 0.154466，肢段长度偏差 0.460387
  - `NOISE-knee_r-51` 加速度 0.132142，肢段长度偏差 0.246996
  - `NOISE-knee_r-52` 加速度 0.110123，肢段长度偏差 0.19551
  - `NOISE-ankle_r-85` 加速度 0.633038，肢段长度偏差 0.288186

## 越限清单归因

- 越限行 8；归因计数 {"gap_interpolation": 2, "marker_measurement": 6}

| 帧 | 关节 | 指标 | 角度° | 限位° | 超量° | 路径 | 归因 | 交叉遮挡 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 23 | knee_l | bend | 166.0725 | 150.0 | 16.0725 | marker_keypoint | gap_interpolation | OCC-knee_l-20-27 |
| 24 | knee_l | bend | 165.7823 | 150.0 | 15.7823 | marker_keypoint | gap_interpolation | OCC-knee_l-20-27 |
| 40 | knee_l | bend | 167.4425 | 150.0 | 17.4425 | marker_keypoint | marker_measurement | - |
| 41 | knee_l | bend | 168.2819 | 150.0 | 18.2819 | marker_keypoint | marker_measurement | - |
| 56 | elbow_r | bend | 161.5728 | 150.0 | 11.5728 | marker_keypoint | marker_measurement | - |
| 57 | elbow_r | bend | 161.9134 | 150.0 | 11.9134 | marker_keypoint | marker_measurement | - |
| 86 | knee_r | bend | 171.4114 | 150.0 | 21.4114 | marker_keypoint | marker_measurement | - |
| 87 | knee_r | bend | 171.2402 | 150.0 | 21.2402 | marker_keypoint | marker_measurement | - |

## 滑步片段归因

- 滑步片段 7；归因计数 {"generation_direct": 2, "marker_trajectory": 5}

| 侧 | 起帧 | 止帧 | 峰值速度 m/帧 | 净位移 m | 路径 | 归因 | 交叉遮挡 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| left | 34 | 39 | 0.05603 | 0.177649 | marker_keypoint | marker_trajectory | - |
| right | 34 | 46 | 0.058269 | 0.374267 | marker_keypoint | marker_trajectory | - |
| left | 42 | 46 | 0.194433 | 0.034852 | marker_keypoint | marker_trajectory | - |
| right | 81 | 85 | 0.037449 | 0.145487 | marker_keypoint | marker_trajectory | - |
| right | 88 | 91 | 0.0274 | 0.002575 | marker_keypoint | marker_trajectory | - |
| left | 34 | 47 | 0.0649 | 0.415987 | generated_fk | generation_direct | - |
| right | 34 | 47 | 0.069139 | 0.43883 | generated_fk | generation_direct | - |

## 生成-标记偏差

- 阈值 0.07 m，窗口 3，最小区间长度 2
- 超阈区间 8 个；归因计数 {"gap_interpolation": 1, "generation_drift": 7}；互斥校验 {'total_intervals': 8, 'assigned_intervals': 8, 'each_interval_single_attribution': True, 'counts_partition_total': True}

| 区间 | 类别 | 帧范围 | 峰值RMS m | 归因 | 证据 |
| --- | --- | --- | --- | --- | --- |
| DEV-0001 | arm_left | 33..37 | 0.154845 | generation_drift | - |
| DEV-0002 | arm_left | 40..42 | 0.097649 | generation_drift | - |
| DEV-0003 | arm_right | 34..37 | 0.144892 | generation_drift | - |
| DEV-0004 | arm_right | 40..41 | 0.08336 | generation_drift | - |
| DEV-0005 | arm_right | 55..58 | 0.205614 | generation_drift | faults=2 |
| DEV-0006 | leg_left | 22..25 | 0.207088 | gap_interpolation | occ=OCC-knee_l-20-27; faults=3 |
| DEV-0007 | leg_left | 39..42 | 0.403921 | generation_drift | faults=4 |
| DEV-0008 | leg_right | 82..88 | 0.25932 | generation_drift | faults=5 |

