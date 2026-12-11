# 鱼苗短轨迹活动比例复核报告

- 台账：`/home/liang/feedback/uid42a8691e-default-1356/work/drift-suite/seed-018/ledger.txt`
- 记录行数：42992；处理耗时：7.37 ms；吞吐：5834740 行/秒；峰值 RSS：22.6 MiB

## 一致性底线

- 与逐池活动个体计数事实的活动数差合计：0；鱼只总数差合计：0；不一致池次：0
- 两口径最大逐池差值：0.000 个百分点（界限 1.5）
- 四种口径/处置组合的次序反转：池时段 0、池级 0（均须为 0）
- 保留的全程零活动池-鱼个体：3743；单轨迹池-鱼个体：0；分母鱼只-池次合计：7306
- 去重重复行：142；不可采信完整性异常段：256；整段缺测时段：2；不可采信池时段占比：6.94%（上限 20%）

## 漂移归属

- 首现池：`P19`；起始轨迹段序号：10
- 检出池：P19(seg≥10,Δ=0.729) 

## 逐池逐时段裁定

| 池 | 时段 | 鱼总数 | 活动数 | 规范比例 | fish/mask | fish/strict | pool/mask | pool/strict | 最大口径差pp | 裁定 | 处置 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| P01 | T01 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T02 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T03 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T04 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T05 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T06 | 49 | 9 | 18.37% | 18.37% | 18.37% | 18.37% | 18.37% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T01 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T02 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T03 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T04 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T05 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T06 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T01 | 50 | 9 | 18.00% | 18.00% | 18.00% | 18.00% | 18.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T02 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T03 | 52 | 3 | 5.77% | 5.77% | 5.77% | 5.77% | 5.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T04 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T05 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T06 | 51 | 2 | 3.92% | 3.92% | 3.92% | 3.92% | 3.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T01 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T02 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T03 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T04 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T05 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T06 | 52 | 3 | 5.77% | 5.77% | 5.77% | 5.77% | 5.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T01 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T02 | 49 | 10 | 20.41% | 20.41% | 20.41% | 20.41% | 20.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T03 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T04 | 51 | 1 | 1.96% | 1.96% | 1.96% | 1.96% | 1.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T05 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T06 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T01 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T02 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T03 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T04 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T05 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T06 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T01 | 54 | 8 | 14.81% | 14.81% | 14.81% | 14.81% | 14.81% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T02 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T03 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T04 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T05 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T06 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T01 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T02 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T03 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T04 | 54 | 11 | 20.37% | 20.37% | 20.37% | 20.37% | 20.37% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T05 | 51 | 9 | 17.65% | 17.65% | 17.65% | 17.65% | 17.65% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T06 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | INADMISSIBLE | RECOLLECT |
| P09 | T01 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T02 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T03 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T04 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T05 | 52 | 9 | 17.31% | 17.31% | 17.31% | 17.31% | 17.31% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T06 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T01 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T02 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T03 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T04 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T05 | 53 | 11 | 20.75% | 20.75% | 20.75% | 20.75% | 20.75% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T06 | 50 | 10 | 20.00% | 20.00% | 20.00% | 20.00% | 20.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T01 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P11 | T02 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T03 | 52 | 3 | 5.77% | 5.77% | 5.77% | 5.77% | 5.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T04 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T05 | 54 | 2 | 3.70% | 3.70% | 3.70% | 3.70% | 3.70% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T06 | 51 | 9 | 17.65% | 17.65% | 17.65% | 17.65% | 17.65% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T01 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T02 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T03 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T04 | 50 | 8 | 16.00% | 16.00% | 16.00% | 16.00% | 16.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T05 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P12 | T06 | 52 | 3 | 5.77% | 5.77% | 5.77% | 5.77% | 5.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T01 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T02 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T03 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T04 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T05 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T06 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T01 | 53 | 9 | 16.98% | 16.98% | 16.98% | 16.98% | 16.98% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T02 | 50 | 8 | 16.00% | 16.00% | 16.00% | 16.00% | 16.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T03 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T04 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | INADMISSIBLE | RECOLLECT |
| P14 | T05 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T06 | 54 | 8 | 14.81% | 14.81% | 14.81% | 14.81% | 14.81% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T01 | 54 | 2 | 3.70% | 3.70% | 3.70% | 3.70% | 3.70% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T02 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T03 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T04 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T05 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T06 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T01 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T02 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T03 | 49 | 9 | 18.37% | 18.37% | 18.37% | 18.37% | 18.37% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T04 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T05 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T06 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T01 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T02 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T03 | 50 | 2 | 4.00% | 4.00% | 4.00% | 4.00% | 4.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P17 | T04 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T05 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T06 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T01 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T02 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T03 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T04 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T05 | 53 | 11 | 20.75% | 20.75% | 20.75% | 20.75% | 20.75% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T06 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T01 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P19 | T02 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P19 | T03 | 52 | 50 | 96.15% | 96.15% | 96.15% | 96.15% | 96.15% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P19 | T04 | 49 | 49 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P19 | T05 | 54 | 54 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P19 | T06 | 51 | 51 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P20 | T01 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T02 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T03 | 53 | 2 | 3.77% | 3.77% | 3.77% | 3.77% | 3.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T04 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T05 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | INADMISSIBLE | RECOLLECT |
| P20 | T06 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T01 | 52 | 9 | 17.31% | 17.31% | 17.31% | 17.31% | 17.31% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T02 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T03 | 54 | 8 | 14.81% | 14.81% | 14.81% | 14.81% | 14.81% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T04 | 51 | 2 | 3.92% | 3.92% | 3.92% | 3.92% | 3.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T05 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T06 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T01 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T02 | 50 | 2 | 4.00% | 4.00% | 4.00% | 4.00% | 4.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P22 | T03 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T04 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T05 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T06 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T01 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T02 | 51 | 9 | 17.65% | 17.65% | 17.65% | 17.65% | 17.65% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T03 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T04 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T05 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T06 | 55 | 9 | 16.36% | 16.36% | 16.36% | 16.36% | 16.36% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T01 | 55 | 9 | 16.36% | 16.36% | 16.36% | 16.36% | 16.36% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T02 | 52 | 9 | 17.31% | 17.31% | 17.31% | 17.31% | 17.31% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T03 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T04 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T05 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T06 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |

## 重采/复核范围清单

- `P02` / `T06` [INADMISSIBLE] 参与比较比例 14.00%（活动 7/50）；需复核轨迹段序号范围 [21, 935]
    - 依据：完整性标记缺失/矛盾轨迹段 36 条（池 P02 时段 T06），相关段不进入分子或分母
    - 异常段：行3286 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行3296 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行3297 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行3298 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行3300 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行3301 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行3333 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行3344 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行3345 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行3357 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行3360 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行3365 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行3382 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行3387 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行3400 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行3401 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行3409 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行3427 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行3444 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行3448 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行3457 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行3460 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行3472 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行3473 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行3476 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行3478 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行3489 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行3504 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行3516 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行3537 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行3541 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行3551 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行3553 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行3559 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行3565 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行3585 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；
- `P03` / `T02` [INADMISSIBLE] 参与比较比例 14.55%（活动 8/55）；需复核轨迹段序号范围 [5, 938]
    - 依据：完整性标记缺失/矛盾轨迹段 39 条（池 P03 时段 T02），相关段不进入分子或分母
    - 异常段：行3898 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行3899 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行3906 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行3909 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行3919 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行3924 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行3944 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行3947 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行3965 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行3970 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行3973 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行3984 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行3985 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行3994 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行3996 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行4006 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行4018 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行4034 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行4039 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行4048 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行4060 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行4062 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行4068 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行4085 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行4096 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行4104 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行4109 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行4126 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行4128 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行4129 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行4159 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行4206 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行4222 鱼 F0038 seg=938 标记=`2` completeness_marker_contradictory；行4223 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行4237 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行4240 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行4243 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行4245 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行4250 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；
- `P08` / `T06` [INADMISSIBLE] 参与比较比例 6.25%（活动 3/48）；需复核轨迹段序号范围 [21, 927]
    - 依据：完整性标记缺失/矛盾轨迹段 28 条（池 P08 时段 T06），相关段不进入分子或分母
    - 异常段：行14299 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行14300 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行14304 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行14313 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行14319 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行14335 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行14346 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行14365 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行14387 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行14389 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行14397 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行14400 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行14405 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行14409 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行14422 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行14423 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行14431 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行14434 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行14447 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行14482 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行14486 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行14489 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行14503 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行14508 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行14515 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行14529 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行14536 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行14537 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；
- `P11` / `T01` [INADMISSIBLE] 参与比较比例 14.00%（活动 7/50）；需复核轨迹段序号范围 [1, 929]
    - 依据：完整性标记缺失/矛盾轨迹段 30 条（池 P11 时段 T01），相关段不进入分子或分母
    - 异常段：行18155 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行18160 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行18162 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行18166 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行18168 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行18197 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行18217 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行18228 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行18235 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行18266 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行18269 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行18282 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行18283 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行18292 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行18294 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行18296 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行18306 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行18322 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行18336 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行18343 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行18352 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行18353 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行18360 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行18361 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行18362 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行18364 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行18397 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行18413 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行18416 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行18445 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；
- `P12` / `T05` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P12 时段 T05），无可用轨迹记录
- `P14` / `T04` [INADMISSIBLE] 参与比较比例 9.62%（活动 5/52）；需复核轨迹段序号范围 [13, 927]
    - 依据：完整性标记缺失/矛盾轨迹段 28 条（池 P14 时段 T04），相关段不进入分子或分母
    - 异常段：行24180 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行24196 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行24209 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行24213 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行24218 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行24220 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行24234 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行24236 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行24249 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行24252 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行24254 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行24257 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行24259 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行24270 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行24283 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行24289 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行24340 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行24346 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行24352 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行24372 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行24374 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行24404 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行24406 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行24407 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行24419 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行24463 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行24476 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行24510 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；
- `P17` / `T03` [INADMISSIBLE] 参与比较比例 4.00%（活动 2/50）；需复核轨迹段序号范围 [9, 927]
    - 依据：完整性标记缺失/矛盾轨迹段 28 条（池 P17 时段 T03），相关段不进入分子或分母
    - 异常段：行29358 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行29371 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行29377 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行29381 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行29382 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行29388 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行29389 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行29402 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行29410 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行29420 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行29424 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行29441 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行29464 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行29480 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行29484 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行29497 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行29498 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行29521 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行29537 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行29540 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行29553 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行29597 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行29598 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行29599 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行29614 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行29626 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行29632 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行29661 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；
- `P19` / `T01` [DRIFT_REVIEW] 参与比较比例 10.00%（活动 5/50）；需复核轨迹段序号范围 [10, 12]
    - 依据：活动比例随观测时长漂移：首现池 P19，起始轨迹段序号 10，效应 72.92 个百分点
- `P19` / `T02` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P19 时段 T02），无可用轨迹记录
- `P19` / `T03` [DRIFT_REVIEW] 参与比较比例 96.15%（活动 50/52）；需复核轨迹段序号范围 [10, 36]
    - 依据：活动比例随观测时长漂移：首现池 P19，起始轨迹段序号 10，效应 72.92 个百分点
- `P19` / `T04` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 49/49）；需复核轨迹段序号范围 [10, 48]
    - 依据：活动比例随观测时长漂移：首现池 P19，起始轨迹段序号 10，效应 72.92 个百分点
- `P19` / `T05` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 54/54）；需复核轨迹段序号范围 [10, 60]
    - 依据：活动比例随观测时长漂移：首现池 P19，起始轨迹段序号 10，效应 72.92 个百分点
- `P19` / `T06` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 51/51）；需复核轨迹段序号范围 [10, 72]
    - 依据：活动比例随观测时长漂移：首现池 P19，起始轨迹段序号 10，效应 72.92 个百分点
- `P20` / `T05` [INADMISSIBLE] 参与比较比例 12.73%（活动 7/55）；需复核轨迹段序号范围 [17, 936]
    - 依据：完整性标记缺失/矛盾轨迹段 37 条（池 P20 时段 T05），相关段不进入分子或分母
    - 异常段：行35070 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行35078 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行35084 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行35085 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行35090 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行35106 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行35108 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行35109 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行35118 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行35130 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行35133 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行35136 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行35147 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行35149 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行35150 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行35151 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行35155 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行35165 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行35172 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行35177 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行35180 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行35213 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行35224 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行35234 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行35241 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行35245 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行35264 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行35281 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行35291 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行35311 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行35314 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行35321 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行35322 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行35351 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行35385 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行35387 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行35391 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；
- `P22` / `T02` [INADMISSIBLE] 参与比较比例 4.00%（活动 2/50）；需复核轨迹段序号范围 [5, 929]
    - 依据：完整性标记缺失/矛盾轨迹段 30 条（池 P22 时段 T02），相关段不进入分子或分母
    - 异常段：行37865 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行37869 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行37872 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行37881 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行37902 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行37910 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行37927 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行37936 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行37938 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行37947 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行37958 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行37963 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行37972 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行37974 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行37977 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行37982 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行37987 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行38010 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行38012 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行38019 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行38023 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行38032 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行38033 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行38045 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行38052 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行38054 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行38071 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行38082 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行38088 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行38096 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；

可入档池：P01 P04 P05 P06 P07 P09 P10 P13 P15 P16 P18 P21 P23 P24 

需重采/复核池：P02 P03 P08 P11 P12 P14 P17 P19 P20 P22 
