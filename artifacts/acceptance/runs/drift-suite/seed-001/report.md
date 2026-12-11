# 鱼苗短轨迹活动比例复核报告

- 台账：`/home/liang/feedback/uid42a8691e-default-1356/work/drift-suite/seed-001/ledger.txt`
- 记录行数：43126；处理耗时：4.23 ms；吞吐：10191973 行/秒；峰值 RSS：20.8 MiB

## 一致性底线

- 与逐池活动个体计数事实的活动数差合计：0；鱼只总数差合计：0；不一致池次：0
- 两口径最大逐池差值：0.000 个百分点（界限 1.5）
- 四种口径/处置组合的次序反转：池时段 0、池级 0（均须为 0）
- 保留的全程零活动池-鱼个体：3626；单轨迹池-鱼个体：0；分母鱼只-池次合计：7316
- 去重重复行：142；不可采信完整性异常段：274；整段缺测时段：2；不可采信池时段占比：6.94%（上限 20%）

## 漂移归属

- 首现池：`P02`；起始轨迹段序号：8
- 检出池：P02(seg≥8,Δ=0.741) 

## 逐池逐时段裁定

| 池 | 时段 | 鱼总数 | 活动数 | 规范比例 | fish/mask | fish/strict | pool/mask | pool/strict | 最大口径差pp | 裁定 | 处置 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| P01 | T01 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T02 | 48 | 8 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T03 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T04 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T05 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T06 | 52 | 3 | 5.77% | 5.77% | 5.77% | 5.77% | 5.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T01 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P02 | T02 | 49 | 15 | 30.61% | 30.61% | 30.61% | 30.61% | 30.61% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P02 | T03 | 54 | 54 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P02 | T04 | 51 | 50 | 98.04% | 98.04% | 98.04% | 98.04% | 98.04% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P02 | T05 | 48 | 47 | 97.92% | 97.92% | 97.92% | 97.92% | 97.92% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P02 | T06 | 53 | 53 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T01 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T02 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T03 | 55 | 2 | 3.64% | 3.64% | 3.64% | 3.64% | 3.64% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T04 | 52 | 9 | 17.31% | 17.31% | 17.31% | 17.31% | 17.31% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T05 | 49 | 9 | 18.37% | 18.37% | 18.37% | 18.37% | 18.37% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T06 | 54 | 8 | 14.81% | 14.81% | 14.81% | 14.81% | 14.81% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T01 | 54 | 2 | 3.70% | 3.70% | 3.70% | 3.70% | 3.70% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T02 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T03 | 48 | 9 | 18.75% | 18.75% | 18.75% | 18.75% | 18.75% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T04 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T05 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T06 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T01 | 55 | 9 | 16.36% | 16.36% | 16.36% | 16.36% | 16.36% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T02 | 52 | 9 | 17.31% | 17.31% | 17.31% | 17.31% | 17.31% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T03 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T04 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T05 | 51 | 10 | 19.61% | 19.61% | 19.61% | 19.61% | 19.61% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T06 | 48 | 2 | 4.17% | 4.17% | 4.17% | 4.17% | 4.17% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T01 | 48 | 9 | 18.75% | 18.75% | 18.75% | 18.75% | 18.75% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T02 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T03 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T04 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T05 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T06 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T01 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T02 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T03 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T04 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T05 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T06 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T01 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T02 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T03 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T04 | 49 | 11 | 22.45% | 22.45% | 22.45% | 22.45% | 22.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T05 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T06 | 51 | 3 | 5.88% | 5.88% | 5.88% | 5.88% | 5.88% | 0.00 | INADMISSIBLE | RECOLLECT |
| P09 | T01 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T02 | 48 | 8 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T03 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T04 | 50 | 2 | 4.00% | 4.00% | 4.00% | 4.00% | 4.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T05 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T06 | 52 | 3 | 5.77% | 5.77% | 5.77% | 5.77% | 5.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T01 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T02 | 49 | 10 | 20.41% | 20.41% | 20.41% | 20.41% | 20.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T03 | 54 | 12 | 22.22% | 22.22% | 22.22% | 22.22% | 22.22% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T04 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T05 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T06 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T01 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | INADMISSIBLE | RECOLLECT |
| P11 | T02 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T03 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T04 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T05 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T06 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T01 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T02 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T03 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T04 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T05 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P12 | T06 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T01 | 55 | 10 | 18.18% | 18.18% | 18.18% | 18.18% | 18.18% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T02 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T03 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T04 | 54 | 2 | 3.70% | 3.70% | 3.70% | 3.70% | 3.70% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T05 | 51 | 3 | 5.88% | 5.88% | 5.88% | 5.88% | 5.88% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T06 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T01 | 48 | 2 | 4.17% | 4.17% | 4.17% | 4.17% | 4.17% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T02 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T03 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T04 | 55 | 9 | 16.36% | 16.36% | 16.36% | 16.36% | 16.36% | 0.00 | INADMISSIBLE | RECOLLECT |
| P14 | T05 | 52 | 9 | 17.31% | 17.31% | 17.31% | 17.31% | 17.31% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T06 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T01 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T02 | 54 | 1 | 1.85% | 1.85% | 1.85% | 1.85% | 1.85% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T03 | 51 | 2 | 3.92% | 3.92% | 3.92% | 3.92% | 3.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T04 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T05 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T06 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T01 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T02 | 55 | 10 | 18.18% | 18.18% | 18.18% | 18.18% | 18.18% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T03 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T04 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T05 | 54 | 9 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T06 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T01 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T02 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T03 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | INADMISSIBLE | RECOLLECT |
| P17 | T04 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T05 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T06 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T01 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T02 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T03 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T04 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T05 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T06 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T01 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T02 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P19 | T03 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T04 | 52 | 3 | 5.77% | 5.77% | 5.77% | 5.77% | 5.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T05 | 49 | 2 | 4.08% | 4.08% | 4.08% | 4.08% | 4.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T06 | 54 | 2 | 3.70% | 3.70% | 3.70% | 3.70% | 3.70% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T01 | 54 | 9 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T02 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T03 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T04 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T05 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P20 | T06 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T01 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T02 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T03 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T04 | 54 | 2 | 3.70% | 3.70% | 3.70% | 3.70% | 3.70% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T05 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T06 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T01 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T02 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | INADMISSIBLE | RECOLLECT |
| P22 | T03 | 50 | 12 | 24.00% | 24.00% | 24.00% | 24.00% | 24.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T04 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T05 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T06 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T01 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T02 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T03 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T04 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T05 | 53 | 2 | 3.77% | 3.77% | 3.77% | 3.77% | 3.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T06 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T01 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T02 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T03 | 52 | 3 | 5.77% | 5.77% | 5.77% | 5.77% | 5.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T04 | 49 | 2 | 4.08% | 4.08% | 4.08% | 4.08% | 4.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T05 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T06 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |

## 重采/复核范围清单

- `P02` / `T01` [DRIFT_REVIEW] 参与比较比例 7.69%（活动 4/52）；需复核轨迹段序号范围 [8, 12]
    - 依据：活动比例随观测时长漂移：首现池 P02，起始轨迹段序号 8，效应 74.06 个百分点
- `P02` / `T02` [DRIFT_REVIEW] 参与比较比例 30.61%（活动 15/49）；需复核轨迹段序号范围 [8, 24]
    - 依据：活动比例随观测时长漂移：首现池 P02，起始轨迹段序号 8，效应 74.06 个百分点
- `P02` / `T03` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 54/54）；需复核轨迹段序号范围 [8, 36]
    - 依据：活动比例随观测时长漂移：首现池 P02，起始轨迹段序号 8，效应 74.06 个百分点
- `P02` / `T04` [DRIFT_REVIEW] 参与比较比例 98.04%（活动 50/51）；需复核轨迹段序号范围 [8, 48]
    - 依据：活动比例随观测时长漂移：首现池 P02，起始轨迹段序号 8，效应 74.06 个百分点
- `P02` / `T05` [DRIFT_REVIEW] 参与比较比例 97.92%（活动 47/48）；需复核轨迹段序号范围 [8, 60]
    - 依据：活动比例随观测时长漂移：首现池 P02，起始轨迹段序号 8，效应 74.06 个百分点
- `P02` / `T06` [INADMISSIBLE] 参与比较比例 100.00%（活动 53/53）；需复核轨迹段序号范围 [21, 932]
    - 依据：完整性标记缺失/矛盾轨迹段 33 条（池 P02 时段 T06），相关段不进入分子或分母
    - 异常段：行3320 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行3325 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行3336 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行3339 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行3343 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行3352 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行3354 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行3372 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行3383 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行3388 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行3419 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行3421 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行3446 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行3456 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行3457 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行3472 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行3489 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行3502 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行3509 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行3510 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行3514 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行3525 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行3530 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行3562 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行3566 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行3583 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行3585 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行3593 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行3608 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行3614 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行3615 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行3644 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行3648 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；
- `P03` / `T02` [INADMISSIBLE] 参与比较比例 8.00%（活动 4/50）；需复核轨迹段序号范围 [5, 935]
    - 依据：完整性标记缺失/矛盾轨迹段 36 条（池 P03 时段 T02），相关段不进入分子或分母
    - 异常段：行3995 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行3996 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行4007 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行4012 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行4013 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行4018 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行4024 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行4029 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行4049 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行4051 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行4052 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行4073 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行4081 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行4083 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行4087 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行4106 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行4107 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行4115 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行4117 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行4129 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行4137 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行4170 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行4180 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行4191 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行4193 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行4200 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行4218 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行4222 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行4229 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行4240 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行4249 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行4250 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行4256 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行4265 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行4280 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行4287 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；
- `P08` / `T06` [INADMISSIBLE] 参与比较比例 5.88%（活动 3/51）；需复核轨迹段序号范围 [21, 938]
    - 依据：完整性标记缺失/矛盾轨迹段 39 条（池 P08 时段 T06），相关段不进入分子或分母
    - 异常段：行14254 鱼 F0038 seg=938 标记=`2` completeness_marker_contradictory；行14255 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行14256 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行14282 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行14288 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行14290 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行14292 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行14302 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行14306 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行14314 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行14319 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行14329 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行14351 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行14362 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行14363 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行14368 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行14376 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行14384 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行14418 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行14421 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行14438 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行14439 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行14456 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行14457 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行14472 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行14489 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行14493 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行14495 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行14504 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行14513 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行14515 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行14528 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行14530 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行14542 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行14545 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行14550 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行14569 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行14581 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行14592 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；
- `P11` / `T01` [INADMISSIBLE] 参与比较比例 5.66%（活动 3/53）；需复核轨迹段序号范围 [1, 926]
    - 依据：完整性标记缺失/矛盾轨迹段 27 条（池 P11 时段 T01），相关段不进入分子或分母
    - 异常段：行18243 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行18251 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行18279 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行18287 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行18303 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行18306 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行18319 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行18333 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行18343 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行18350 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行18391 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行18403 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行18406 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行18428 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行18456 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行18459 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行18461 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行18470 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行18476 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行18477 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行18478 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行18489 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行18492 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行18499 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行18515 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行18517 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行18537 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；
- `P12` / `T05` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P12 时段 T05），无可用轨迹记录
- `P14` / `T04` [INADMISSIBLE] 参与比较比例 16.36%（活动 9/55）；需复核轨迹段序号范围 [13, 938]
    - 依据：完整性标记缺失/矛盾轨迹段 39 条（池 P14 时段 T04），相关段不进入分子或分母
    - 异常段：行24299 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行24309 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行24313 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行24327 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行24329 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行24330 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行24354 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行24355 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行24358 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行24376 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行24377 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行24380 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行24389 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行24391 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行24392 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行24401 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行24404 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行24412 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行24413 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行24414 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行24419 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行24420 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行24433 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行24447 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行24451 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行24474 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行24481 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行24491 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行24494 鱼 F0038 seg=938 标记=`2` completeness_marker_contradictory；行24502 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行24517 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行24530 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行24570 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行24591 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行24603 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行24617 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行24620 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行24624 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行24632 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；
- `P17` / `T03` [INADMISSIBLE] 参与比较比例 5.66%（活动 3/53）；需复核轨迹段序号范围 [9, 938]
    - 依据：完整性标记缺失/矛盾轨迹段 39 条（池 P17 时段 T03），相关段不进入分子或分母
    - 异常段：行29439 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行29440 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行29450 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行29459 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行29463 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行29468 鱼 F0038 seg=938 标记=`2` completeness_marker_contradictory；行29476 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行29482 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行29488 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行29489 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行29497 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行29499 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行29504 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行29506 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行29530 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行29553 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行29570 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行29577 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行29579 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行29598 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行29627 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行29647 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行29656 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行29661 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行29667 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行29692 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行29713 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行29725 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行29726 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行29732 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行29735 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行29749 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行29751 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行29752 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行29765 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行29771 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行29776 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行29779 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行29782 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；
- `P19` / `T02` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P19 时段 T02），无可用轨迹记录
- `P20` / `T05` [INADMISSIBLE] 参与比较比例 12.00%（活动 6/50）；需复核轨迹段序号范围 [17, 933]
    - 依据：完整性标记缺失/矛盾轨迹段 34 条（池 P20 时段 T05），相关段不进入分子或分母
    - 异常段：行35235 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行35250 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行35252 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行35261 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行35264 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行35267 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行35271 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行35284 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行35286 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行35294 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行35307 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行35310 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行35316 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行35319 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行35323 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行35333 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行35357 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行35362 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行35377 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行35379 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行35394 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行35397 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行35408 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行35441 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行35452 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行35461 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行35463 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行35473 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行35497 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行35501 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行35528 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行35546 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行35547 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行35554 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；
- `P22` / `T02` [INADMISSIBLE] 参与比较比例 9.43%（活动 5/53）；需复核轨迹段序号范围 [5, 926]
    - 依据：完整性标记缺失/矛盾轨迹段 27 条（池 P22 时段 T02），相关段不进入分子或分母
    - 异常段：行38043 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行38060 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行38087 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行38132 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行38141 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行38163 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行38164 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行38171 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行38172 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行38188 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行38209 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行38215 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行38220 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行38224 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行38230 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行38231 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行38247 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行38255 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行38263 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行38268 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行38273 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行38281 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行38299 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行38304 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行38315 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行38316 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行38326 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；

可入档池：P01 P04 P05 P06 P07 P09 P10 P13 P15 P16 P18 P21 P23 P24 

需重采/复核池：P02 P03 P08 P11 P12 P14 P17 P19 P20 P22 
