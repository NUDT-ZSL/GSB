# 鱼苗短轨迹活动比例复核报告

- 台账：`/home/liang/feedback/uid42a8691e-default-1356/work/drift-suite/seed-009/ledger.txt`
- 记录行数：43042；处理耗时：5.14 ms；吞吐：8367466 行/秒；峰值 RSS：22.4 MiB

## 一致性底线

- 与逐池活动个体计数事实的活动数差合计：0；鱼只总数差合计：0；不一致池次：0
- 两口径最大逐池差值：0.000 个百分点（界限 1.5）
- 四种口径/处置组合的次序反转：池时段 0、池级 0（均须为 0）
- 保留的全程零活动池-鱼个体：3677；单轨迹池-鱼个体：0；分母鱼只-池次合计：7316
- 去重重复行：142；不可采信完整性异常段：254；整段缺测时段：2；不可采信池时段占比：6.94%（上限 20%）

## 漂移归属

- 首现池：`P10`；起始轨迹段序号：11
- 检出池：P10(seg≥11,Δ=0.703) 

## 逐池逐时段裁定

| 池 | 时段 | 鱼总数 | 活动数 | 规范比例 | fish/mask | fish/strict | pool/mask | pool/strict | 最大口径差pp | 裁定 | 处置 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| P01 | T01 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T02 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T03 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T04 | 50 | 2 | 4.00% | 4.00% | 4.00% | 4.00% | 4.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T05 | 55 | 2 | 3.64% | 3.64% | 3.64% | 3.64% | 3.64% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T06 | 52 | 9 | 17.31% | 17.31% | 17.31% | 17.31% | 17.31% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T01 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T02 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T03 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T04 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T05 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T06 | 53 | 9 | 16.98% | 16.98% | 16.98% | 16.98% | 16.98% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T01 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T02 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T03 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T04 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T05 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T06 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T01 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T02 | 51 | 3 | 5.88% | 5.88% | 5.88% | 5.88% | 5.88% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T03 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T04 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T05 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T06 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T01 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T02 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T03 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T04 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T05 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T06 | 48 | 9 | 18.75% | 18.75% | 18.75% | 18.75% | 18.75% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T01 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T02 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T03 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T04 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T05 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T06 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T01 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T02 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T03 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T04 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T05 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T06 | 50 | 2 | 4.00% | 4.00% | 4.00% | 4.00% | 4.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T01 | 50 | 8 | 16.00% | 16.00% | 16.00% | 16.00% | 16.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T02 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T03 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T04 | 49 | 9 | 18.37% | 18.37% | 18.37% | 18.37% | 18.37% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T05 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T06 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | INADMISSIBLE | RECOLLECT |
| P09 | T01 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T02 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T03 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T04 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T05 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T06 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T01 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P10 | T02 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P10 | T03 | 54 | 41 | 75.93% | 75.93% | 75.93% | 75.93% | 75.93% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P10 | T04 | 51 | 50 | 98.04% | 98.04% | 98.04% | 98.04% | 98.04% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P10 | T05 | 48 | 47 | 97.92% | 97.92% | 97.92% | 97.92% | 97.92% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P10 | T06 | 53 | 53 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P11 | T01 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | INADMISSIBLE | RECOLLECT |
| P11 | T02 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T03 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T04 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T05 | 49 | 2 | 4.08% | 4.08% | 4.08% | 4.08% | 4.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T06 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T01 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T02 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T03 | 48 | 12 | 25.00% | 25.00% | 25.00% | 25.00% | 25.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T04 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T05 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P12 | T06 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T01 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T02 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T03 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T04 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T05 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T06 | 48 | 1 | 2.08% | 2.08% | 2.08% | 2.08% | 2.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T01 | 48 | 9 | 18.75% | 18.75% | 18.75% | 18.75% | 18.75% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T02 | 53 | 2 | 3.77% | 3.77% | 3.77% | 3.77% | 3.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T03 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T04 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | INADMISSIBLE | RECOLLECT |
| P14 | T05 | 52 | 2 | 3.85% | 3.85% | 3.85% | 3.85% | 3.85% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T06 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T01 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T02 | 54 | 8 | 14.81% | 14.81% | 14.81% | 14.81% | 14.81% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T03 | 51 | 10 | 19.61% | 19.61% | 19.61% | 19.61% | 19.61% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T04 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T05 | 53 | 1 | 1.89% | 1.89% | 1.89% | 1.89% | 1.89% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T06 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T01 | 50 | 9 | 18.00% | 18.00% | 18.00% | 18.00% | 18.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T02 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T03 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T04 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T05 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T06 | 51 | 10 | 19.61% | 19.61% | 19.61% | 19.61% | 19.61% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T01 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T02 | 48 | 11 | 22.92% | 22.92% | 22.92% | 22.92% | 22.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T03 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | INADMISSIBLE | RECOLLECT |
| P17 | T04 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T05 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T06 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T01 | 52 | 2 | 3.85% | 3.85% | 3.85% | 3.85% | 3.85% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T02 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T03 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T04 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T05 | 48 | 1 | 2.08% | 2.08% | 2.08% | 2.08% | 2.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T06 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T01 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T02 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P19 | T03 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T04 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T05 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T06 | 54 | 8 | 14.81% | 14.81% | 14.81% | 14.81% | 14.81% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T01 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T02 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T03 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T04 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T05 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P20 | T06 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T01 | 55 | 10 | 18.18% | 18.18% | 18.18% | 18.18% | 18.18% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T02 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T03 | 49 | 10 | 20.41% | 20.41% | 20.41% | 20.41% | 20.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T04 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T05 | 51 | 2 | 3.92% | 3.92% | 3.92% | 3.92% | 3.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T06 | 48 | 8 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T01 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T02 | 53 | 9 | 16.98% | 16.98% | 16.98% | 16.98% | 16.98% | 0.00 | INADMISSIBLE | RECOLLECT |
| P22 | T03 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T04 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T05 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T06 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T01 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T02 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T03 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T04 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T05 | 53 | 10 | 18.87% | 18.87% | 18.87% | 18.87% | 18.87% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T06 | 50 | 10 | 20.00% | 20.00% | 20.00% | 20.00% | 20.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T01 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T02 | 55 | 10 | 18.18% | 18.18% | 18.18% | 18.18% | 18.18% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T03 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T04 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T05 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T06 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |

## 重采/复核范围清单

- `P02` / `T06` [INADMISSIBLE] 参与比较比例 16.98%（活动 9/53）；需复核轨迹段序号范围 [21, 926]
    - 依据：完整性标记缺失/矛盾轨迹段 27 条（池 P02 时段 T06），相关段不进入分子或分母
    - 异常段：行3359 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行3377 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行3394 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行3395 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行3412 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行3425 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行3428 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行3435 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行3437 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行3450 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行3454 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行3475 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行3476 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行3482 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行3484 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行3493 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行3497 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行3517 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行3520 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行3540 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行3558 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行3581 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行3582 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行3587 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行3616 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行3617 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行3655 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；
- `P03` / `T02` [INADMISSIBLE] 参与比较比例 12.00%（活动 6/50）；需复核轨迹段序号范围 [5, 929]
    - 依据：完整性标记缺失/矛盾轨迹段 30 条（池 P03 时段 T02），相关段不进入分子或分母
    - 异常段：行3967 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行3970 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行3990 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行3996 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行4002 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行4007 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行4008 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行4018 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行4019 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行4037 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行4046 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行4065 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行4086 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行4098 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行4109 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行4110 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行4124 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行4137 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行4143 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行4146 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行4153 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行4162 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行4174 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行4175 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行4184 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行4191 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行4210 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行4219 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行4241 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行4251 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；
- `P08` / `T06` [INADMISSIBLE] 参与比较比例 9.80%（活动 5/51）；需复核轨迹段序号范围 [21, 932]
    - 依据：完整性标记缺失/矛盾轨迹段 33 条（池 P08 时段 T06），相关段不进入分子或分母
    - 异常段：行14258 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行14259 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行14260 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行14270 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行14282 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行14288 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行14290 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行14320 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行14324 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行14328 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行14334 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行14346 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行14384 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行14390 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行14395 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行14398 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行14409 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行14434 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行14452 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行14459 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行14460 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行14466 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行14469 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行14494 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行14496 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行14501 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行14502 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行14503 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行14513 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行14517 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行14521 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行14528 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行14543 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；
- `P10` / `T01` [DRIFT_REVIEW] 参与比较比例 11.54%（活动 6/52）；需复核轨迹段序号范围 [11, 12]
    - 依据：活动比例随观测时长漂移：首现池 P10，起始轨迹段序号 11，效应 70.27 个百分点
- `P10` / `T02` [DRIFT_REVIEW] 参与比较比例 16.33%（活动 8/49）；需复核轨迹段序号范围 [11, 24]
    - 依据：活动比例随观测时长漂移：首现池 P10，起始轨迹段序号 11，效应 70.27 个百分点
- `P10` / `T03` [DRIFT_REVIEW] 参与比较比例 75.93%（活动 41/54）；需复核轨迹段序号范围 [11, 36]
    - 依据：活动比例随观测时长漂移：首现池 P10，起始轨迹段序号 11，效应 70.27 个百分点
- `P10` / `T04` [DRIFT_REVIEW] 参与比较比例 98.04%（活动 50/51）；需复核轨迹段序号范围 [11, 48]
    - 依据：活动比例随观测时长漂移：首现池 P10，起始轨迹段序号 11，效应 70.27 个百分点
- `P10` / `T05` [DRIFT_REVIEW] 参与比较比例 97.92%（活动 47/48）；需复核轨迹段序号范围 [11, 60]
    - 依据：活动比例随观测时长漂移：首现池 P10，起始轨迹段序号 11，效应 70.27 个百分点
- `P10` / `T06` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 53/53）；需复核轨迹段序号范围 [11, 72]
    - 依据：活动比例随观测时长漂移：首现池 P10，起始轨迹段序号 11，效应 70.27 个百分点
- `P11` / `T01` [INADMISSIBLE] 参与比较比例 7.55%（活动 4/53）；需复核轨迹段序号范围 [1, 934]
    - 依据：完整性标记缺失/矛盾轨迹段 35 条（池 P11 时段 T01），相关段不进入分子或分母
    - 异常段：行18191 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行18192 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行18194 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行18202 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行18221 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行18228 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行18236 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行18238 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行18240 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行18242 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行18249 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行18256 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行18258 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行18264 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行18297 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行18299 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行18308 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行18309 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行18310 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行18318 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行18323 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行18331 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行18335 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行18340 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行18350 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行18384 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行18390 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行18402 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行18429 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行18469 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行18483 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行18485 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行18499 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行18505 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行18506 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；
- `P12` / `T05` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P12 时段 T05），无可用轨迹记录
- `P14` / `T04` [INADMISSIBLE] 参与比较比例 7.27%（活动 4/55）；需复核轨迹段序号范围 [13, 932]
    - 依据：完整性标记缺失/矛盾轨迹段 33 条（池 P14 时段 T04），相关段不进入分子或分母
    - 异常段：行24270 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行24285 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行24286 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行24291 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行24300 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行24305 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行24314 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行24350 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行24354 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行24360 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行24361 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行24362 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行24375 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行24378 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行24388 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行24409 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行24417 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行24419 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行24425 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行24445 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行24451 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行24459 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行24462 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行24506 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行24543 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行24545 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行24571 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行24572 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行24583 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行24590 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行24592 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行24598 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行24611 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；
- `P17` / `T03` [INADMISSIBLE] 参与比较比例 15.09%（活动 8/53）；需复核轨迹段序号范围 [9, 932]
    - 依据：完整性标记缺失/矛盾轨迹段 33 条（池 P17 时段 T03），相关段不进入分子或分母
    - 异常段：行29398 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行29400 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行29404 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行29407 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行29426 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行29428 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行29439 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行29462 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行29474 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行29476 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行29480 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行29516 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行29533 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行29553 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行29566 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行29570 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行29589 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行29590 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行29592 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行29597 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行29632 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行29634 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行29641 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行29644 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行29650 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行29652 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行29671 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行29694 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行29697 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行29705 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行29710 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行29720 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行29739 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；
- `P19` / `T02` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P19 时段 T02），无可用轨迹记录
- `P20` / `T05` [INADMISSIBLE] 参与比较比例 14.00%（活动 7/50）；需复核轨迹段序号范围 [17, 927]
    - 依据：完整性标记缺失/矛盾轨迹段 28 条（池 P20 时段 T05），相关段不进入分子或分母
    - 异常段：行35186 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行35191 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行35215 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行35219 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行35222 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行35259 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行35277 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行35290 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行35291 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行35295 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行35310 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行35324 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行35333 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行35336 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行35348 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行35354 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行35365 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行35367 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行35379 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行35382 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行35383 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行35394 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行35408 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行35414 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行35435 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行35459 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行35473 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行35486 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；
- `P22` / `T02` [INADMISSIBLE] 参与比较比例 16.98%（活动 9/53）；需复核轨迹段序号范围 [5, 934]
    - 依据：完整性标记缺失/矛盾轨迹段 35 条（池 P22 时段 T02），相关段不进入分子或分母
    - 异常段：行37903 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行37905 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行37910 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行37927 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行37931 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行37939 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行37941 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行37966 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行37970 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行37979 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行38004 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行38027 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行38038 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行38042 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行38048 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行38052 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行38077 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行38088 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行38092 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行38099 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行38114 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行38115 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行38119 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行38121 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行38122 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行38123 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行38150 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行38165 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行38167 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行38183 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行38188 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行38202 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行38203 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行38205 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行38207 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；

可入档池：P01 P04 P05 P06 P07 P09 P13 P15 P16 P18 P21 P23 P24 

需重采/复核池：P02 P03 P08 P10 P11 P12 P14 P17 P19 P20 P22 
