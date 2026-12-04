# 选课召回覆盖与冲突标记报告

- 课程目录规模：60
- 请求数量：24
- 单路召回上限：16
- 评估请求数：24
- 业务错误数：0

## R001 / S001

- 状态：`ready`
- 兴趣：信息安全
- 目标课程：SYS107
- 已修课程：DS107, MATH106, DS106, SYS102, DS105, DS102, MATH103, DS101, MATH102, SYS101, MATH101
- 请求标记：无
- text 路：命中 40，选取 16，截断 24
- prereq 路：命中 39，选取 16，截断 23
- time 路：命中 55，选取 16，截断 39

| 排名 | 课程 | 来源 | 总分 | 冲突 |
|---:|---|---|---:|---|
| 1 | MATH114 离散数学(专题2) | prereq | 0.625267 | 无 |
| 2 | DS103 数据库系统 | prereq, time | 0.621938 | 无 |
| 3 | AI101 人工智能导论 | time | 0.60025 | 无 |
| 4 | DS104 算法设计与分析 | prereq, time | 0.566869 | 无 |
| 5 | SYS111 计算机系统导论(专题2) | text | 0.540914 | 无 |
| 6 | SYS108 编译原理 | text | 0.520342 | 无 |
| 7 | SYS106 软件工程 | text | 0.512217 | 无 |
| 8 | SYS103 计算机网络 | text | 0.509508 | 无 |
| 9 | SYS104 分布式系统 | text | 0.471592 | 无 |
| 10 | SYS105 云计算技术 | text | 0.466175 | 无 |
| 11 | SYS107 信息安全 | prereq, text | 0.285429 | PREREQUISITE_UNMET |
| 12 | DS107 信息检索技术 | prereq, time | 0.261827 | ALREADY_COMPLETED |
| 13 | DS106 大数据分析 | prereq, time | 0.260202 | ALREADY_COMPLETED |
| 14 | MATH102 线性代数 | prereq | 0.249267 | ALREADY_COMPLETED |
| 15 | DS105 数据挖掘 | prereq, time | 0.228605 | ALREADY_COMPLETED |
| 16 | MATH103 概率论与数理统计 | prereq, text | 0.200271 | ALREADY_COMPLETED |
| 17 | DS112 数据结构与算法(专题2) | prereq, text | 0.052734 | CAPACITY_FULL |
| 18 | MATH113 概率论与数理统计(专题2) | prereq, text | 0.038882 | CAPACITY_FULL |
| 19 | ROB105 嵌入式系统 | prereq | 0.00985 | PREREQUISITE_UNMET |
| 20 | AI106 模式识别与智能系统 | prereq, time | -0.002506 | PREREQUISITE_UNMET |
| 21 | ROB108 智能控制 | prereq | -0.02265 | PREREQUISITE_UNMET |
| 22 | AI107 推荐系统导论 | time | -0.212286 | PREREQUISITE_UNMET |
| 23 | AI104 计算机视觉 | time | -0.22575 | PREREQUISITE_UNMET |
| 24 | AI105 自然语言处理 | time | -0.239111 | PREREQUISITE_UNMET |
| 25 | AI103 深度学习基础 | time | -0.242 | PREREQUISITE_UNMET |
| 26 | AI111 人工智能导论(专题2) | time | -0.244786 | PREREQUISITE_UNMET |
| 27 | AI102 机器学习导论 | time | -0.25825 | PREREQUISITE_UNMET |
| 28 | MATH108 数学建模 | text | -0.260749 | PREREQUISITE_UNMET |
| 29 | SYS112 操作系统(专题2) | text | -0.271725 | PREREQUISITE_UNMET |
| 30 | AI108 强化学习基础 | time | -0.276125 | PREREQUISITE_UNMET |
| 31 | DS102 数据结构与算法 | prereq, text, time | -0.298075 | CAPACITY_FULL、ALREADY_COMPLETED |
| 32 | DS101 程序设计基础 | time | -0.3005 | CAPACITY_FULL、ALREADY_COMPLETED |
| 33 | SYS101 计算机系统导论 | text | -0.340336 | CAPACITY_FULL、ALREADY_COMPLETED |
| 34 | SYS102 操作系统 | text | -0.340336 | CAPACITY_FULL、ALREADY_COMPLETED |
| 35 | MATH106 图论与网络模型 | prereq, text | -0.451056 | CAPACITY_FULL、SCHEDULE_CONFLICT、ALREADY_COMPLETED |

- 覆盖缺口：全部需求要素至少有一个候选覆盖。

## R002 / S002

- 状态：`ready`
- 兴趣：强化学习
- 目标课程：AI108
- 已修课程：AI101, DS103, DS102, MATH105, AI102, MATH103, DS101, DS104, MATH102, AI104, MATH101
- 请求标记：无
- text 路：命中 50，选取 16，截断 34
- prereq 路：命中 41，选取 16，截断 25
- time 路：命中 5，选取 5，截断 0

| 排名 | 课程 | 来源 | 总分 | 冲突 |
|---:|---|---|---:|---|
| 1 | AI108 强化学习基础 | prereq, text, time | 0.894375 | 无 |
| 2 | AI111 人工智能导论(专题2) | prereq, time | 0.632314 | 无 |
| 3 | DS107 信息检索技术 | prereq | 0.5456 | 无 |
| 4 | DS106 大数据分析 | prereq | 0.543975 | 无 |
| 5 | AI107 推荐系统导论 | prereq | 0.542814 | 无 |
| 6 | AI103 深度学习基础 | prereq | 0.5131 | 无 |
| 7 | DS105 数据挖掘 | prereq | 0.512378 | 无 |
| 8 | AI101 人工智能导论 | time | 0.34775 | ALREADY_COMPLETED |
| 9 | MATH105 最优化方法 | text, time | 0.237216 | ALREADY_COMPLETED |
| 10 | DS103 数据库系统 | prereq | 0.205711 | ALREADY_COMPLETED |
| 11 | AI104 计算机视觉 | prereq, text | 0.122207 | ALREADY_COMPLETED |
| 12 | MATH103 概率论与数理统计 | prereq, text | 0.120896 | ALREADY_COMPLETED |
| 13 | DS104 算法设计与分析 | prereq, text | 0.119568 | ALREADY_COMPLETED |
| 14 | MATH102 线性代数 | prereq, text | 0.106406 | ALREADY_COMPLETED |
| 15 | AI102 机器学习导论 | prereq, text | 0.102709 | ALREADY_COMPLETED |
| 16 | MATH106 图论与网络模型 | prereq | 0.0046 | CAPACITY_FULL |
| 17 | ROB108 智能控制 | text | -0.007648 | PREREQUISITE_UNMET |
| 18 | MATH113 概率论与数理统计(专题2) | text | -0.070555 | CAPACITY_FULL |
| 19 | AI106 模式识别与智能系统 | text, time | -0.360543 | PREREQUISITE_UNMET、ALREADY_COMPLETED |
| 20 | ROB104 运动规划 | text | -0.368752 | PREREQUISITE_UNMET |
| 21 | DS102 数据结构与算法 | prereq, text | -0.377865 | CAPACITY_FULL、ALREADY_COMPLETED |
| 22 | DS101 程序设计基础 | text | -0.41218 | CAPACITY_FULL、ALREADY_COMPLETED |
| 23 | ROB107 自主系统 | text | -0.506398 | PREREQUISITE_UNMET、CAPACITY_FULL |
| 24 | DS112 数据结构与算法(专题2) | prereq, text | -0.637865 | PREREQUISITE_UNMET、CAPACITY_FULL |
| 25 | DS111 程序设计基础(专题2) | text | -0.67218 | PREREQUISITE_UNMET、CAPACITY_FULL |

- 覆盖缺口：全部需求要素至少有一个候选覆盖。

## R003 / S003

- 状态：`ready`
- 兴趣：信息安全
- 目标课程：SYS107
- 已修课程：无
- 请求标记：MISSING_PREREQUISITE_INFO
- text 路：命中 1，选取 1，截断 0
- prereq 路：命中 1，选取 1，截断 0
- time 路：命中 55，选取 16，截断 39

| 排名 | 课程 | 来源 | 总分 | 冲突 |
|---:|---|---|---:|---|
| 1 | AI101 人工智能导论 | time | 0.60025 | 无 |
| 2 | SYS107 信息安全 | prereq, text | 0.095429 | PREREQUISITE_UNMET |
| 3 | DS101 程序设计基础 | time | 0.0495 | CAPACITY_FULL |
| 4 | DS103 数据库系统 | time | -0.199389 | PREREQUISITE_UNMET |
| 5 | DS107 信息检索技术 | time | -0.2095 | PREREQUISITE_UNMET |
| 6 | DS106 大数据分析 | time | -0.211125 | PREREQUISITE_UNMET |
| 7 | AI107 推荐系统导论 | time | -0.212286 | PREREQUISITE_UNMET |
| 8 | AI106 模式识别与智能系统 | time | -0.213833 | PREREQUISITE_UNMET |
| 9 | AI104 计算机视觉 | time | -0.22575 | PREREQUISITE_UNMET |
| 10 | AI105 自然语言处理 | time | -0.239111 | PREREQUISITE_UNMET |
| 11 | AI103 深度学习基础 | time | -0.242 | PREREQUISITE_UNMET |
| 12 | AI111 人工智能导论(专题2) | time | -0.244786 | PREREQUISITE_UNMET |
| 13 | DS104 算法设计与分析 | time | -0.254458 | PREREQUISITE_UNMET |
| 14 | AI102 机器学习导论 | time | -0.25825 | PREREQUISITE_UNMET |
| 15 | DS108 数据可视化与叙事 | time | -0.268 | PREREQUISITE_UNMET |
| 16 | AI108 强化学习基础 | time | -0.276125 | PREREQUISITE_UNMET |
| 17 | DS102 数据结构与算法 | time | -0.7505 | PREREQUISITE_UNMET、CAPACITY_FULL |

- 覆盖缺口：全部需求要素至少有一个候选覆盖。

## R004 / S004

- 状态：`ready`
- 兴趣：图论
- 目标课程：MATH114
- 已修课程：DS106, MATH108, DS108, DS102, MATH105, MATH103, MATH113, MATH104, DS101, DS111, MATH102, MATH101, MATH111
- 请求标记：无
- text 路：命中 39，选取 16，截断 23
- prereq 路：命中 34，选取 16，截断 18
- time 路：命中 5，选取 5，截断 0

| 排名 | 课程 | 来源 | 总分 | 冲突 |
|---:|---|---|---:|---|
| 1 | MATH114 离散数学(专题2) | prereq, text, time | 0.935667 | 无 |
| 2 | DS104 算法设计与分析 | prereq, text | 0.651018 | 无 |
| 3 | DS103 数据库系统 | prereq | 0.576711 | 无 |
| 4 | DS107 信息检索技术 | prereq | 0.5666 | 无 |
| 5 | DS105 数据挖掘 | prereq | 0.533378 | 无 |
| 6 | MATH112 线性代数(专题2) | text | 0.415644 | 无 |
| 7 | MATH104 离散数学 | text, time | 0.407658 | ALREADY_COMPLETED |
| 8 | DS106 大数据分析 | prereq, time | 0.294975 | ALREADY_COMPLETED |
| 9 | MATH106 图论与网络模型 | prereq, text | 0.155952 | CAPACITY_FULL |
| 10 | MATH108 数学建模 | text | 0.13809 | ALREADY_COMPLETED |
| 11 | DS108 数据可视化与叙事 | prereq, text | 0.129956 | ALREADY_COMPLETED |
| 12 | MATH103 概率论与数理统计 | prereq, text | 0.128926 | ALREADY_COMPLETED |
| 13 | MATH102 线性代数 | prereq, text | 0.120044 | ALREADY_COMPLETED |
| 14 | MATH111 高等数学(专题2) | text | 0.11632 | ALREADY_COMPLETED |
| 15 | MATH105 最优化方法 | text | 0.092436 | ALREADY_COMPLETED |
| 16 | DS112 数据结构与算法(专题2) | prereq, text | -0.020686 | CAPACITY_FULL |
| 17 | AI106 模式识别与智能系统 | prereq | -0.047733 | PREREQUISITE_UNMET |
| 18 | ROB105 嵌入式系统 | prereq | -0.05315 | PREREQUISITE_UNMET |
| 19 | ROB108 智能控制 | prereq | -0.08565 | PREREQUISITE_UNMET |
| 20 | ROB103 机器人感知 | time | -0.13625 | PREREQUISITE_UNMET |
| 21 | DS102 数据结构与算法 | prereq, text | -0.375864 | CAPACITY_FULL、ALREADY_COMPLETED |
| 22 | MATH113 概率论与数理统计(专题2) | prereq, text | -0.377286 | CAPACITY_FULL、ALREADY_COMPLETED |
| 23 | DS111 程序设计基础(专题2) | text | -0.427767 | CAPACITY_FULL、ALREADY_COMPLETED |
| 24 | MATH101 高等数学 | text | -0.435746 | CAPACITY_FULL、ALREADY_COMPLETED |
| 25 | ROB107 自主系统 | time | -0.484 | PREREQUISITE_UNMET、CAPACITY_FULL |

- 覆盖缺口：全部需求要素至少有一个候选覆盖。

## R005 / S005

- 状态：`ready`
- 兴趣：数值分析
- 目标课程：MATH107
- 已修课程：MATH106, DS102, MATH105, MATH103, DS101, DS104, MATH101
- 请求标记：无
- text 路：命中 43，选取 16，截断 27
- prereq 路：命中 34，选取 16，截断 18
- time 路：命中 25，选取 16，截断 9

| 排名 | 课程 | 来源 | 总分 | 冲突 |
|---:|---|---|---:|---|
| 1 | MATH107 数值分析 | prereq, text, time | 0.94 | 无 |
| 2 | AI101 人工智能导论 | time | 0.67675 | 无 |
| 3 | DS106 大数据分析 | prereq, time | 0.644975 | 无 |
| 4 | ROB101 机器人学导论 | time | 0.62475 | 无 |
| 5 | MATH114 离散数学(专题2) | prereq, text, time | 0.582582 | 无 |
| 6 | DS103 数据库系统 | prereq | 0.576711 | 无 |
| 7 | MATH102 线性代数 | prereq | 0.536267 | 无 |
| 8 | DS105 数据挖掘 | prereq | 0.533378 | 无 |
| 9 | MATH104 离散数学 | text, time | 0.504705 | 无 |
| 10 | MATH111 高等数学(专题2) | text | 0.453405 | 无 |
| 11 | MATH105 最优化方法 | text, time | 0.205485 | ALREADY_COMPLETED |
| 12 | DS104 算法设计与分析 | prereq, text | 0.130703 | ALREADY_COMPLETED |
| 13 | MATH103 概率论与数理统计 | prereq, text | 0.129363 | ALREADY_COMPLETED |
| 14 | AI106 模式识别与智能系统 | prereq, time | 0.032267 | PREREQUISITE_UNMET |
| 15 | MATH113 概率论与数理统计(专题2) | prereq, text | -0.032026 | CAPACITY_FULL |
| 16 | DS107 信息检索技术 | prereq | -0.0434 | PREREQUISITE_UNMET |
| 17 | ROB105 嵌入式系统 | prereq | -0.05315 | PREREQUISITE_UNMET |
| 18 | ROB108 智能控制 | prereq | -0.08565 | PREREQUISITE_UNMET |
| 19 | AI107 推荐系统导论 | time | -0.135786 | PREREQUISITE_UNMET |
| 20 | MED102 交互设计基础 | time | -0.137333 | PREREQUISITE_UNMET |
| 21 | AI104 计算机视觉 | time | -0.14925 | PREREQUISITE_UNMET |
| 22 | AI105 自然语言处理 | time | -0.162611 | PREREQUISITE_UNMET |
| 23 | MED104 游戏设计 | time | -0.167667 | PREREQUISITE_UNMET |
| 24 | AI111 人工智能导论(专题2) | time | -0.168286 | PREREQUISITE_UNMET |
| 25 | MED107 三维建模与动画 | time | -0.17525 | PREREQUISITE_UNMET |
| 26 | AI108 强化学习基础 | time | -0.199625 | PREREQUISITE_UNMET |
| 27 | MATH108 数学建模 | text | -0.334181 | PREREQUISITE_UNMET |
| 28 | MATH106 图论与网络模型 | prereq, text | -0.350377 | CAPACITY_FULL、ALREADY_COMPLETED |
| 29 | ROB104 运动规划 | text | -0.356755 | PREREQUISITE_UNMET |
| 30 | DS102 数据结构与算法 | prereq, text | -0.366447 | CAPACITY_FULL、ALREADY_COMPLETED |
| 31 | DS101 程序设计基础 | text | -0.429723 | CAPACITY_FULL、ALREADY_COMPLETED |
| 32 | MATH101 高等数学 | text | -0.440032 | CAPACITY_FULL、ALREADY_COMPLETED |
| 33 | DS112 数据结构与算法(专题2) | prereq, text | -0.626447 | PREREQUISITE_UNMET、CAPACITY_FULL |
| 34 | DS111 程序设计基础(专题2) | text | -0.689723 | PREREQUISITE_UNMET、CAPACITY_FULL |

- 覆盖缺口：全部需求要素至少有一个候选覆盖。

## R006 / S006

- 状态：`ready`
- 兴趣：大数据
- 目标课程：DS106
- 已修课程：MATH106, MATH103, MATH104, MATH102, MATH101
- 请求标记：无
- text 路：命中 42，选取 16，截断 26
- prereq 路：命中 17，选取 16，截断 1
- time 路：命中 5，选取 5，截断 0

| 排名 | 课程 | 来源 | 总分 | 冲突 |
|---:|---|---|---:|---|
| 1 | MATH114 离散数学(专题2) | prereq, text, time | 0.635467 | 无 |
| 2 | MATH105 最优化方法 | prereq | 0.493305 | 无 |
| 3 | MATH108 数学建模 | prereq, text | 0.476179 | 无 |
| 4 | MATH107 数值分析 | prereq, text | 0.467855 | 无 |
| 5 | AI101 人工智能导论 | text | 0.438883 | 无 |
| 6 | MATH104 离散数学 | prereq, text, time | 0.214746 | ALREADY_COMPLETED |
| 7 | DS106 大数据分析 | prereq, text, time | 0.159375 | PREREQUISITE_UNMET |
| 8 | MATH103 概率论与数理统计 | prereq, text | 0.125394 | ALREADY_COMPLETED |
| 9 | MATH102 线性代数 | prereq, text | 0.109881 | ALREADY_COMPLETED |
| 10 | MATH113 概率论与数理统计(专题2) | prereq, text | -0.035995 | CAPACITY_FULL |
| 11 | ROB105 嵌入式系统 | prereq | -0.07415 | PREREQUISITE_UNMET |
| 12 | DS107 信息检索技术 | prereq | -0.101528 | PREREQUISITE_UNMET |
| 13 | SYS111 计算机系统导论(专题2) | prereq | -0.111278 | PREREQUISITE_UNMET |
| 14 | ROB103 机器人感知 | time | -0.11525 | PREREQUISITE_UNMET |
| 15 | DS108 数据可视化与叙事 | text | -0.195064 | PREREQUISITE_UNMET |
| 16 | MATH111 高等数学(专题2) | prereq, text | -0.333952 | PREREQUISITE_UNMET |
| 17 | MATH106 图论与网络模型 | prereq, text | -0.343312 | CAPACITY_FULL、ALREADY_COMPLETED |
| 18 | MATH112 线性代数(专题2) | prereq, text | -0.39164 | PREREQUISITE_UNMET |
| 19 | AI103 深度学习基础 | text | -0.403367 | PREREQUISITE_UNMET |
| 20 | AI102 机器学习导论 | text | -0.419617 | PREREQUISITE_UNMET |
| 21 | MATH101 高等数学 | text | -0.439476 | CAPACITY_FULL、ALREADY_COMPLETED |
| 22 | ROB107 自主系统 | prereq, time | -0.708233 | PREREQUISITE_UNMET、CAPACITY_FULL |

- 覆盖缺口：全部需求要素至少有一个候选覆盖。

## R007 / S007

- 状态：`ready`
- 兴趣：概率统计
- 目标课程：MATH113
- 已修课程：MATH108, DS103, MATH105, MATH103, MATH104, DS101, DS104, MATH102, MATH112, MATH101
- 请求标记：AMBIGUOUS_TIME_EXPRESSION
- text 路：命中 39，选取 16，截断 23
- prereq 路：命中 34，选取 16，截断 18
- time 路：命中 10，选取 10，截断 0

| 排名 | 课程 | 来源 | 总分 | 冲突 |
|---:|---|---|---:|---|
| 1 | DS105 数据挖掘 | prereq, time | 0.613378 | 无 |
| 2 | DS107 信息检索技术 | prereq | 0.5666 | 无 |
| 3 | DS106 大数据分析 | prereq | 0.564975 | 无 |
| 4 | MATH114 离散数学(专题2) | prereq, text | 0.521605 | 无 |
| 5 | MATH111 高等数学(专题2) | text | 0.480015 | 无 |
| 6 | MATH103 概率论与数理统计 | prereq, text, time | 0.430028 | ALREADY_COMPLETED |
| 7 | MATH113 概率论与数理统计(专题2) | prereq, text, time | 0.399 | CAPACITY_FULL |
| 8 | MATH102 线性代数 | prereq, text, time | 0.213534 | ALREADY_COMPLETED |
| 9 | MATH112 线性代数(专题2) | text, time | 0.187428 | ALREADY_COMPLETED |
| 10 | DS103 数据库系统 | prereq, text | 0.164908 | ALREADY_COMPLETED |
| 11 | MATH108 数学建模 | text | 0.161553 | ALREADY_COMPLETED |
| 12 | DS104 算法设计与分析 | prereq, text | 0.12294 | ALREADY_COMPLETED |
| 13 | MATH105 最优化方法 | text | 0.103253 | ALREADY_COMPLETED |
| 14 | MATH104 离散数学 | text | 0.07233 | ALREADY_COMPLETED |
| 15 | MED108 视觉计算 | time | 0.057 | PREREQUISITE_UNMET |
| 16 | DS102 数据结构与算法 | prereq | 0.0256 | CAPACITY_FULL |
| 17 | MATH106 图论与网络模型 | prereq | 0.0256 | CAPACITY_FULL |
| 18 | AI106 模式识别与智能系统 | prereq | -0.047733 | PREREQUISITE_UNMET |
| 19 | ROB105 嵌入式系统 | prereq | -0.05315 | PREREQUISITE_UNMET |
| 20 | ROB108 智能控制 | prereq | -0.08565 | PREREQUISITE_UNMET |
| 21 | MED105 用户研究与体验 | time | -0.148167 | PREREQUISITE_UNMET |
| 22 | SYS103 计算机网络 | time | -0.153583 | PREREQUISITE_UNMET |
| 23 | SYS105 云计算技术 | time | -0.196917 | PREREQUISITE_UNMET |
| 24 | DS108 数据可视化与叙事 | prereq | -0.329028 | PREREQUISITE_UNMET |
| 25 | DS113 数据库系统(专题2) | text | -0.338988 | PREREQUISITE_UNMET |
| 26 | ROB104 运动规划 | text | -0.353759 | PREREQUISITE_UNMET |
| 27 | MATH101 高等数学 | text | -0.426007 | CAPACITY_FULL、ALREADY_COMPLETED |
| 28 | DS101 程序设计基础 | text | -0.427405 | CAPACITY_FULL、ALREADY_COMPLETED |
| 29 | DS112 数据结构与算法(专题2) | prereq | -0.5844 | PREREQUISITE_UNMET、CAPACITY_FULL |
| 30 | ROB106 人机交互 | time | -0.674 | PREREQUISITE_UNMET、CAPACITY_FULL |
| 31 | DS111 程序设计基础(专题2) | text | -0.864821 | PREREQUISITE_UNMET、CAPACITY_FULL |

- 覆盖缺口：全部需求要素至少有一个候选覆盖。

## R008 / S008

- 状态：`ready`
- 兴趣：操作系统
- 目标课程：SYS112
- 已修课程：SYS105, SYS104, SYS102, MATH108, MATH103, MATH104, SYS108, SYS101, SYS103, SYS106, MATH101
- 请求标记：无
- text 路：命中 40，选取 16，截断 24
- prereq 路：命中 23，选取 16，截断 7
- time 路：命中 5，选取 5，截断 0

| 排名 | 课程 | 来源 | 总分 | 冲突 |
|---:|---|---|---:|---|
| 1 | SYS112 操作系统(专题2) | prereq, text, time | 0.917611 | 无 |
| 2 | MATH102 线性代数 | prereq | 0.536267 | 无 |
| 3 | MATH107 数值分析 | prereq | 0.529472 | 无 |
| 4 | MATH114 离散数学(专题2) | prereq, text | 0.515894 | 无 |
| 5 | MATH105 最优化方法 | prereq | 0.514305 | 无 |
| 6 | SYS108 编译原理 | prereq, text | 0.158818 | ALREADY_COMPLETED |
| 7 | MATH108 数学建模 | text | 0.149702 | ALREADY_COMPLETED |
| 8 | SYS103 计算机网络 | prereq, text | 0.147985 | ALREADY_COMPLETED |
| 9 | ROB105 嵌入式系统 | prereq | 0.13585 | PREREQUISITE_UNMET |
| 10 | MATH103 概率论与数理统计 | prereq, text | 0.134858 | ALREADY_COMPLETED |
| 11 | SYS106 软件工程 | text | 0.118671 | ALREADY_COMPLETED |
| 12 | SYS104 分布式系统 | prereq, text | 0.110068 | ALREADY_COMPLETED |
| 13 | MATH104 离散数学 | prereq, text | 0.085701 | ALREADY_COMPLETED |
| 14 | SYS111 计算机系统导论(专题2) | text | 0.061253 | PREREQUISITE_UNMET |
| 15 | MATH106 图论与网络模型 | prereq | 0.0256 | CAPACITY_FULL |
| 16 | MATH113 概率论与数理统计(专题2) | prereq, text | -0.020772 | CAPACITY_FULL |
| 17 | SYS102 操作系统 | prereq, text, time | -0.073023 | CAPACITY_FULL、ALREADY_COMPLETED |
| 18 | AI107 推荐系统导论 | time | -0.135786 | PREREQUISITE_UNMET |
| 19 | AI105 自然语言处理 | time | -0.162611 | PREREQUISITE_UNMET |
| 20 | SYS107 信息安全 | text | -0.18468 | PREREQUISITE_UNMET |
| 21 | SYS101 计算机系统导论 | text | -0.219595 | CAPACITY_FULL、ALREADY_COMPLETED |
| 22 | DS107 信息检索技术 | prereq | -0.270528 | PREREQUISITE_UNMET |
| 23 | MATH111 高等数学(专题2) | text | -0.32446 | PREREQUISITE_UNMET |
| 24 | SYS105 云计算技术 | prereq, text | -0.505349 | PREREQUISITE_UNMET、ALREADY_COMPLETED |
| 25 | ROB102 控制原理 | time | -0.674 | PREREQUISITE_UNMET、CAPACITY_FULL |

- 覆盖缺口：全部需求要素至少有一个候选覆盖。

## R009 / S009

- 状态：`ready`
- 兴趣：虚拟现实
- 目标课程：MED106
- 已修课程：MED101, DS102, MATH105, MATH103, MED104, MATH104, DS101, MATH102, MED103, MATH101
- 请求标记：无
- text 路：命中 31，选取 16，截断 15
- prereq 路：命中 38，选取 16，截断 22
- time 路：命中 55，选取 16，截断 39

| 排名 | 课程 | 来源 | 总分 | 冲突 |
|---:|---|---|---:|---|
| 1 | MED106 虚拟现实技术 | prereq, text | 0.89775 | 无 |
| 2 | DS103 数据库系统 | prereq, time | 0.621938 | 无 |
| 3 | DS107 信息检索技术 | prereq, time | 0.611827 | 无 |
| 4 | DS106 大数据分析 | prereq, time | 0.610202 | 无 |
| 5 | AI101 人工智能导论 | time | 0.60025 | 无 |
| 6 | MATH114 离散数学(专题2) | prereq, text | 0.583009 | 无 |
| 7 | DS105 数据挖掘 | prereq, time | 0.578605 | 无 |
| 8 | DS104 算法设计与分析 | prereq, time | 0.566869 | 无 |
| 9 | MED105 用户研究与体验 | text | 0.531384 | 无 |
| 10 | MATH102 线性代数 | prereq | 0.249267 | ALREADY_COMPLETED |
| 11 | MED103 计算机图形学 | prereq, text | 0.242284 | ALREADY_COMPLETED |
| 12 | MED102 交互设计基础 | prereq, text | 0.225437 | ALREADY_COMPLETED |
| 13 | MATH103 概率论与数理统计 | prereq, text | 0.207731 | ALREADY_COMPLETED |
| 14 | MED104 游戏设计 | text | 0.187867 | ALREADY_COMPLETED |
| 15 | MED101 数字媒体导论 | text | 0.181651 | ALREADY_COMPLETED |
| 16 | MED107 三维建模与动画 | text | 0.177899 | ALREADY_COMPLETED |
| 17 | MATH105 最优化方法 | text | 0.17279 | ALREADY_COMPLETED |
| 18 | MATH104 离散数学 | text | 0.145254 | ALREADY_COMPLETED |
| 19 | MATH106 图论与网络模型 | prereq | 0.0886 | CAPACITY_FULL |
| 20 | MATH113 概率论与数理统计(专题2) | prereq, text | 0.046342 | CAPACITY_FULL |
| 21 | AI106 模式识别与智能系统 | prereq, time | -0.002506 | PREREQUISITE_UNMET |
| 22 | MED111 数字媒体导论(专题2) | text | -0.110849 | PREREQUISITE_UNMET |
| 23 | AI104 计算机视觉 | time | -0.22575 | PREREQUISITE_UNMET |
| 24 | AI103 深度学习基础 | time | -0.242 | PREREQUISITE_UNMET |
| 25 | AI111 人工智能导论(专题2) | time | -0.244786 | PREREQUISITE_UNMET |
| 26 | MED108 视觉计算 | text | -0.253449 | PREREQUISITE_UNMET |
| 27 | AI102 机器学习导论 | time | -0.25825 | PREREQUISITE_UNMET |
| 28 | DS108 数据可视化与叙事 | time | -0.268 | PREREQUISITE_UNMET |
| 29 | AI108 强化学习基础 | time | -0.276125 | PREREQUISITE_UNMET |
| 30 | DS102 数据结构与算法 | prereq, text, time | -0.299749 | CAPACITY_FULL、ALREADY_COMPLETED |
| 31 | DS101 程序设计基础 | time | -0.3005 | CAPACITY_FULL、ALREADY_COMPLETED |
| 32 | DS112 数据结构与算法(专题2) | prereq, text | -0.559498 | PREREQUISITE_UNMET、CAPACITY_FULL |
| 33 | DS111 程序设计基础(专题2) | time | -0.5605 | PREREQUISITE_UNMET、CAPACITY_FULL |

- 覆盖缺口：全部需求要素至少有一个候选覆盖。

## R010 / S010

- 状态：`ready`
- 兴趣：图论, 机器学习, 算法
- 目标课程：DS104
- 已修课程：DS103, DS102, MATH103, MATH104, DS101, MATH102, MATH101
- 请求标记：无
- text 路：命中 36，选取 16，截断 20
- prereq 路：命中 34，选取 16，截断 18
- time 路：命中 55，选取 16，截断 39

| 排名 | 课程 | 来源 | 总分 | 冲突 |
|---:|---|---|---:|---|
| 1 | DS104 算法设计与分析 | prereq, text, time | 0.875917 | 无 |
| 2 | MATH114 离散数学(专题2) | prereq, text | 0.649421 | 无 |
| 3 | DS107 信息检索技术 | prereq, time | 0.611827 | 无 |
| 4 | DS106 大数据分析 | prereq, time | 0.610202 | 无 |
| 5 | AI101 人工智能导论 | time | 0.60025 | 无 |
| 6 | MATH108 数学建模 | text | 0.529654 | 无 |
| 7 | DS105 数据挖掘 | prereq | 0.413378 | SCHEDULE_CONFLICT |
| 8 | DS103 数据库系统 | prereq, text, time | 0.233056 | ALREADY_COMPLETED |
| 9 | MATH106 图论与网络模型 | prereq, text | 0.227327 | CAPACITY_FULL |
| 10 | MATH104 离散数学 | text | 0.21394 | ALREADY_COMPLETED |
| 11 | MATH102 线性代数 | prereq, text | 0.188385 | ALREADY_COMPLETED |
| 12 | AI106 模式识别与智能系统 | prereq, time | 0.060494 | PREREQUISITE_UNMET |
| 13 | MATH103 概率论与数理统计 | prereq, text | 0.017535 | SCHEDULE_CONFLICT、ALREADY_COMPLETED |
| 14 | ROB105 嵌入式系统 | prereq | 0.00985 | PREREQUISITE_UNMET |
| 15 | ROB108 智能控制 | prereq | -0.02265 | PREREQUISITE_UNMET |
| 16 | AI107 推荐系统导论 | time | -0.023286 | PREREQUISITE_UNMET |
| 17 | DS102 数据结构与算法 | prereq, text, time | -0.112528 | CAPACITY_FULL、ALREADY_COMPLETED |
| 18 | MATH113 概率论与数理统计(专题2) | prereq, text | -0.143854 | CAPACITY_FULL、SCHEDULE_CONFLICT |
| 19 | AI102 机器学习导论 | text, time | -0.216152 | PREREQUISITE_UNMET |
| 20 | AI104 计算机视觉 | time | -0.22575 | PREREQUISITE_UNMET |
| 21 | AI105 自然语言处理 | time | -0.239111 | PREREQUISITE_UNMET |
| 22 | AI103 深度学习基础 | time | -0.242 | PREREQUISITE_UNMET |
| 23 | AI111 人工智能导论(专题2) | time | -0.244786 | PREREQUISITE_UNMET |
| 24 | DS108 数据可视化与叙事 | prereq, time | -0.266924 | PREREQUISITE_UNMET |
| 25 | MATH111 高等数学(专题2) | text | -0.270797 | PREREQUISITE_UNMET |
| 26 | AI108 强化学习基础 | time | -0.276125 | PREREQUISITE_UNMET |
| 27 | MATH112 线性代数(专题2) | text | -0.321084 | PREREQUISITE_UNMET |
| 28 | DS101 程序设计基础 | text, time | -0.342336 | CAPACITY_FULL、ALREADY_COMPLETED |
| 29 | MATH101 高等数学 | text | -0.364235 | CAPACITY_FULL、ALREADY_COMPLETED |
| 30 | DS112 数据结构与算法(专题2) | prereq, text | -0.372871 | PREREQUISITE_UNMET、CAPACITY_FULL |

- 覆盖缺口：全部需求要素至少有一个候选覆盖。

## R011 / S011

- 状态：`ready`
- 兴趣：操作系统
- 目标课程：SYS111
- 已修课程：DS107, SYS104, DS106, SYS102, DS102, DS101, DS111, MATH102, SYS101, SYS103, MATH101
- 请求标记：无
- text 路：命中 53，选取 16，截断 37
- prereq 路：命中 39，选取 16，截断 23
- time 路：命中 0，选取 0，截断 0

| 排名 | 课程 | 来源 | 总分 | 冲突 |
|---:|---|---|---:|---|
| 1 | SYS111 计算机系统导论(专题2) | prereq, text | 0.88825 | 无 |
| 2 | DS103 数据库系统 | prereq | 0.555711 | 无 |
| 3 | MATH114 离散数学(专题2) | prereq | 0.541267 | 无 |
| 4 | MATH103 概率论与数理统计 | prereq | 0.515989 | 无 |
| 5 | DS105 数据挖掘 | prereq | 0.512378 | 无 |
| 6 | DS104 算法设计与分析 | prereq | 0.500642 | 无 |
| 7 | SYS106 软件工程 | text | 0.448709 | 无 |
| 8 | DS107 信息检索技术 | prereq | 0.1956 | ALREADY_COMPLETED |
| 9 | DS106 大数据分析 | prereq | 0.193975 | ALREADY_COMPLETED |
| 10 | MATH102 线性代数 | prereq, text | 0.108679 | ALREADY_COMPLETED |
| 11 | SYS103 计算机网络 | text | 0.099498 | ALREADY_COMPLETED |
| 12 | SYS104 分布式系统 | text | 0.061582 | ALREADY_COMPLETED |
| 13 | ROB105 嵌入式系统 | prereq, text | 0.061325 | PREREQUISITE_UNMET |
| 14 | MATH106 图论与网络模型 | prereq | 0.0046 | CAPACITY_FULL |
| 15 | MATH113 概率论与数理统计(专题2) | prereq | 0.0046 | CAPACITY_FULL |
| 16 | DS112 数据结构与算法(专题2) | prereq, text | -0.03168 | CAPACITY_FULL |
| 17 | AI106 模式识别与智能系统 | prereq | -0.068733 | PREREQUISITE_UNMET |
| 18 | ROB108 智能控制 | prereq | -0.10665 | PREREQUISITE_UNMET |
| 19 | SYS112 操作系统(专题2) | text | -0.115512 | PREREQUISITE_UNMET |
| 20 | SYS101 计算机系统导论 | text | -0.134431 | CAPACITY_FULL、ALREADY_COMPLETED |
| 21 | SYS102 操作系统 | text | -0.174678 | CAPACITY_FULL、ALREADY_COMPLETED |
| 22 | MATH111 高等数学(专题2) | text | -0.33488 | PREREQUISITE_UNMET |
| 23 | MATH112 线性代数(专题2) | text | -0.38508 | PREREQUISITE_UNMET |
| 24 | DS102 数据结构与算法 | prereq, text | -0.389388 | CAPACITY_FULL、ALREADY_COMPLETED |
| 25 | ROB111 机器人学导论(专题2) | text | -0.395945 | PREREQUISITE_UNMET |
| 26 | DS111 程序设计基础(专题2) | text | -0.434715 | CAPACITY_FULL、ALREADY_COMPLETED |
| 27 | MATH101 高等数学 | text | -0.441164 | CAPACITY_FULL、ALREADY_COMPLETED |

- 覆盖缺口：发现 1 个需求要素没有任何候选覆盖。
  - `TIME-1` 偏好时段：周六 下午：没有任何召回候选命中该要素。

## R012 / S012

- 状态：`ready`
- 兴趣：图论
- 目标课程：MATH104
- 已修课程：MATH103, MATH101
- 请求标记：无
- text 路：命中 13，选取 13，截断 0
- prereq 路：命中 16，选取 16，截断 0
- time 路：命中 55，选取 16，截断 39

| 排名 | 课程 | 来源 | 总分 | 冲突 |
|---:|---|---|---:|---|
| 1 | MATH104 离散数学 | prereq, text | 0.876083 | 无 |
| 2 | MATH114 离散数学(专题2) | prereq, text | 0.815841 | 无 |
| 3 | AI101 人工智能导论 | time | 0.60025 | 无 |
| 4 | MATH107 数值分析 | prereq, text | 0.541201 | 无 |
| 5 | MATH105 最优化方法 | prereq, text | 0.526035 | 无 |
| 6 | MATH102 线性代数 | prereq, text | 0.525719 | 无 |
| 7 | MATH106 图论与网络模型 | prereq, text | 0.222323 | CAPACITY_FULL |
| 8 | MATH103 概率论与数理统计 | prereq, text | 0.195392 | ALREADY_COMPLETED |
| 9 | DS101 程序设计基础 | time | 0.0495 | CAPACITY_FULL |
| 10 | MATH113 概率论与数理统计(专题2) | prereq, text | 0.034003 | CAPACITY_FULL |
| 11 | ROB105 嵌入式系统 | prereq | -0.17315 | PREREQUISITE_UNMET、SCHEDULE_CONFLICT |
| 12 | DS103 数据库系统 | time | -0.199389 | PREREQUISITE_UNMET |
| 13 | DS107 信息检索技术 | prereq, time | -0.208424 | PREREQUISITE_UNMET |
| 14 | DS106 大数据分析 | time | -0.211125 | PREREQUISITE_UNMET |
| 15 | AI107 推荐系统导论 | time | -0.212286 | PREREQUISITE_UNMET |
| 16 | AI106 模式识别与智能系统 | time | -0.213833 | PREREQUISITE_UNMET |
| 17 | SYS111 计算机系统导论(专题2) | prereq | -0.217278 | PREREQUISITE_UNMET |
| 18 | AI104 计算机视觉 | time | -0.22575 | PREREQUISITE_UNMET |
| 19 | AI105 自然语言处理 | time | -0.239111 | PREREQUISITE_UNMET |
| 20 | AI103 深度学习基础 | time | -0.242 | PREREQUISITE_UNMET |
| 21 | DS105 数据挖掘 | time | -0.242722 | PREREQUISITE_UNMET |
| 22 | AI111 人工智能导论(专题2) | time | -0.244786 | PREREQUISITE_UNMET |
| 23 | MATH108 数学建模 | prereq, text | -0.257807 | PREREQUISITE_UNMET |
| 24 | AI102 机器学习导论 | time | -0.25825 | PREREQUISITE_UNMET |
| 25 | DS108 数据可视化与叙事 | time | -0.268 | PREREQUISITE_UNMET |
| 26 | SYS112 操作系统(专题2) | prereq | -0.274389 | PREREQUISITE_UNMET |
| 27 | AI108 强化学习基础 | time | -0.276125 | PREREQUISITE_UNMET |
| 28 | MATH112 线性代数(专题2) | prereq, text | -0.325802 | PREREQUISITE_UNMET |
| 29 | DS104 算法设计与分析 | text | -0.326166 | PREREQUISITE_UNMET、SCHEDULE_CONFLICT |
| 30 | MATH111 高等数学(专题2) | prereq, text | -0.441258 | PREREQUISITE_UNMET、SCHEDULE_CONFLICT |
| 31 | MATH101 高等数学 | text | -0.55232 | CAPACITY_FULL、SCHEDULE_CONFLICT、ALREADY_COMPLETED |
| 32 | DS102 数据结构与算法 | time | -0.7505 | PREREQUISITE_UNMET、CAPACITY_FULL |
| 33 | ROB107 自主系统 | prereq | -0.77526 | PREREQUISITE_UNMET、CAPACITY_FULL |

- 覆盖缺口：全部需求要素至少有一个候选覆盖。

## R013 / S013

- 状态：`ready`
- 兴趣：大数据
- 目标课程：DS108
- 已修课程：DS106, DS102, DS101, DS104
- 请求标记：无
- text 路：命中 32，选取 16，截断 16
- prereq 路：命中 19，选取 16，截断 3
- time 路：命中 5，选取 5，截断 0

| 排名 | 课程 | 来源 | 总分 | 冲突 |
|---:|---|---|---:|---|
| 1 | DS108 数据可视化与叙事 | prereq, text, time | 0.8815 | 无 |
| 2 | DS103 数据库系统 | prereq, text | 0.504481 | 无 |
| 3 | DS105 数据挖掘 | prereq, text | 0.461148 | 无 |
| 4 | AI101 人工智能导论 | text | 0.449996 | 无 |
| 5 | DS106 大数据分析 | prereq, text | 0.362321 | ALREADY_COMPLETED |
| 6 | DS104 算法设计与分析 | prereq, text | 0.121454 | ALREADY_COMPLETED |
| 7 | DS112 数据结构与算法(专题2) | prereq, text, time | 0.059758 | CAPACITY_FULL |
| 8 | AI106 模式识别与智能系统 | prereq | -0.047733 | PREREQUISITE_UNMET |
| 9 | DS111 程序设计基础(专题2) | prereq, text | -0.054205 | CAPACITY_FULL |
| 10 | ROB108 智能控制 | prereq | -0.08565 | PREREQUISITE_UNMET |
| 11 | MED105 用户研究与体验 | prereq | -0.095695 | PREREQUISITE_UNMET |
| 12 | DS107 信息检索技术 | prereq, text | -0.11563 | PREREQUISITE_UNMET |
| 13 | MED106 虚拟现实技术 | prereq | -0.122778 | PREREQUISITE_UNMET |
| 14 | MED108 视觉计算 | prereq | -0.270528 | PREREQUISITE_UNMET |
| 15 | AI103 深度学习基础 | text, time | -0.270771 | PREREQUISITE_UNMET |
| 16 | AI102 机器学习导论 | text, time | -0.287021 | PREREQUISITE_UNMET |
| 17 | DS102 数据结构与算法 | prereq, text, time | -0.290242 | CAPACITY_FULL、ALREADY_COMPLETED |
| 18 | DS113 数据库系统(专题2) | prereq, text | -0.335648 | PREREQUISITE_UNMET |
| 19 | AI104 计算机视觉 | text | -0.376004 | PREREQUISITE_UNMET |
| 20 | ROB104 运动规划 | text | -0.379873 | PREREQUISITE_UNMET |
| 21 | DS101 程序设计基础 | text | -0.432656 | CAPACITY_FULL、ALREADY_COMPLETED |
| 22 | ROB106 人机交互 | prereq | -0.811528 | PREREQUISITE_UNMET、CAPACITY_FULL |

- 覆盖缺口：全部需求要素至少有一个候选覆盖。

## R014 / S014

- 状态：`ready`
- 兴趣：图论, 算法
- 目标课程：MATH106
- 已修课程：DS102, MATH105, MATH103, DS101, MATH102, MATH101
- 请求标记：AMBIGUOUS_TIME_EXPRESSION
- text 路：命中 26，选取 16，截断 10
- prereq 路：命中 34，选取 16，截断 18
- time 路：命中 0，选取 0，截断 0

| 排名 | 课程 | 来源 | 总分 | 冲突 |
|---:|---|---|---:|---|
| 1 | MATH114 离散数学(专题2) | prereq | 0.730267 | 无 |
| 2 | DS104 算法设计与分析 | prereq, text | 0.660936 | 无 |
| 3 | DS105 数据挖掘 | prereq | 0.575378 | 无 |
| 4 | DS103 数据库系统 | prereq | 0.555711 | 无 |
| 5 | MATH104 离散数学 | text | 0.553419 | 无 |
| 6 | DS107 信息检索技术 | prereq | 0.5456 | 无 |
| 7 | DS106 大数据分析 | prereq | 0.543975 | 无 |
| 8 | MATH111 高等数学(专题2) | text | 0.430774 | 无 |
| 9 | MATH106 图论与网络模型 | prereq, text | 0.357 | CAPACITY_FULL |
| 10 | MATH103 概率论与数理统计 | prereq, text | 0.169254 | ALREADY_COMPLETED |
| 11 | MATH102 线性代数 | prereq, text | 0.158619 | ALREADY_COMPLETED |
| 12 | MATH105 最优化方法 | text | 0.066024 | ALREADY_COMPLETED |
| 13 | MATH113 概率论与数理统计(专题2) | prereq, text | 0.007865 | CAPACITY_FULL |
| 14 | AI106 模式识别与智能系统 | prereq | -0.068733 | PREREQUISITE_UNMET |
| 15 | ROB105 嵌入式系统 | prereq | -0.07415 | PREREQUISITE_UNMET |
| 16 | ROB108 智能控制 | prereq | -0.10665 | PREREQUISITE_UNMET |
| 17 | ROB104 运动规划 | text | -0.301979 | PREREQUISITE_UNMET |
| 18 | DS108 数据可视化与叙事 | prereq | -0.350028 | PREREQUISITE_UNMET |
| 19 | MATH112 线性代数(专题2) | text | -0.356694 | PREREQUISITE_UNMET |
| 20 | MATH108 数学建模 | text | -0.357963 | PREREQUISITE_UNMET |
| 21 | DS102 数据结构与算法 | prereq, text | -0.395934 | CAPACITY_FULL、ALREADY_COMPLETED |
| 22 | DS101 程序设计基础 | text | -0.461479 | CAPACITY_FULL、ALREADY_COMPLETED |
| 23 | MATH101 高等数学 | text | -0.462664 | CAPACITY_FULL、ALREADY_COMPLETED |
| 24 | DS112 数据结构与算法(专题2) | prereq, text | -0.655934 | PREREQUISITE_UNMET、CAPACITY_FULL |
| 25 | DS111 程序设计基础(专题2) | text | -0.721479 | PREREQUISITE_UNMET、CAPACITY_FULL |

- 覆盖缺口：全部需求要素至少有一个候选覆盖。

## R015 / S015

- 状态：`ready`
- 兴趣：编译原理
- 目标课程：SYS108
- 已修课程：DS106, SYS102, MATH108, DS102, MATH105, MATH103, MATH104, DS101, SYS101, SYS106, MATH101
- 请求标记：无
- text 路：命中 48，选取 16，截断 32
- prereq 路：命中 39，选取 16，截断 23
- time 路：命中 5，选取 5，截断 0

| 排名 | 课程 | 来源 | 总分 | 冲突 |
|---:|---|---|---:|---|
| 1 | SYS108 编译原理 | prereq, text, time | 0.93025 | 无 |
| 2 | DS103 数据库系统 | prereq | 0.576711 | 无 |
| 3 | MATH102 线性代数 | prereq | 0.536267 | 无 |
| 4 | DS105 数据挖掘 | prereq | 0.533378 | 无 |
| 5 | DS104 算法设计与分析 | prereq | 0.521642 | 无 |
| 6 | MATH114 离散数学(专题2) | prereq, text | 0.514839 | 无 |
| 7 | SYS103 计算机网络 | text | 0.449127 | 无 |
| 8 | SYS104 分布式系统 | text | 0.411211 | 无 |
| 9 | SYS105 云计算技术 | text | 0.405794 | 无 |
| 10 | DS106 大数据分析 | prereq | 0.214975 | ALREADY_COMPLETED |
| 11 | MATH108 数学建模 | text | 0.16342 | ALREADY_COMPLETED |
| 12 | MATH103 概率论与数理统计 | prereq, text | 0.139561 | ALREADY_COMPLETED |
| 13 | SYS106 软件工程 | text | 0.124217 | ALREADY_COMPLETED |
| 14 | MATH104 离散数学 | text | 0.073637 | ALREADY_COMPLETED |
| 15 | MATH106 图论与网络模型 | prereq | 0.0256 | CAPACITY_FULL |
| 16 | DS112 数据结构与算法(专题2) | prereq, text | -0.018245 | CAPACITY_FULL |
| 17 | MATH113 概率论与数理统计(专题2) | prereq, text | -0.021828 | CAPACITY_FULL |
| 18 | SYS111 计算机系统导论(专题2) | text, time | -0.028269 | PREREQUISITE_UNMET |
| 19 | DS107 信息检索技术 | prereq | -0.0434 | PREREQUISITE_UNMET |
| 20 | AI106 模式识别与智能系统 | prereq | -0.047733 | PREREQUISITE_UNMET |
| 21 | ROB105 嵌入式系统 | prereq | -0.05315 | PREREQUISITE_UNMET |
| 22 | ROB108 智能控制 | prereq | -0.08565 | PREREQUISITE_UNMET |
| 23 | MED102 交互设计基础 | time | -0.137333 | PREREQUISITE_UNMET |
| 24 | SYS112 操作系统(专题2) | text | -0.145863 | PREREQUISITE_UNMET |
| 25 | AI104 计算机视觉 | time | -0.14925 | PREREQUISITE_UNMET |
| 26 | SYS101 计算机系统导论 | text, time | -0.299519 | CAPACITY_FULL、ALREADY_COMPLETED |
| 27 | DS102 数据结构与算法 | prereq, text | -0.368245 | CAPACITY_FULL、ALREADY_COMPLETED |
| 28 | SYS102 操作系统 | text | -0.404474 | CAPACITY_FULL、ALREADY_COMPLETED |

- 覆盖缺口：全部需求要素至少有一个候选覆盖。

## R016 / S016

- 状态：`ready`
- 兴趣：人工智能, 自然语言处理
- 目标课程：AI105
- 已修课程：AI101, DS107, AI102, MATH103, AI103, DS101, MATH102, AI104, MATH101
- 请求标记：无
- text 路：命中 33，选取 16，截断 17
- prereq 路：命中 41，选取 16，截断 25
- time 路：命中 25，选取 16，截断 9

| 排名 | 课程 | 来源 | 总分 | 冲突 |
|---:|---|---|---:|---|
| 1 | AI105 自然语言处理 | prereq, text, time | 0.910389 | 无 |
| 2 | AI107 推荐系统导论 | prereq, text, time | 0.682958 | 无 |
| 3 | AI108 强化学习基础 | prereq, time | 0.674475 | 无 |
| 4 | AI111 人工智能导论(专题2) | prereq, text, time | 0.667491 | 无 |
| 5 | MATH107 数值分析 | time | 0.667 | 无 |
| 6 | MATH114 离散数学(专题2) | time | 0.662667 | 无 |
| 7 | MATH105 最优化方法 | time | 0.651833 | 无 |
| 8 | DS106 大数据分析 | prereq, time | 0.644975 | 无 |
| 9 | MATH104 离散数学 | time | 0.603083 | 无 |
| 10 | DS103 数据库系统 | prereq | 0.576711 | 无 |
| 11 | DS105 数据挖掘 | prereq | 0.533378 | 无 |
| 12 | ROB101 机器人学导论 | text, time | 0.532555 | 无 |
| 13 | DS104 算法设计与分析 | prereq | 0.521642 | 无 |
| 14 | MED101 数字媒体导论 | text | 0.429169 | 无 |
| 15 | AI101 人工智能导论 | text, time | 0.353388 | ALREADY_COMPLETED |
| 16 | AI104 计算机视觉 | prereq, text, time | 0.321912 | ALREADY_COMPLETED |
| 17 | AI103 深度学习基础 | prereq, text | 0.220251 | ALREADY_COMPLETED |
| 18 | AI102 机器学习导论 | prereq, text | 0.210519 | ALREADY_COMPLETED |
| 19 | MATH102 线性代数 | prereq | 0.186267 | ALREADY_COMPLETED |
| 20 | DS107 信息检索技术 | prereq, text | 0.158251 | ALREADY_COMPLETED |
| 21 | MATH103 概率论与数理统计 | prereq, text | 0.130984 | ALREADY_COMPLETED |
| 22 | DS102 数据结构与算法 | prereq | 0.0256 | CAPACITY_FULL |
| 23 | MATH113 概率论与数理统计(专题2) | text | -0.067742 | CAPACITY_FULL |
| 24 | MED102 交互设计基础 | time | -0.137333 | PREREQUISITE_UNMET |
| 25 | MED104 游戏设计 | time | -0.167667 | PREREQUISITE_UNMET |
| 26 | MED107 三维建模与动画 | time | -0.17525 | PREREQUISITE_UNMET |
| 27 | AI106 模式识别与智能系统 | text, time | -0.278954 | PREREQUISITE_UNMET、ALREADY_COMPLETED |
| 28 | ROB111 机器人学导论(专题2) | text | -0.329498 | PREREQUISITE_UNMET |
| 29 | MED111 数字媒体导论(专题2) | text | -0.403331 | PREREQUISITE_UNMET |
| 30 | DS101 程序设计基础 | text | -0.437371 | CAPACITY_FULL、ALREADY_COMPLETED |
| 31 | DS112 数据结构与算法(专题2) | prereq | -0.5844 | PREREQUISITE_UNMET、CAPACITY_FULL |

- 覆盖缺口：全部需求要素至少有一个候选覆盖。

## R017 / S017

- 状态：`ready`
- 兴趣：线性代数
- 目标课程：MATH112
- 已修课程：DS106, MATH108, MATH105, MATH103, MATH104, DS101, MATH102, MATH101
- 请求标记：无
- text 路：命中 32，选取 16，截断 16
- prereq 路：命中 34，选取 16，截断 18
- time 路：命中 55，选取 16，截断 39

| 排名 | 课程 | 来源 | 总分 | 冲突 |
|---:|---|---|---:|---|
| 1 | MATH112 线性代数(专题2) | prereq, text | 0.890786 | 无 |
| 2 | DS103 数据库系统 | prereq, time | 0.621938 | 无 |
| 3 | DS107 信息检索技术 | prereq, time | 0.611827 | 无 |
| 4 | AI101 人工智能导论 | time | 0.60025 | 无 |
| 5 | DS105 数据挖掘 | prereq, time | 0.578605 | 无 |
| 6 | MATH114 离散数学(专题2) | prereq, text | 0.577684 | 无 |
| 7 | DS108 数据可视化与叙事 | time | 0.532 | 无 |
| 8 | MATH107 数值分析 | text | 0.513076 | 无 |
| 9 | MATH102 线性代数 | prereq, text | 0.417996 | ALREADY_COMPLETED |
| 10 | DS104 算法设计与分析 | prereq | 0.401642 | SCHEDULE_CONFLICT |
| 11 | MATH111 高等数学(专题2) | text | 0.354593 | SCHEDULE_CONFLICT |
| 12 | DS106 大数据分析 | prereq, time | 0.260202 | ALREADY_COMPLETED |
| 13 | MATH108 数学建模 | text | 0.21019 | ALREADY_COMPLETED |
| 14 | MATH103 概率论与数理统计 | prereq, text | 0.197028 | ALREADY_COMPLETED |
| 15 | MATH105 最优化方法 | text | 0.176579 | ALREADY_COMPLETED |
| 16 | MATH104 离散数学 | text | 0.127415 | ALREADY_COMPLETED |
| 17 | DS112 数据结构与算法(专题2) | prereq | 0.0886 | CAPACITY_FULL |
| 18 | DS102 数据结构与算法 | prereq, time | 0.070827 | CAPACITY_FULL |
| 19 | MATH113 概率论与数理统计(专题2) | prereq, text | 0.041017 | CAPACITY_FULL |
| 20 | MATH106 图论与网络模型 | prereq, text | 0.018686 | CAPACITY_FULL |
| 21 | AI106 模式识别与智能系统 | prereq, time | -0.002506 | PREREQUISITE_UNMET |
| 22 | ROB108 智能控制 | prereq | -0.02265 | PREREQUISITE_UNMET |
| 23 | SYS111 计算机系统导论(专题2) | text | -0.106674 | PREREQUISITE_UNMET |
| 24 | ROB105 嵌入式系统 | prereq | -0.17315 | PREREQUISITE_UNMET、SCHEDULE_CONFLICT |
| 25 | AI107 推荐系统导论 | time | -0.212286 | PREREQUISITE_UNMET |
| 26 | AI104 计算机视觉 | time | -0.22575 | PREREQUISITE_UNMET |
| 27 | AI105 自然语言处理 | time | -0.239111 | PREREQUISITE_UNMET |
| 28 | AI103 深度学习基础 | time | -0.242 | PREREQUISITE_UNMET |
| 29 | AI111 人工智能导论(专题2) | time | -0.244786 | PREREQUISITE_UNMET |
| 30 | AI102 机器学习导论 | time | -0.25825 | PREREQUISITE_UNMET |
| 31 | AI108 强化学习基础 | time | -0.276125 | PREREQUISITE_UNMET |
| 32 | ROB111 机器人学导论(专题2) | text | -0.340007 | PREREQUISITE_UNMET |
| 33 | DS101 程序设计基础 | text, time | -0.346953 | CAPACITY_FULL、ALREADY_COMPLETED |
| 34 | MATH101 高等数学 | text | -0.547809 | CAPACITY_FULL、SCHEDULE_CONFLICT、ALREADY_COMPLETED |
| 35 | DS111 程序设计基础(专题2) | text | -0.623796 | PREREQUISITE_UNMET、CAPACITY_FULL |

- 覆盖缺口：全部需求要素至少有一个候选覆盖。

## R018 / S018

- 状态：`ready`
- 兴趣：高等数学
- 目标课程：MATH111
- 已修课程：DS102, MATH105, MATH103, DS101, MATH101
- 请求标记：无
- text 路：命中 28，选取 16，截断 12
- prereq 路：命中 34，选取 16，截断 18
- time 路：命中 55，选取 16，截断 39

| 排名 | 课程 | 来源 | 总分 | 冲突 |
|---:|---|---|---:|---|
| 1 | MATH111 高等数学(专题2) | prereq, text | 0.942438 | 无 |
| 2 | DS103 数据库系统 | prereq, time | 0.621938 | 无 |
| 3 | DS106 大数据分析 | prereq, time | 0.610202 | 无 |
| 4 | AI101 人工智能导论 | time | 0.60025 | 无 |
| 5 | MATH102 线性代数 | prereq | 0.599267 | 无 |
| 6 | DS105 数据挖掘 | prereq, time | 0.578605 | 无 |
| 7 | MATH114 离散数学(专题2) | prereq, text | 0.559695 | 无 |
| 8 | DS104 算法设计与分析 | prereq, text, time | 0.523755 | 无 |
| 9 | MATH103 概率论与数理统计 | prereq, text | 0.201202 | ALREADY_COMPLETED |
| 10 | MATH105 最优化方法 | text | 0.164705 | ALREADY_COMPLETED |
| 11 | MATH106 图论与网络模型 | prereq | 0.0886 | CAPACITY_FULL |
| 12 | MATH113 概率论与数理统计(专题2) | prereq, text | 0.047613 | CAPACITY_FULL |
| 13 | ROB105 嵌入式系统 | prereq | 0.00985 | PREREQUISITE_UNMET |
| 14 | DS107 信息检索技术 | prereq, time | 0.001827 | PREREQUISITE_UNMET |
| 15 | AI106 模式识别与智能系统 | prereq, time | -0.002506 | PREREQUISITE_UNMET |
| 16 | ROB108 智能控制 | prereq | -0.02265 | PREREQUISITE_UNMET |
| 17 | MATH108 数学建模 | text | -0.06276 | PREREQUISITE_UNMET |
| 18 | MATH101 高等数学 | text, time | -0.114183 | CAPACITY_FULL、ALREADY_COMPLETED |
| 19 | AI107 推荐系统导论 | time | -0.212286 | PREREQUISITE_UNMET |
| 20 | DS113 数据库系统(专题2) | time | -0.224667 | PREREQUISITE_UNMET |
| 21 | AI104 计算机视觉 | time | -0.22575 | PREREQUISITE_UNMET |
| 22 | AI105 自然语言处理 | time | -0.239111 | PREREQUISITE_UNMET |
| 23 | AI108 强化学习基础 | time | -0.276125 | PREREQUISITE_UNMET |
| 24 | SYS111 计算机系统导论(专题2) | text | -0.289436 | PREREQUISITE_UNMET |
| 25 | AI111 人工智能导论(专题2) | text, time | -0.296536 | PREREQUISITE_UNMET |
| 26 | MATH112 线性代数(专题2) | text | -0.3289 | PREREQUISITE_UNMET |
| 27 | ROB111 机器人学导论(专题2) | text | -0.33277 | PREREQUISITE_UNMET |
| 28 | DS101 程序设计基础 | text, time | -0.340806 | CAPACITY_FULL、ALREADY_COMPLETED |
| 29 | DS102 数据结构与算法 | prereq, text | -0.487964 | CAPACITY_FULL、SCHEDULE_CONFLICT、ALREADY_COMPLETED |
| 30 | DS111 程序设计基础(专题2) | text, time | -0.592449 | PREREQUISITE_UNMET、CAPACITY_FULL |
| 31 | DS112 数据结构与算法(专题2) | prereq, text | -0.740164 | PREREQUISITE_UNMET、CAPACITY_FULL、SCHEDULE_CONFLICT |

- 覆盖缺口：全部需求要素至少有一个候选覆盖。

## R019 / S019

- 状态：`ready`
- 兴趣：大数据
- 目标课程：DS108
- 已修课程：DS107, DS106, DS103, DS102, MATH105, MATH103, DS101, DS104, MATH102, MATH101
- 请求标记：无
- text 路：命中 42，选取 16，截断 26
- prereq 路：命中 34，选取 16，截断 18
- time 路：命中 5，选取 5，截断 0

| 排名 | 课程 | 来源 | 总分 | 冲突 |
|---:|---|---|---:|---|
| 1 | DS108 数据可视化与叙事 | prereq, text, time | 0.8815 | 无 |
| 2 | MATH114 离散数学(专题2) | prereq | 0.562267 | 无 |
| 3 | DS105 数据挖掘 | prereq, text | 0.461148 | 无 |
| 4 | DS106 大数据分析 | prereq, text | 0.362321 | ALREADY_COMPLETED |
| 5 | DS103 数据库系统 | prereq, text | 0.161757 | ALREADY_COMPLETED |
| 6 | DS107 信息检索技术 | prereq, text | 0.152382 | ALREADY_COMPLETED |
| 7 | MATH103 概率论与数理统计 | prereq, text | 0.121982 | ALREADY_COMPLETED |
| 8 | DS104 算法设计与分析 | prereq, text | 0.121454 | ALREADY_COMPLETED |
| 9 | MATH102 线性代数 | prereq, text | 0.113983 | ALREADY_COMPLETED |
| 10 | MATH105 最优化方法 | text | 0.082186 | ALREADY_COMPLETED |
| 11 | DS112 数据结构与算法(专题2) | prereq, text, time | 0.059758 | CAPACITY_FULL |
| 12 | MATH106 图论与网络模型 | prereq | 0.0256 | CAPACITY_FULL |
| 13 | MATH113 概率论与数理统计(专题2) | prereq, text | -0.039407 | CAPACITY_FULL |
| 14 | AI106 模式识别与智能系统 | prereq | -0.047733 | PREREQUISITE_UNMET |
| 15 | ROB105 嵌入式系统 | prereq | -0.05315 | PREREQUISITE_UNMET |
| 16 | DS111 程序设计基础(专题2) | text | -0.082656 | CAPACITY_FULL |
| 17 | ROB108 智能控制 | prereq | -0.08565 | PREREQUISITE_UNMET |
| 18 | AI103 深度学习基础 | time | -0.1655 | PREREQUISITE_UNMET |
| 19 | AI102 机器学习导论 | time | -0.18175 | PREREQUISITE_UNMET |
| 20 | DS102 数据结构与算法 | prereq, text, time | -0.290242 | CAPACITY_FULL、ALREADY_COMPLETED |
| 21 | DS113 数据库系统(专题2) | text | -0.356823 | PREREQUISITE_UNMET |
| 22 | ROB104 运动规划 | text | -0.368615 | PREREQUISITE_UNMET |
| 23 | DS101 程序设计基础 | text | -0.432656 | CAPACITY_FULL、ALREADY_COMPLETED |

- 覆盖缺口：全部需求要素至少有一个候选覆盖。

## R020 / S020

- 状态：`ready`
- 兴趣：信息检索
- 目标课程：DS107
- 已修课程：MATH106, DS106, DS103, DS102, MATH105, MATH103, MATH104, DS101, MATH102, MATH101
- 请求标记：无
- text 路：命中 38，选取 16，截断 22
- prereq 路：命中 34，选取 16，截断 18
- time 路：命中 55，选取 16，截断 39

| 排名 | 课程 | 来源 | 总分 | 冲突 |
|---:|---|---|---:|---|
| 1 | DS107 信息检索技术 | prereq, text, time | 0.920875 | 无 |
| 2 | AI101 人工智能导论 | time | 0.60025 | 无 |
| 3 | MATH114 离散数学(专题2) | prereq, text | 0.583927 | 无 |
| 4 | DS105 数据挖掘 | prereq, time | 0.578605 | 无 |
| 5 | DS104 算法设计与分析 | prereq, time | 0.566869 | 无 |
| 6 | MATH108 数学建模 | text | 0.539532 | 无 |
| 7 | DS108 数据可视化与叙事 | prereq | 0.533972 | 无 |
| 8 | MATH111 高等数学(专题2) | text | 0.527379 | 无 |
| 9 | DS103 数据库系统 | prereq, time | 0.271938 | ALREADY_COMPLETED |
| 10 | DS106 大数据分析 | prereq, time | 0.260202 | ALREADY_COMPLETED |
| 11 | MATH103 概率论与数理统计 | prereq, text | 0.198691 | ALREADY_COMPLETED |
| 12 | MATH102 线性代数 | prereq, text | 0.187241 | ALREADY_COMPLETED |
| 13 | MATH105 最优化方法 | text | 0.162864 | ALREADY_COMPLETED |
| 14 | MATH104 离散数学 | text | 0.146783 | ALREADY_COMPLETED |
| 15 | DS112 数据结构与算法(专题2) | prereq, text | 0.040453 | CAPACITY_FULL |
| 16 | MATH113 概率论与数理统计(专题2) | prereq, text | 0.037302 | CAPACITY_FULL |
| 17 | ROB105 嵌入式系统 | prereq | 0.00985 | PREREQUISITE_UNMET |
| 18 | AI106 模式识别与智能系统 | prereq, time | -0.002506 | PREREQUISITE_UNMET |
| 19 | ROB108 智能控制 | prereq | -0.02265 | PREREQUISITE_UNMET |
| 20 | AI107 推荐系统导论 | time | -0.212286 | PREREQUISITE_UNMET |
| 21 | AI104 计算机视觉 | time | -0.22575 | PREREQUISITE_UNMET |
| 22 | AI103 深度学习基础 | time | -0.242 | PREREQUISITE_UNMET |
| 23 | AI111 人工智能导论(专题2) | time | -0.244786 | PREREQUISITE_UNMET |
| 24 | AI102 机器学习导论 | time | -0.25825 | PREREQUISITE_UNMET |
| 25 | AI108 强化学习基础 | time | -0.276125 | PREREQUISITE_UNMET |
| 26 | AI105 自然语言处理 | text, time | -0.283651 | PREREQUISITE_UNMET |
| 27 | DS102 数据结构与算法 | prereq, text, time | -0.307285 | CAPACITY_FULL、ALREADY_COMPLETED |
| 28 | MATH112 线性代数(专题2) | text | -0.32299 | PREREQUISITE_UNMET |
| 29 | DS101 程序设计基础 | text, time | -0.349114 | CAPACITY_FULL、ALREADY_COMPLETED |
| 30 | MATH101 高等数学 | text | -0.366058 | CAPACITY_FULL、ALREADY_COMPLETED |
| 31 | MATH106 图论与网络模型 | prereq, text | -0.46474 | CAPACITY_FULL、SCHEDULE_CONFLICT、ALREADY_COMPLETED |

- 覆盖缺口：全部需求要素至少有一个候选覆盖。

## R021 / S021

- 状态：`ready`
- 兴趣：机器人
- 目标课程：ROB107
- 已修课程：ROB105, ROB102, DS103, DS102, MATH105, ROB101, ROB103, MATH103, DS101, MATH102, MATH101
- 请求标记：无
- text 路：命中 40，选取 16，截断 24
- prereq 路：命中 38，选取 16，截断 22
- time 路：命中 25，选取 16，截断 9

| 排名 | 课程 | 来源 | 总分 | 冲突 |
|---:|---|---|---:|---|
| 1 | AI101 人工智能导论 | time | 0.67675 | 无 |
| 2 | ROB108 智能控制 | text | 0.672989 | 无 |
| 3 | MATH107 数值分析 | time | 0.667 | 无 |
| 4 | ROB104 运动规划 | text | 0.655956 | 无 |
| 5 | DS106 大数据分析 | prereq, time | 0.644975 | 无 |
| 6 | MATH114 离散数学(专题2) | prereq, time | 0.642267 | 无 |
| 7 | MATH104 离散数学 | time | 0.603083 | 无 |
| 8 | DS107 信息检索技术 | prereq | 0.5666 | 无 |
| 9 | DS105 数据挖掘 | prereq | 0.533378 | 无 |
| 10 | DS104 算法设计与分析 | prereq | 0.521642 | 无 |
| 11 | ROB103 机器人感知 | prereq, text | 0.41155 | ALREADY_COMPLETED |
| 12 | ROB107 自主系统 | prereq, text | 0.399 | CAPACITY_FULL |
| 13 | ROB101 机器人学导论 | text, time | 0.39316 | ALREADY_COMPLETED |
| 14 | ROB105 嵌入式系统 | text | 0.344192 | ALREADY_COMPLETED |
| 15 | MATH105 最优化方法 | text, time | 0.209066 | ALREADY_COMPLETED |
| 16 | MATH102 线性代数 | prereq | 0.186267 | ALREADY_COMPLETED |
| 17 | DS103 数据库系统 | prereq, text | 0.161522 | ALREADY_COMPLETED |
| 18 | MATH103 概率论与数理统计 | prereq, text | 0.132156 | ALREADY_COMPLETED |
| 19 | AI106 模式识别与智能系统 | prereq, time | 0.032267 | PREREQUISITE_UNMET |
| 20 | MATH106 图论与网络模型 | prereq | 0.0256 | CAPACITY_FULL |
| 21 | MATH113 概率论与数理统计(专题2) | prereq, text | -0.029233 | CAPACITY_FULL |
| 22 | ROB111 机器人学导论(专题2) | text | -0.10689 | PREREQUISITE_UNMET |
| 23 | ROB102 控制原理 | prereq, text | -0.115844 | CAPACITY_FULL、ALREADY_COMPLETED |
| 24 | AI107 推荐系统导论 | time | -0.135786 | PREREQUISITE_UNMET |
| 25 | MED102 交互设计基础 | time | -0.137333 | PREREQUISITE_UNMET |
| 26 | AI104 计算机视觉 | time | -0.14925 | PREREQUISITE_UNMET |
| 27 | AI105 自然语言处理 | time | -0.162611 | PREREQUISITE_UNMET |
| 28 | MED104 游戏设计 | time | -0.167667 | PREREQUISITE_UNMET |
| 29 | AI111 人工智能导论(专题2) | time | -0.168286 | PREREQUISITE_UNMET |
| 30 | MED107 三维建模与动画 | time | -0.17525 | PREREQUISITE_UNMET |
| 31 | AI108 强化学习基础 | time | -0.199625 | PREREQUISITE_UNMET |
| 32 | DS113 数据库系统(专题2) | text | -0.357215 | PREREQUISITE_UNMET |
| 33 | DS102 数据结构与算法 | prereq, text | -0.373634 | CAPACITY_FULL、ALREADY_COMPLETED |
| 34 | ROB106 人机交互 | text | -0.485066 | PREREQUISITE_UNMET、CAPACITY_FULL |
| 35 | DS112 数据结构与算法(专题2) | prereq, text | -0.633634 | PREREQUISITE_UNMET、CAPACITY_FULL |

- 覆盖缺口：全部需求要素至少有一个候选覆盖。

## R022 / S022

- 状态：`ready`
- 兴趣：数据库
- 目标课程：DS113
- 已修课程：DS106, DS103, DS105, DS102, MATH103, MATH104, MATH114, DS101, DS111, DS104, MATH102, MATH101
- 请求标记：无
- text 路：命中 45，选取 16，截断 29
- prereq 路：命中 34，选取 16，截断 18
- time 路：命中 0，选取 0，截断 0

| 排名 | 课程 | 来源 | 总分 | 冲突 |
|---:|---|---|---:|---|
| 1 | DS113 数据库系统(专题2) | prereq, text | 0.861833 | 无 |
| 2 | DS107 信息检索技术 | prereq | 0.5666 | 无 |
| 3 | MATH108 数学建模 | text | 0.474494 | 无 |
| 4 | DS103 数据库系统 | prereq, text | 0.392601 | ALREADY_COMPLETED |
| 5 | DS106 大数据分析 | prereq | 0.214975 | ALREADY_COMPLETED |
| 6 | MATH114 离散数学(专题2) | prereq, text | 0.175007 | ALREADY_COMPLETED |
| 7 | MATH103 概率论与数理统计 | prereq, text | 0.142389 | ALREADY_COMPLETED |
| 8 | DS104 算法设计与分析 | prereq, text | 0.132819 | ALREADY_COMPLETED |
| 9 | MATH102 线性代数 | prereq, text | 0.130099 | ALREADY_COMPLETED |
| 10 | DS105 数据挖掘 | prereq, text | 0.122249 | ALREADY_COMPLETED |
| 11 | MATH104 离散数学 | text | 0.07835 | ALREADY_COMPLETED |
| 12 | MATH106 图论与网络模型 | prereq | 0.0256 | CAPACITY_FULL |
| 13 | DS112 数据结构与算法(专题2) | prereq, text | -0.007051 | CAPACITY_FULL |
| 14 | MATH113 概率论与数理统计(专题2) | prereq, text | -0.01166 | CAPACITY_FULL |
| 15 | AI106 模式识别与智能系统 | prereq | -0.047733 | PREREQUISITE_UNMET |
| 16 | ROB105 嵌入式系统 | prereq | -0.05315 | PREREQUISITE_UNMET |
| 17 | ROB108 智能控制 | prereq | -0.08565 | PREREQUISITE_UNMET |
| 18 | MATH111 高等数学(专题2) | text | -0.313724 | PREREQUISITE_UNMET |
| 19 | MATH112 线性代数(专题2) | text | -0.363994 | PREREQUISITE_UNMET |
| 20 | DS102 数据结构与算法 | prereq, text | -0.364391 | CAPACITY_FULL、ALREADY_COMPLETED |
| 21 | DS111 程序设计基础(专题2) | text | -0.415995 | CAPACITY_FULL、ALREADY_COMPLETED |
| 22 | MATH101 高等数学 | text | -0.419395 | CAPACITY_FULL、ALREADY_COMPLETED |

- 覆盖缺口：发现 1 个需求要素没有任何候选覆盖。
  - `TIME-1` 偏好时段：周六 下午：没有任何召回候选命中该要素。

## R023 / S023

- 状态：`ready`
- 兴趣：操作系统
- 目标课程：SYS111
- 已修课程：DS106, SYS102, MATH108, DS102, MATH103, MATH104, DS101, DS111, MATH102, SYS101, SYS103, MATH101
- 请求标记：无
- text 路：命中 52，选取 16，截断 36
- prereq 路：命中 39，选取 16，截断 23
- time 路：命中 5，选取 5，截断 0

| 排名 | 课程 | 来源 | 总分 | 冲突 |
|---:|---|---|---:|---|
| 1 | SYS111 计算机系统导论(专题2) | prereq, text, time | 0.93025 | 无 |
| 2 | SYS108 编译原理 | time | 0.65725 | 无 |
| 3 | DS103 数据库系统 | prereq | 0.576711 | 无 |
| 4 | DS107 信息检索技术 | prereq | 0.5666 | 无 |
| 5 | DS105 数据挖掘 | prereq | 0.533378 | 无 |
| 6 | MATH114 离散数学(专题2) | prereq, text | 0.533243 | 无 |
| 7 | DS104 算法设计与分析 | prereq | 0.521642 | 无 |
| 8 | SYS106 软件工程 | text | 0.469709 | 无 |
| 9 | MATH112 线性代数(专题2) | text | 0.448767 | 无 |
| 10 | DS106 大数据分析 | prereq | 0.214975 | ALREADY_COMPLETED |
| 11 | MATH108 数学建模 | text | 0.181155 | ALREADY_COMPLETED |
| 12 | MATH103 概率论与数理统计 | prereq, text | 0.150257 | ALREADY_COMPLETED |
| 13 | MATH102 线性代数 | prereq, text | 0.137387 | ALREADY_COMPLETED |
| 14 | ROB105 嵌入式系统 | prereq | 0.13585 | PREREQUISITE_UNMET |
| 15 | SYS103 计算机网络 | text | 0.120498 | ALREADY_COMPLETED |
| 16 | SYS112 操作系统(专题2) | text | 0.095488 | PREREQUISITE_UNMET |
| 17 | MATH104 离散数学 | text | 0.091463 | ALREADY_COMPLETED |
| 18 | MATH106 图论与网络模型 | prereq | 0.0256 | CAPACITY_FULL |
| 19 | MATH113 概率论与数理统计(专题2) | prereq, text | -0.003424 | CAPACITY_FULL |
| 20 | DS112 数据结构与算法(专题2) | prereq, text | -0.01068 | CAPACITY_FULL |
| 21 | AI106 模式识别与智能系统 | prereq | -0.047733 | PREREQUISITE_UNMET |
| 22 | SYS101 计算机系统导论 | text, time | -0.07192 | CAPACITY_FULL、ALREADY_COMPLETED |
| 23 | ROB108 智能控制 | prereq | -0.08565 | PREREQUISITE_UNMET |
| 24 | MED102 交互设计基础 | time | -0.137333 | PREREQUISITE_UNMET |
| 25 | AI104 计算机视觉 | time | -0.14925 | PREREQUISITE_UNMET |
| 26 | SYS102 操作系统 | text | -0.153678 | CAPACITY_FULL、ALREADY_COMPLETED |
| 27 | MATH111 高等数学(专题2) | text | -0.301033 | PREREQUISITE_UNMET |
| 28 | DS102 数据结构与算法 | prereq, text | -0.368388 | CAPACITY_FULL、ALREADY_COMPLETED |

- 覆盖缺口：全部需求要素至少有一个候选覆盖。

## R024 / S024

- 状态：`ready`
- 兴趣：高等数学
- 目标课程：MATH108
- 已修课程：DS107, DS103, DS102, MATH103, MATH104, DS101, DS104, MATH102, MATH101
- 请求标记：无
- text 路：命中 43，选取 16，截断 27
- prereq 路：命中 34，选取 16，截断 18
- time 路：命中 55，选取 16，截断 39

| 排名 | 课程 | 来源 | 总分 | 冲突 |
|---:|---|---|---:|---|
| 1 | MATH108 数学建模 | prereq, text | 0.942889 | 无 |
| 2 | DS106 大数据分析 | prereq, time | 0.610202 | 无 |
| 3 | AI101 人工智能导论 | time | 0.60025 | 无 |
| 4 | DS105 数据挖掘 | prereq, time | 0.578605 | 无 |
| 5 | MATH114 离散数学(专题2) | prereq, text | 0.575425 | 无 |
| 6 | DS103 数据库系统 | prereq, text, time | 0.237057 | ALREADY_COMPLETED |
| 7 | DS107 信息检索技术 | prereq, text, time | 0.227801 | ALREADY_COMPLETED |
| 8 | MATH103 概率论与数理统计 | prereq, text | 0.200148 | ALREADY_COMPLETED |
| 9 | DS104 算法设计与分析 | prereq, text, time | 0.199157 | ALREADY_COMPLETED |
| 10 | MATH102 线性代数 | prereq, text | 0.188145 | ALREADY_COMPLETED |
| 11 | MATH104 离散数学 | text | 0.132615 | ALREADY_COMPLETED |
| 12 | MATH106 图论与网络模型 | prereq | 0.0886 | CAPACITY_FULL |
| 13 | MATH113 概率论与数理统计(专题2) | prereq, text | 0.038759 | CAPACITY_FULL |
| 14 | ROB105 嵌入式系统 | prereq | 0.00985 | PREREQUISITE_UNMET |
| 15 | AI106 模式识别与智能系统 | prereq, time | -0.002506 | PREREQUISITE_UNMET |
| 16 | ROB108 智能控制 | prereq | -0.02265 | PREREQUISITE_UNMET |
| 17 | MATH111 高等数学(专题2) | text | -0.045927 | PREREQUISITE_UNMET |
| 18 | MATH101 高等数学 | text, time | -0.129413 | CAPACITY_FULL、ALREADY_COMPLETED |
| 19 | AI107 推荐系统导论 | time | -0.212286 | PREREQUISITE_UNMET |
| 20 | AI104 计算机视觉 | time | -0.22575 | PREREQUISITE_UNMET |
| 21 | AI105 自然语言处理 | time | -0.239111 | PREREQUISITE_UNMET |
| 22 | AI111 人工智能导论(专题2) | time | -0.244786 | PREREQUISITE_UNMET |
| 23 | DS113 数据库系统(专题2) | text, time | -0.260787 | PREREQUISITE_UNMET |
| 24 | AI108 强化学习基础 | time | -0.276125 | PREREQUISITE_UNMET |
| 25 | DS101 程序设计基础 | text, time | -0.33662 | CAPACITY_FULL、ALREADY_COMPLETED |
| 26 | DS102 数据结构与算法 | prereq, text | -0.47982 | CAPACITY_FULL、SCHEDULE_CONFLICT、ALREADY_COMPLETED |
| 27 | DS111 程序设计基础(专题2) | text, time | -0.59662 | PREREQUISITE_UNMET、CAPACITY_FULL |
| 28 | DS112 数据结构与算法(专题2) | prereq, text | -0.73982 | PREREQUISITE_UNMET、CAPACITY_FULL、SCHEDULE_CONFLICT |

- 覆盖缺口：全部需求要素至少有一个候选覆盖。
