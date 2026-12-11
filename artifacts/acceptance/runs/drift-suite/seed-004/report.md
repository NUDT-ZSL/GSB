# 鱼苗短轨迹活动比例复核报告

- 台账：`/home/liang/feedback/uid42a8691e-default-1356/work/drift-suite/seed-004/ledger.txt`
- 记录行数：43062；处理耗时：4.83 ms；吞吐：8917335 行/秒；峰值 RSS：22.4 MiB

## 一致性底线

- 与逐池活动个体计数事实的活动数差合计：0；鱼只总数差合计：0；不一致池次：0
- 两口径最大逐池差值：0.000 个百分点（界限 1.5）
- 四种口径/处置组合的次序反转：池时段 0、池级 0（均须为 0）
- 保留的全程零活动池-鱼个体：3755；单轨迹池-鱼个体：0；分母鱼只-池次合计：7318
- 去重重复行：142；不可采信完整性异常段：256；整段缺测时段：2；不可采信池时段占比：6.94%（上限 20%）

## 漂移归属

- 首现池：`P05`；起始轨迹段序号：11
- 检出池：P05(seg≥11,Δ=0.710) 

## 逐池逐时段裁定

| 池 | 时段 | 鱼总数 | 活动数 | 规范比例 | fish/mask | fish/strict | pool/mask | pool/strict | 最大口径差pp | 裁定 | 处置 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| P01 | T01 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T02 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T03 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T04 | 49 | 10 | 20.41% | 20.41% | 20.41% | 20.41% | 20.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T05 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T06 | 51 | 3 | 5.88% | 5.88% | 5.88% | 5.88% | 5.88% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T01 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T02 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T03 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T04 | 50 | 14 | 28.00% | 28.00% | 28.00% | 28.00% | 28.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T05 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T06 | 52 | 13 | 25.00% | 25.00% | 25.00% | 25.00% | 25.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T01 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T02 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T03 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T04 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T05 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T06 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T01 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T02 | 50 | 1 | 2.00% | 2.00% | 2.00% | 2.00% | 2.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T03 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T04 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T05 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T06 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T01 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P05 | T02 | 51 | 3 | 5.88% | 5.88% | 5.88% | 5.88% | 5.88% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P05 | T03 | 48 | 34 | 70.83% | 70.83% | 70.83% | 70.83% | 70.83% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P05 | T04 | 53 | 51 | 96.23% | 96.23% | 96.23% | 96.23% | 96.23% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P05 | T05 | 50 | 50 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P05 | T06 | 55 | 53 | 96.36% | 96.36% | 96.36% | 96.36% | 96.36% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P06 | T01 | 55 | 1 | 1.82% | 1.82% | 1.82% | 1.82% | 1.82% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T02 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T03 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T04 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T05 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T06 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T01 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T02 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T03 | 50 | 8 | 16.00% | 16.00% | 16.00% | 16.00% | 16.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T04 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T05 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T06 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T01 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T02 | 54 | 9 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T03 | 51 | 9 | 17.65% | 17.65% | 17.65% | 17.65% | 17.65% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T04 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T05 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T06 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P09 | T01 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T02 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T03 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T04 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T05 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T06 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T01 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T02 | 48 | 9 | 18.75% | 18.75% | 18.75% | 18.75% | 18.75% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T03 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T04 | 50 | 9 | 18.00% | 18.00% | 18.00% | 18.00% | 18.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T05 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T06 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T01 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | INADMISSIBLE | RECOLLECT |
| P11 | T02 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T03 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T04 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T05 | 48 | 2 | 4.17% | 4.17% | 4.17% | 4.17% | 4.17% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T06 | 53 | 11 | 20.75% | 20.75% | 20.75% | 20.75% | 20.75% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T01 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T02 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T03 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T04 | 52 | 3 | 5.77% | 5.77% | 5.77% | 5.77% | 5.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T05 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P12 | T06 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T01 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T02 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T03 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T04 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T05 | 50 | 1 | 2.00% | 2.00% | 2.00% | 2.00% | 2.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T06 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T01 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T02 | 52 | 9 | 17.31% | 17.31% | 17.31% | 17.31% | 17.31% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T03 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T04 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | INADMISSIBLE | RECOLLECT |
| P14 | T05 | 51 | 9 | 17.65% | 17.65% | 17.65% | 17.65% | 17.65% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T06 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T01 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T02 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T03 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T04 | 55 | 2 | 3.64% | 3.64% | 3.64% | 3.64% | 3.64% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T05 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T06 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T01 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T02 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T03 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T04 | 48 | 8 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T05 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T06 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T01 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T02 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T03 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | INADMISSIBLE | RECOLLECT |
| P17 | T04 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T05 | 54 | 8 | 14.81% | 14.81% | 14.81% | 14.81% | 14.81% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T06 | 51 | 1 | 1.96% | 1.96% | 1.96% | 1.96% | 1.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T01 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T02 | 48 | 2 | 4.17% | 4.17% | 4.17% | 4.17% | 4.17% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T03 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T04 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T05 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T06 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T01 | 52 | 3 | 5.77% | 5.77% | 5.77% | 5.77% | 5.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T02 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P19 | T03 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T04 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T05 | 48 | 2 | 4.17% | 4.17% | 4.17% | 4.17% | 4.17% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T06 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T01 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T02 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T03 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T04 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T05 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | INADMISSIBLE | RECOLLECT |
| P20 | T06 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T01 | 54 | 9 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T02 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T03 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T04 | 53 | 2 | 3.77% | 3.77% | 3.77% | 3.77% | 3.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T05 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T06 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T01 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T02 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | INADMISSIBLE | RECOLLECT |
| P22 | T03 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T04 | 54 | 10 | 18.52% | 18.52% | 18.52% | 18.52% | 18.52% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T05 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T06 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T01 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T02 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T03 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T04 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T05 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T06 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T01 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T02 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T03 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T04 | 48 | 1 | 2.08% | 2.08% | 2.08% | 2.08% | 2.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T05 | 53 | 1 | 1.89% | 1.89% | 1.89% | 1.89% | 1.89% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T06 | 50 | 11 | 22.00% | 22.00% | 22.00% | 22.00% | 22.00% | 0.00 | ARCHIVE_OK | ARCHIVE |

## 重采/复核范围清单

- `P02` / `T06` [INADMISSIBLE] 参与比较比例 25.00%（活动 13/52）；需复核轨迹段序号范围 [21, 935]
    - 依据：完整性标记缺失/矛盾轨迹段 36 条（池 P02 时段 T06），相关段不进入分子或分母
    - 异常段：行3331 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行3350 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行3363 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行3380 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行3384 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行3385 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行3394 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行3400 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行3407 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行3420 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行3437 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行3453 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行3485 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行3503 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行3510 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行3511 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行3516 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行3525 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行3526 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行3529 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行3535 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行3541 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行3545 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行3572 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行3601 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行3602 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行3627 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行3631 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行3644 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行3648 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行3658 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行3661 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行3664 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行3672 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行3675 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行3678 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；
- `P03` / `T02` [INADMISSIBLE] 参与比较比例 12.24%（活动 6/49）；需复核轨迹段序号范围 [5, 938]
    - 依据：完整性标记缺失/矛盾轨迹段 39 条（池 P03 时段 T02），相关段不进入分子或分母
    - 异常段：行3997 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行4001 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行4007 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行4018 鱼 F0038 seg=938 标记=`2` completeness_marker_contradictory；行4062 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行4068 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行4069 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行4093 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行4097 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行4098 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行4102 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行4103 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行4105 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行4115 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行4137 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行4144 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行4150 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行4181 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行4191 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行4211 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行4221 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行4228 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行4229 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行4253 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行4255 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行4256 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行4257 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行4259 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行4268 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行4274 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行4276 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行4278 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行4281 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行4282 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行4283 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行4285 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行4294 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行4298 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行4308 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；
- `P05` / `T01` [DRIFT_REVIEW] 参与比较比例 11.11%（活动 6/54）；需复核轨迹段序号范围 [11, 12]
    - 依据：活动比例随观测时长漂移：首现池 P05，起始轨迹段序号 11，效应 70.99 个百分点
- `P05` / `T02` [DRIFT_REVIEW] 参与比较比例 5.88%（活动 3/51）；需复核轨迹段序号范围 [11, 24]
    - 依据：活动比例随观测时长漂移：首现池 P05，起始轨迹段序号 11，效应 70.99 个百分点
- `P05` / `T03` [DRIFT_REVIEW] 参与比较比例 70.83%（活动 34/48）；需复核轨迹段序号范围 [11, 36]
    - 依据：活动比例随观测时长漂移：首现池 P05，起始轨迹段序号 11，效应 70.99 个百分点
- `P05` / `T04` [DRIFT_REVIEW] 参与比较比例 96.23%（活动 51/53）；需复核轨迹段序号范围 [11, 48]
    - 依据：活动比例随观测时长漂移：首现池 P05，起始轨迹段序号 11，效应 70.99 个百分点
- `P05` / `T05` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 50/50）；需复核轨迹段序号范围 [11, 60]
    - 依据：活动比例随观测时长漂移：首现池 P05，起始轨迹段序号 11，效应 70.99 个百分点
- `P05` / `T06` [DRIFT_REVIEW] 参与比较比例 96.36%（活动 53/55）；需复核轨迹段序号范围 [11, 72]
    - 依据：活动比例随观测时长漂移：首现池 P05，起始轨迹段序号 11，效应 70.99 个百分点
- `P08` / `T06` [INADMISSIBLE] 参与比较比例 8.00%（活动 4/50）；需复核轨迹段序号范围 [21, 927]
    - 依据：完整性标记缺失/矛盾轨迹段 28 条（池 P08 时段 T06），相关段不进入分子或分母
    - 异常段：行14260 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行14296 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行14303 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行14308 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行14312 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行14327 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行14345 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行14350 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行14355 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行14362 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行14368 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行14373 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行14380 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行14389 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行14390 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行14397 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行14405 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行14411 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行14412 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行14423 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行14450 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行14453 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行14499 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行14516 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行14548 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行14557 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行14564 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行14585 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；
- `P11` / `T01` [INADMISSIBLE] 参与比较比例 13.46%（活动 7/52）；需复核轨迹段序号范围 [1, 929]
    - 依据：完整性标记缺失/矛盾轨迹段 30 条（池 P11 时段 T01），相关段不进入分子或分母
    - 异常段：行18206 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行18234 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行18237 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行18250 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行18252 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行18287 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行18308 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行18330 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行18336 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行18340 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行18346 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行18367 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行18373 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行18379 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行18391 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行18404 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行18415 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行18424 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行18430 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行18446 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行18455 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行18457 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行18469 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行18471 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行18473 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行18493 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行18505 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行18515 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行18521 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行18522 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；
- `P12` / `T05` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P12 时段 T05），无可用轨迹记录
- `P14` / `T04` [INADMISSIBLE] 参与比较比例 5.56%（活动 3/54）；需复核轨迹段序号范围 [13, 927]
    - 依据：完整性标记缺失/矛盾轨迹段 28 条（池 P14 时段 T04），相关段不进入分子或分母
    - 异常段：行24300 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行24307 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行24308 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行24309 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行24322 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行24355 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行24363 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行24370 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行24372 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行24374 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行24404 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行24424 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行24465 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行24467 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行24484 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行24492 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行24512 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行24514 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行24519 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行24521 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行24534 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行24541 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行24555 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行24576 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行24599 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行24609 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行24610 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行24612 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；
- `P17` / `T03` [INADMISSIBLE] 参与比较比例 15.38%（活动 8/52）；需复核轨迹段序号范围 [9, 927]
    - 依据：完整性标记缺失/矛盾轨迹段 28 条（池 P17 时段 T03），相关段不进入分子或分母
    - 异常段：行29429 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行29430 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行29440 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行29443 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行29462 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行29463 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行29465 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行29475 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行29487 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行29488 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行29492 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行29496 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行29509 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行29520 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行29523 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行29549 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行29559 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行29568 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行29570 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行29616 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行29625 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行29637 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行29649 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行29677 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行29728 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行29729 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行29738 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行29748 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；
- `P19` / `T02` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P19 时段 T02），无可用轨迹记录
- `P20` / `T05` [INADMISSIBLE] 参与比较比例 10.20%（活动 5/49）；需复核轨迹段序号范围 [17, 936]
    - 依据：完整性标记缺失/矛盾轨迹段 37 条（池 P20 时段 T05），相关段不进入分子或分母
    - 异常段：行35188 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行35190 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行35191 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行35192 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行35193 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行35222 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行35225 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行35229 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行35234 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行35251 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行35257 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行35280 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行35288 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行35293 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行35305 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行35330 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行35338 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行35348 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行35362 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行35368 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行35370 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行35373 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行35375 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行35376 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行35383 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行35384 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行35399 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行35426 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行35430 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行35438 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行35459 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行35463 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行35466 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行35467 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行35487 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行35489 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行35499 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；
- `P22` / `T02` [INADMISSIBLE] 参与比较比例 7.69%（活动 4/52）；需复核轨迹段序号范围 [5, 929]
    - 依据：完整性标记缺失/矛盾轨迹段 30 条（池 P22 时段 T02），相关段不进入分子或分母
    - 异常段：行37973 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行37985 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行38003 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行38011 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行38021 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行38034 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行38035 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行38041 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行38042 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行38054 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行38066 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行38076 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行38081 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行38092 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行38105 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行38111 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行38139 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行38144 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行38145 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行38156 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行38170 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行38171 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行38188 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行38202 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行38204 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行38226 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行38228 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行38233 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行38244 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行38252 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；

可入档池：P01 P04 P06 P07 P09 P10 P13 P15 P16 P18 P21 P23 P24 

需重采/复核池：P02 P03 P05 P08 P11 P12 P14 P17 P19 P20 P22 
