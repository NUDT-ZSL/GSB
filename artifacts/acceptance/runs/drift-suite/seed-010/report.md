# 鱼苗短轨迹活动比例复核报告

- 台账：`/home/liang/feedback/uid42a8691e-default-1356/work/drift-suite/seed-010/ledger.txt`
- 记录行数：43032；处理耗时：5.89 ms；吞吐：7302617 行/秒；峰值 RSS：22.4 MiB

## 一致性底线

- 与逐池活动个体计数事实的活动数差合计：0；鱼只总数差合计：0；不一致池次：0
- 两口径最大逐池差值：0.000 个百分点（界限 1.5）
- 四种口径/处置组合的次序反转：池时段 0、池级 0（均须为 0）
- 保留的全程零活动池-鱼个体：3656；单轨迹池-鱼个体：0；分母鱼只-池次合计：7306
- 去重重复行：142；不可采信完整性异常段：262；整段缺测时段：2；不可采信池时段占比：6.94%（上限 20%）

## 漂移归属

- 首现池：`P11`；起始轨迹段序号：12
- 检出池：P11(seg≥12,Δ=0.737) 

## 逐池逐时段裁定

| 池 | 时段 | 鱼总数 | 活动数 | 规范比例 | fish/mask | fish/strict | pool/mask | pool/strict | 最大口径差pp | 裁定 | 处置 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| P01 | T01 | 48 | 10 | 20.83% | 20.83% | 20.83% | 20.83% | 20.83% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T02 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T03 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T04 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T05 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T06 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T01 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T02 | 54 | 8 | 14.81% | 14.81% | 14.81% | 14.81% | 14.81% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T03 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T04 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T05 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T06 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T01 | 50 | 10 | 20.00% | 20.00% | 20.00% | 20.00% | 20.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T02 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T03 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T04 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T05 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T06 | 51 | 3 | 5.88% | 5.88% | 5.88% | 5.88% | 5.88% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T01 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T02 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T03 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T04 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T05 | 55 | 10 | 18.18% | 18.18% | 18.18% | 18.18% | 18.18% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T06 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T01 | 52 | 9 | 17.31% | 17.31% | 17.31% | 17.31% | 17.31% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T02 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T03 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T04 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T05 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T06 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T01 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T02 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T03 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T04 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T05 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T06 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T01 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T02 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T03 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T04 | 53 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T05 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T06 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T01 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T02 | 52 | 11 | 21.15% | 21.15% | 21.15% | 21.15% | 21.15% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T03 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T04 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T05 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T06 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | INADMISSIBLE | RECOLLECT |
| P09 | T01 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T02 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T03 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T04 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T05 | 52 | 1 | 1.92% | 1.92% | 1.92% | 1.92% | 1.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T06 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T01 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T02 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T03 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T04 | 48 | 8 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T05 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T06 | 50 | 8 | 16.00% | 16.00% | 16.00% | 16.00% | 16.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T01 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P11 | T02 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P11 | T03 | 52 | 11 | 21.15% | 21.15% | 21.15% | 21.15% | 21.15% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P11 | T04 | 49 | 49 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P11 | T05 | 54 | 53 | 98.15% | 98.15% | 98.15% | 98.15% | 98.15% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P11 | T06 | 51 | 51 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P12 | T01 | 51 | 9 | 17.65% | 17.65% | 17.65% | 17.65% | 17.65% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T02 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T03 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T04 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T05 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P12 | T06 | 52 | 3 | 5.77% | 5.77% | 5.77% | 5.77% | 5.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T01 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T02 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T03 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T04 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T05 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T06 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T01 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T02 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T03 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T04 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | INADMISSIBLE | RECOLLECT |
| P14 | T05 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T06 | 54 | 2 | 3.70% | 3.70% | 3.70% | 3.70% | 3.70% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T01 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T02 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T03 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T04 | 53 | 2 | 3.77% | 3.77% | 3.77% | 3.77% | 3.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T05 | 50 | 2 | 4.00% | 4.00% | 4.00% | 4.00% | 4.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T06 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T01 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T02 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T03 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T04 | 54 | 9 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T05 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T06 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T01 | 48 | 8 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T02 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T03 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P17 | T04 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T05 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T06 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T01 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T02 | 54 | 8 | 14.81% | 14.81% | 14.81% | 14.81% | 14.81% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T03 | 51 | 2 | 3.92% | 3.92% | 3.92% | 3.92% | 3.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T04 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T05 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T06 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T01 | 50 | 2 | 4.00% | 4.00% | 4.00% | 4.00% | 4.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T02 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P19 | T03 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T04 | 49 | 10 | 20.41% | 20.41% | 20.41% | 20.41% | 20.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T05 | 54 | 9 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T06 | 51 | 2 | 3.92% | 3.92% | 3.92% | 3.92% | 3.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T01 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T02 | 48 | 8 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T03 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T04 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T05 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | INADMISSIBLE | RECOLLECT |
| P20 | T06 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T01 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T02 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T03 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T04 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T05 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T06 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T01 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T02 | 50 | 10 | 20.00% | 20.00% | 20.00% | 20.00% | 20.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P22 | T03 | 55 | 9 | 16.36% | 16.36% | 16.36% | 16.36% | 16.36% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T04 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T05 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T06 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T01 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T02 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T03 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T04 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T05 | 50 | 10 | 20.00% | 20.00% | 20.00% | 20.00% | 20.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T06 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T01 | 55 | 2 | 3.64% | 3.64% | 3.64% | 3.64% | 3.64% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T02 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T03 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T04 | 54 | 9 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T05 | 51 | 10 | 19.61% | 19.61% | 19.61% | 19.61% | 19.61% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T06 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |

## 重采/复核范围清单

- `P02` / `T06` [INADMISSIBLE] 参与比较比例 6.00%（活动 3/50）；需复核轨迹段序号范围 [21, 927]
    - 依据：完整性标记缺失/矛盾轨迹段 28 条（池 P02 时段 T06），相关段不进入分子或分母
    - 异常段：行3346 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行3351 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行3405 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行3407 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行3420 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行3433 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行3437 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行3441 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行3451 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行3469 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行3498 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行3505 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行3517 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行3524 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行3530 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行3540 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行3551 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行3557 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行3560 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行3562 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行3569 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行3575 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行3585 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行3595 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行3613 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行3641 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行3645 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行3649 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；
- `P03` / `T02` [INADMISSIBLE] 参与比较比例 10.91%（活动 6/55）；需复核轨迹段序号范围 [5, 930]
    - 依据：完整性标记缺失/矛盾轨迹段 31 条（池 P03 时段 T02），相关段不进入分子或分母
    - 异常段：行3940 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行3948 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行3951 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行3953 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行3960 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行3974 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行3976 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行4002 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行4009 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行4018 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行4034 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行4037 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行4042 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行4063 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行4068 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行4073 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行4077 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行4080 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行4089 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行4094 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行4098 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行4104 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行4118 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行4122 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行4137 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行4141 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行4165 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行4194 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行4199 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行4205 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行4212 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；
- `P08` / `T06` [INADMISSIBLE] 参与比较比例 10.42%（活动 5/48）；需复核轨迹段序号范围 [21, 933]
    - 依据：完整性标记缺失/矛盾轨迹段 34 条（池 P08 时段 T06），相关段不进入分子或分母
    - 异常段：行14299 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行14302 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行14312 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行14330 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行14341 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行14342 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行14348 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行14350 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行14353 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行14361 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行14362 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行14371 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行14374 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行14386 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行14411 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行14430 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行14431 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行14432 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行14451 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行14464 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行14469 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行14476 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行14486 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行14519 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行14520 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行14521 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行14532 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行14549 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行14550 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行14559 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行14561 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行14564 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行14570 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行14580 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；
- `P11` / `T01` [INADMISSIBLE] 参与比较比例 8.00%（活动 4/50）；需复核轨迹段序号范围 [1, 935]
    - 依据：完整性标记缺失/矛盾轨迹段 36 条（池 P11 时段 T01），相关段不进入分子或分母
    - 异常段：行18162 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行18185 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行18204 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行18255 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行18256 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行18277 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行18296 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行18301 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行18304 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行18315 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行18316 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行18322 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行18328 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行18329 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行18336 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行18344 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行18349 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行18358 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行18360 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行18367 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行18369 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行18377 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行18400 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行18405 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行18413 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行18417 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行18421 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行18423 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行18426 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行18431 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行18441 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行18444 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行18478 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行18479 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行18485 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行18487 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；
- `P11` / `T02` [DRIFT_REVIEW] 参与比较比例 10.91%（活动 6/55）；需复核轨迹段序号范围 [12, 24]
    - 依据：活动比例随观测时长漂移：首现池 P11，起始轨迹段序号 12，效应 73.68 个百分点
- `P11` / `T03` [DRIFT_REVIEW] 参与比较比例 21.15%（活动 11/52）；需复核轨迹段序号范围 [12, 36]
    - 依据：活动比例随观测时长漂移：首现池 P11，起始轨迹段序号 12，效应 73.68 个百分点
- `P11` / `T04` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 49/49）；需复核轨迹段序号范围 [12, 48]
    - 依据：活动比例随观测时长漂移：首现池 P11，起始轨迹段序号 12，效应 73.68 个百分点
- `P11` / `T05` [DRIFT_REVIEW] 参与比较比例 98.15%（活动 53/54）；需复核轨迹段序号范围 [12, 60]
    - 依据：活动比例随观测时长漂移：首现池 P11，起始轨迹段序号 12，效应 73.68 个百分点
- `P11` / `T06` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 51/51）；需复核轨迹段序号范围 [12, 72]
    - 依据：活动比例随观测时长漂移：首现池 P11，起始轨迹段序号 12，效应 73.68 个百分点
- `P12` / `T05` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P12 时段 T05），无可用轨迹记录
- `P14` / `T04` [INADMISSIBLE] 参与比较比例 7.69%（活动 4/52）；需复核轨迹段序号范围 [13, 933]
    - 依据：完整性标记缺失/矛盾轨迹段 34 条（池 P14 时段 T04），相关段不进入分子或分母
    - 异常段：行24308 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行24321 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行24325 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行24330 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行24337 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行24347 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行24355 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行24357 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行24359 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行24391 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行24392 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行24393 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行24394 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行24396 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行24415 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行24416 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行24419 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行24432 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行24440 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行24442 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行24457 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行24463 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行24468 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行24475 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行24484 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行24492 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行24493 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行24497 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行24519 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行24524 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行24538 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行24548 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行24565 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行24588 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；
- `P17` / `T03` [INADMISSIBLE] 参与比较比例 6.00%（活动 3/50）；需复核轨迹段序号范围 [9, 933]
    - 依据：完整性标记缺失/矛盾轨迹段 34 条（池 P17 时段 T03），相关段不进入分子或分母
    - 异常段：行29400 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行29414 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行29417 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行29446 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行29454 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行29456 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行29457 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行29459 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行29461 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行29469 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行29487 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行29496 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行29498 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行29508 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行29511 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行29525 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行29541 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行29558 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行29582 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行29594 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行29602 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行29622 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行29626 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行29627 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行29652 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行29654 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行29664 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行29701 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行29703 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行29708 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行29709 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行29710 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行29714 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行29729 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；
- `P19` / `T02` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P19 时段 T02），无可用轨迹记录
- `P20` / `T05` [INADMISSIBLE] 参与比较比例 5.45%（活动 3/55）；需复核轨迹段序号范围 [17, 928]
    - 依据：完整性标记缺失/矛盾轨迹段 29 条（池 P20 时段 T05），相关段不进入分子或分母
    - 异常段：行35139 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行35143 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行35166 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行35170 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行35172 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行35179 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行35182 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行35189 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行35211 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行35229 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行35245 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行35257 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行35276 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行35277 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行35282 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行35286 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行35304 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行35315 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行35320 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行35333 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行35351 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行35366 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行35384 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行35394 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行35395 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行35426 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行35442 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行35450 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行35468 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；
- `P22` / `T02` [INADMISSIBLE] 参与比较比例 20.00%（活动 10/50）；需复核轨迹段序号范围 [5, 935]
    - 依据：完整性标记缺失/矛盾轨迹段 36 条（池 P22 时段 T02），相关段不进入分子或分母
    - 异常段：行37851 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行37864 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行37866 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行37874 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行37877 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行37884 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行37892 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行37898 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行37917 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行37919 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行37936 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行37941 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行37942 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行37949 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行37953 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行37966 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行37968 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行37969 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行37981 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行37982 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行38000 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行38001 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行38006 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行38035 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行38047 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行38066 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行38079 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行38082 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行38097 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行38101 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行38106 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行38113 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行38130 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行38135 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行38142 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行38160 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；

可入档池：P01 P04 P05 P06 P07 P09 P10 P13 P15 P16 P18 P21 P23 P24 

需重采/复核池：P02 P03 P08 P11 P12 P14 P17 P19 P20 P22 
