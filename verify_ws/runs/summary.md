# 宠物健康蒸馏实验摘要报告

## 1. 词表对齐
- 教师词表 30 词 / 学生词表 32 词
- 重合词 20，特殊符号 4，学生独有 8，教师独有 6
- 训练语料位置总数 565：对齐 417（73.81%），学生独有（无教师目标）148（26.19%）
- 概率质量：被裁剪（教师独有）均值 0.207691/位置，重归一化前剩余质量均值 0.792309

## 2. 训练运行
| 运行 | 温度方案 | 配比 | 轮数 | 首轮损失 | 末轮损失 |
| --- | --- | --- | --- | --- | --- |
| pretrain_general | [1.0] | 0.0 | 25 | 0.413537 | 0.009560 |
| verify_full | [2.0] | 0.6 | 3 | 0.151838 | 0.087234 |
| verify_main | [2.0] | 0.6 | 3 | 0.151838 | 0.087234 |
| verify_part | [2.0] | 0.6 | 3 | 0.151838 | 0.087234 |
| verify_repeat | [2.0] | 0.6 | 3 | 0.151838 | 0.087234 |

## 3. 留出集评估（领域增益 / 通用遗忘）
| 运行 | 温度 | 配比 | 领域损失 前→后 | 通用损失 前→后 | 领域增益 | 通用遗忘 |
| --- | --- | --- | --- | --- | --- | --- |
| verify_full | 2.0 | 0.6 | 0.367219 → 0.162293 | 0.024808 → 0.019640 | 0.204927 | -0.005169 |
| verify_main | 2.0 | 0.6 | 0.367219 → 0.162293 | 0.024808 → 0.019640 | 0.204927 | -0.005169 |
| verify_repeat | 2.0 | 0.6 | 0.367219 → 0.162293 | 0.024808 → 0.019640 | 0.204927 | -0.005169 |

## 4. 按温度 / 配比分组对比
| 温度 | 配比 | 运行数 | 领域增益均值 | 通用遗忘均值 |
| --- | --- | --- | --- | --- |
| 2.0 | 0.6 | 3 | 0.204927 | -0.005169 |

## 5. 记录文件
- vocabs: `verify_ws/data/vocabs.json`
- corpus: `verify_ws/data/corpus.json`
- teacher: `verify_ws/data/teacher.npz`
- student_init: `verify_ws/data/student_init.npz`
- vocab_map: `verify_ws/runs/vocab_map.json`
- alignment_report: `verify_ws/runs/alignment_report.json`
- runs: `verify_ws/runs`
- eval_report: `verify_ws/runs/eval_report.json`
- summary: `verify_ws/runs/summary.md`
