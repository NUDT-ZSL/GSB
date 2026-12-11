# 鱼苗短轨迹活动比例复核报告

- 台账：`/home/liang/feedback/uid42a8691e-default-1356/work/drift-suite/seed-012/ledger.txt`
- 记录行数：43170；处理耗时：4.76 ms；吞吐：9064645 行/秒；峰值 RSS：22.4 MiB

## 一致性底线

- 与逐池活动个体计数事实的活动数差合计：0；鱼只总数差合计：0；不一致池次：0
- 两口径最大逐池差值：0.000 个百分点（界限 1.5）
- 四种口径/处置组合的次序反转：池时段 0、池级 0（均须为 0）
- 保留的全程零活动池-鱼个体：3696；单轨迹池-鱼个体：0；分母鱼只-池次合计：7318
- 去重重复行：142；不可采信完整性异常段：278；整段缺测时段：2；不可采信池时段占比：6.94%（上限 20%）

## 漂移归属

- 首现池：`P13`；起始轨迹段序号：9
- 检出池：P13(seg≥9,Δ=0.733) 

## 逐池逐时段裁定

| 池 | 时段 | 鱼总数 | 活动数 | 规范比例 | fish/mask | fish/strict | pool/mask | pool/strict | 最大口径差pp | 裁定 | 处置 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| P01 | T01 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T02 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T03 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T04 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T05 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T06 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T01 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T02 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T03 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T04 | 50 | 8 | 16.00% | 16.00% | 16.00% | 16.00% | 16.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T05 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T06 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T01 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T02 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T03 | 54 | 8 | 14.81% | 14.81% | 14.81% | 14.81% | 14.81% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T04 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T05 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T06 | 53 | 1 | 1.89% | 1.89% | 1.89% | 1.89% | 1.89% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T01 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T02 | 50 | 8 | 16.00% | 16.00% | 16.00% | 16.00% | 16.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T03 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T04 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T05 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T06 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T01 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T02 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T03 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T04 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T05 | 50 | 9 | 18.00% | 18.00% | 18.00% | 18.00% | 18.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T06 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T01 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T02 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T03 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T04 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T05 | 51 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T06 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T01 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T02 | 53 | 9 | 16.98% | 16.98% | 16.98% | 16.98% | 16.98% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T03 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T04 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T05 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T06 | 49 | 10 | 20.41% | 20.41% | 20.41% | 20.41% | 20.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T01 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T02 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T03 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T04 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T05 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T06 | 50 | 2 | 4.00% | 4.00% | 4.00% | 4.00% | 4.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P09 | T01 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T02 | 55 | 9 | 16.36% | 16.36% | 16.36% | 16.36% | 16.36% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T03 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T04 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T05 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T06 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T01 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T02 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T03 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T04 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T05 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T06 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T01 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | INADMISSIBLE | RECOLLECT |
| P11 | T02 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T03 | 54 | 2 | 3.70% | 3.70% | 3.70% | 3.70% | 3.70% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T04 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T05 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T06 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T01 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T02 | 50 | 10 | 20.00% | 20.00% | 20.00% | 20.00% | 20.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T03 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T04 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T05 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P12 | T06 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T01 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P13 | T02 | 51 | 3 | 5.88% | 5.88% | 5.88% | 5.88% | 5.88% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P13 | T03 | 48 | 47 | 97.92% | 97.92% | 97.92% | 97.92% | 97.92% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P13 | T04 | 53 | 53 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P13 | T05 | 50 | 49 | 98.00% | 98.00% | 98.00% | 98.00% | 98.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P13 | T06 | 55 | 53 | 96.36% | 96.36% | 96.36% | 96.36% | 96.36% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P14 | T01 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T02 | 52 | 9 | 17.31% | 17.31% | 17.31% | 17.31% | 17.31% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T03 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T04 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | INADMISSIBLE | RECOLLECT |
| P14 | T05 | 51 | 9 | 17.65% | 17.65% | 17.65% | 17.65% | 17.65% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T06 | 48 | 1 | 2.08% | 2.08% | 2.08% | 2.08% | 2.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T01 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T02 | 53 | 9 | 16.98% | 16.98% | 16.98% | 16.98% | 16.98% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T03 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T04 | 55 | 1 | 1.82% | 1.82% | 1.82% | 1.82% | 1.82% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T05 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T06 | 49 | 2 | 4.08% | 4.08% | 4.08% | 4.08% | 4.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T01 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T02 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T03 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T04 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T05 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T06 | 50 | 8 | 16.00% | 16.00% | 16.00% | 16.00% | 16.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T01 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T02 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T03 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | INADMISSIBLE | RECOLLECT |
| P17 | T04 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T05 | 54 | 8 | 14.81% | 14.81% | 14.81% | 14.81% | 14.81% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T06 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T01 | 51 | 2 | 3.92% | 3.92% | 3.92% | 3.92% | 3.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T02 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T03 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T04 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T05 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T06 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T01 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T02 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P19 | T03 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T04 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T05 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T06 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T01 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T02 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T03 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T04 | 52 | 11 | 21.15% | 21.15% | 21.15% | 21.15% | 21.15% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T05 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | INADMISSIBLE | RECOLLECT |
| P20 | T06 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T01 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T02 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T03 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T04 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T05 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T06 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T01 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T02 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | INADMISSIBLE | RECOLLECT |
| P22 | T03 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T04 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T05 | 51 | 2 | 3.92% | 3.92% | 3.92% | 3.92% | 3.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T06 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T01 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T02 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T03 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T04 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T05 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T06 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T01 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T02 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T03 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T04 | 48 | 9 | 18.75% | 18.75% | 18.75% | 18.75% | 18.75% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T05 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T06 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |

## 重采/复核范围清单

- `P02` / `T06` [INADMISSIBLE] 参与比较比例 9.62%（活动 5/52）；需复核轨迹段序号范围 [21, 929]
    - 依据：完整性标记缺失/矛盾轨迹段 30 条（池 P02 时段 T06），相关段不进入分子或分母
    - 异常段：行3358 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行3361 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行3375 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行3391 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行3408 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行3411 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行3442 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行3451 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行3455 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行3480 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行3486 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行3487 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行3492 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行3502 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行3506 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行3508 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行3513 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行3520 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行3529 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行3538 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行3540 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行3603 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行3614 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行3618 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行3627 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行3628 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行3641 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行3648 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行3674 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行3679 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；
- `P03` / `T02` [INADMISSIBLE] 参与比较比例 6.12%（活动 3/49）；需复核轨迹段序号范围 [5, 932]
    - 依据：完整性标记缺失/矛盾轨迹段 33 条（池 P03 时段 T02），相关段不进入分子或分母
    - 异常段：行3988 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行4010 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行4032 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行4033 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行4044 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行4046 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行4051 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行4065 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行4069 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行4075 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行4085 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行4090 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行4124 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行4125 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行4153 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行4155 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行4164 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行4177 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行4181 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行4186 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行4211 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行4216 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行4217 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行4226 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行4230 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行4239 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行4244 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行4255 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行4260 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行4262 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行4271 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行4276 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行4289 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；
- `P08` / `T06` [INADMISSIBLE] 参与比较比例 4.00%（活动 2/50）；需复核轨迹段序号范围 [21, 935]
    - 依据：完整性标记缺失/矛盾轨迹段 36 条（池 P08 时段 T06），相关段不进入分子或分母
    - 异常段：行14291 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行14300 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行14307 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行14308 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行14324 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行14325 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行14329 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行14372 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行14379 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行14382 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行14387 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行14400 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行14415 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行14422 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行14426 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行14440 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行14450 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行14459 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行14465 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行14497 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行14509 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行14514 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行14533 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行14537 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行14545 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行14553 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行14555 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行14562 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行14578 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行14581 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行14585 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行14589 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行14590 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行14596 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行14603 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行14607 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；
- `P11` / `T01` [INADMISSIBLE] 参与比较比例 7.69%（活动 4/52）；需复核轨迹段序号范围 [1, 937]
    - 依据：完整性标记缺失/矛盾轨迹段 38 条（池 P11 时段 T01），相关段不进入分子或分母
    - 异常段：行18232 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行18243 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行18251 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行18255 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行18271 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行18285 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行18288 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行18291 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行18295 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行18301 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行18305 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行18309 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行18313 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行18314 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行18329 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行18341 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行18346 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行18355 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行18366 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行18383 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行18394 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行18399 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行18404 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行18405 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行18412 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行18430 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行18442 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行18445 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行18464 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行18480 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行18489 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行18492 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行18495 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行18498 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行18505 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行18507 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行18517 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行18536 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；
- `P12` / `T05` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P12 时段 T05），无可用轨迹记录
- `P13` / `T01` [DRIFT_REVIEW] 参与比较比例 9.26%（活动 5/54）；需复核轨迹段序号范围 [9, 12]
    - 依据：活动比例随观测时长漂移：首现池 P13，起始轨迹段序号 9，效应 73.28 个百分点
- `P13` / `T02` [DRIFT_REVIEW] 参与比较比例 5.88%（活动 3/51）；需复核轨迹段序号范围 [9, 24]
    - 依据：活动比例随观测时长漂移：首现池 P13，起始轨迹段序号 9，效应 73.28 个百分点
- `P13` / `T03` [DRIFT_REVIEW] 参与比较比例 97.92%（活动 47/48）；需复核轨迹段序号范围 [9, 36]
    - 依据：活动比例随观测时长漂移：首现池 P13，起始轨迹段序号 9，效应 73.28 个百分点
- `P13` / `T04` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 53/53）；需复核轨迹段序号范围 [9, 48]
    - 依据：活动比例随观测时长漂移：首现池 P13，起始轨迹段序号 9，效应 73.28 个百分点
- `P13` / `T05` [DRIFT_REVIEW] 参与比较比例 98.00%（活动 49/50）；需复核轨迹段序号范围 [9, 60]
    - 依据：活动比例随观测时长漂移：首现池 P13，起始轨迹段序号 9，效应 73.28 个百分点
- `P13` / `T06` [DRIFT_REVIEW] 参与比较比例 96.36%（活动 53/55）；需复核轨迹段序号范围 [9, 72]
    - 依据：活动比例随观测时长漂移：首现池 P13，起始轨迹段序号 9，效应 73.28 个百分点
- `P14` / `T04` [INADMISSIBLE] 参与比较比例 12.96%（活动 7/54）；需复核轨迹段序号范围 [13, 935]
    - 依据：完整性标记缺失/矛盾轨迹段 36 条（池 P14 时段 T04），相关段不进入分子或分母
    - 异常段：行24354 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行24359 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行24405 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行24408 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行24419 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行24421 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行24442 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行24443 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行24464 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行24478 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行24489 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行24493 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行24497 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行24499 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行24508 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行24515 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行24522 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行24526 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行24529 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行24532 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行24535 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行24567 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行24573 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行24577 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行24598 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行24601 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行24604 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行24606 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行24608 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行24620 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行24640 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行24643 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行24660 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行24665 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行24671 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行24674 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；
- `P17` / `T03` [INADMISSIBLE] 参与比较比例 9.62%（活动 5/52）；需复核轨迹段序号范围 [9, 935]
    - 依据：完整性标记缺失/矛盾轨迹段 36 条（池 P17 时段 T03），相关段不进入分子或分母
    - 异常段：行29455 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行29460 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行29467 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行29468 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行29480 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行29492 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行29504 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行29505 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行29506 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行29514 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行29520 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行29552 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行29561 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行29575 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行29585 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行29593 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行29596 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行29599 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行29602 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行29608 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行29621 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行29622 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行29625 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行29628 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行29635 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行29638 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行29668 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行29672 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行29698 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行29703 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行29729 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行29733 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行29737 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行29745 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行29772 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行29797 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；
- `P19` / `T02` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P19 时段 T02），无可用轨迹记录
- `P20` / `T05` [INADMISSIBLE] 参与比较比例 14.29%（活动 7/49）；需复核轨迹段序号范围 [17, 930]
    - 依据：完整性标记缺失/矛盾轨迹段 31 条（池 P20 时段 T05），相关段不进入分子或分母
    - 异常段：行35320 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行35326 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行35333 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行35343 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行35358 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行35361 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行35366 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行35369 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行35381 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行35403 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行35409 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行35411 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行35414 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行35422 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行35429 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行35466 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行35482 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行35493 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行35511 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行35521 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行35525 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行35539 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行35555 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行35571 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行35572 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行35582 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行35585 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行35587 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行35600 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行35606 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行35609 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；
- `P22` / `T02` [INADMISSIBLE] 参与比较比例 13.46%（活动 7/52）；需复核轨迹段序号范围 [5, 937]
    - 依据：完整性标记缺失/矛盾轨迹段 38 条（池 P22 时段 T02），相关段不进入分子或分母
    - 异常段：行38044 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行38052 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行38054 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行38057 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行38065 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行38074 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行38077 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行38083 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行38091 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行38101 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行38118 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行38120 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行38126 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行38128 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行38144 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行38147 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行38155 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行38161 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行38162 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行38168 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行38188 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行38192 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行38200 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行38212 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行38223 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行38228 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行38276 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行38288 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行38290 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行38300 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行38308 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行38310 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行38333 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行38343 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行38346 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行38347 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行38356 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行38362 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；

可入档池：P01 P04 P05 P06 P07 P09 P10 P15 P16 P18 P21 P23 P24 

需重采/复核池：P02 P03 P08 P11 P12 P13 P14 P17 P19 P20 P22 
