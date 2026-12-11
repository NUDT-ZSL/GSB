# 鱼苗短轨迹活动比例复核报告

- 台账：`/home/liang/feedback/uid42a8691e-default-1356/work/drift-suite/seed-005/ledger.txt`
- 记录行数：43038；处理耗时：5.40 ms；吞吐：7964910 行/秒；峰值 RSS：22.4 MiB

## 一致性底线

- 与逐池活动个体计数事实的活动数差合计：0；鱼只总数差合计：0；不一致池次：0
- 两口径最大逐池差值：0.000 个百分点（界限 1.5）
- 四种口径/处置组合的次序反转：池时段 0、池级 0（均须为 0）
- 保留的全程零活动池-鱼个体：3693；单轨迹池-鱼个体：0；分母鱼只-池次合计：7308
- 去重重复行：142；不可采信完整性异常段：250；整段缺测时段：2；不可采信池时段占比：6.94%（上限 20%）

## 漂移归属

- 首现池：`P06`；起始轨迹段序号：12
- 检出池：P06(seg≥12,Δ=0.726) 

## 逐池逐时段裁定

| 池 | 时段 | 鱼总数 | 活动数 | 规范比例 | fish/mask | fish/strict | pool/mask | pool/strict | 最大口径差pp | 裁定 | 处置 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| P01 | T01 | 55 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T02 | 52 | 2 | 3.85% | 3.85% | 3.85% | 3.85% | 3.85% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T03 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T04 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T05 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T06 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T01 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T02 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T03 | 50 | 8 | 16.00% | 16.00% | 16.00% | 16.00% | 16.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T04 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T05 | 52 | 1 | 1.92% | 1.92% | 1.92% | 1.92% | 1.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T06 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T01 | 49 | 12 | 24.49% | 24.49% | 24.49% | 24.49% | 24.49% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T02 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T03 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T04 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T05 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T06 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T01 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T02 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T03 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T04 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T05 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T06 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T01 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T02 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T03 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T04 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T05 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T06 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T01 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P06 | T02 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P06 | T03 | 54 | 17 | 31.48% | 31.48% | 31.48% | 31.48% | 31.48% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P06 | T04 | 51 | 51 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P06 | T05 | 48 | 48 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P06 | T06 | 53 | 50 | 94.34% | 94.34% | 94.34% | 94.34% | 94.34% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P07 | T01 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T02 | 50 | 8 | 16.00% | 16.00% | 16.00% | 16.00% | 16.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T03 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T04 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T05 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T06 | 54 | 2 | 3.70% | 3.70% | 3.70% | 3.70% | 3.70% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T01 | 54 | 8 | 14.81% | 14.81% | 14.81% | 14.81% | 14.81% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T02 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T03 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T04 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T05 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T06 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | INADMISSIBLE | RECOLLECT |
| P09 | T01 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T02 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T03 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T04 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T05 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T06 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T01 | 48 | 2 | 4.17% | 4.17% | 4.17% | 4.17% | 4.17% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T02 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T03 | 50 | 10 | 20.00% | 20.00% | 20.00% | 20.00% | 20.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T04 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T05 | 52 | 9 | 17.31% | 17.31% | 17.31% | 17.31% | 17.31% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T06 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T01 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | INADMISSIBLE | RECOLLECT |
| P11 | T02 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T03 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T04 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T05 | 53 | 10 | 18.87% | 18.87% | 18.87% | 18.87% | 18.87% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T06 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T01 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T02 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T03 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T04 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T05 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P12 | T06 | 51 | 3 | 5.88% | 5.88% | 5.88% | 5.88% | 5.88% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T01 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T02 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T03 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T04 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T05 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T06 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T01 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T02 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T03 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T04 | 51 | 9 | 17.65% | 17.65% | 17.65% | 17.65% | 17.65% | 0.00 | INADMISSIBLE | RECOLLECT |
| P14 | T05 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T06 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T01 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T02 | 50 | 2 | 4.00% | 4.00% | 4.00% | 4.00% | 4.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T03 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T04 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T05 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T06 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T01 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T02 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T03 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T04 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T05 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T06 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T01 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T02 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T03 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | INADMISSIBLE | RECOLLECT |
| P17 | T04 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T05 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T06 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T01 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T02 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T03 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T04 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T05 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T06 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T01 | 49 | 1 | 2.04% | 2.04% | 2.04% | 2.04% | 2.04% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T02 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P19 | T03 | 51 | 10 | 19.61% | 19.61% | 19.61% | 19.61% | 19.61% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T04 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T05 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T06 | 50 | 1 | 2.00% | 2.00% | 2.00% | 2.00% | 2.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T01 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T02 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T03 | 52 | 9 | 17.31% | 17.31% | 17.31% | 17.31% | 17.31% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T04 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T05 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | INADMISSIBLE | RECOLLECT |
| P20 | T06 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T01 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T02 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T03 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T04 | 50 | 8 | 16.00% | 16.00% | 16.00% | 16.00% | 16.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T05 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T06 | 52 | 2 | 3.85% | 3.85% | 3.85% | 3.85% | 3.85% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T01 | 52 | 2 | 3.85% | 3.85% | 3.85% | 3.85% | 3.85% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T02 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | INADMISSIBLE | RECOLLECT |
| P22 | T03 | 54 | 2 | 3.70% | 3.70% | 3.70% | 3.70% | 3.70% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T04 | 51 | 9 | 17.65% | 17.65% | 17.65% | 17.65% | 17.65% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T05 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T06 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T01 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T02 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T03 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T04 | 52 | 2 | 3.85% | 3.85% | 3.85% | 3.85% | 3.85% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T05 | 49 | 2 | 4.08% | 4.08% | 4.08% | 4.08% | 4.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T06 | 54 | 9 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T01 | 54 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T02 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T03 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T04 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T05 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T06 | 55 | 10 | 18.18% | 18.18% | 18.18% | 18.18% | 18.18% | 0.00 | ARCHIVE_OK | ARCHIVE |

## 重采/复核范围清单

- `P02` / `T06` [INADMISSIBLE] 参与比较比例 14.29%（活动 7/49）；需复核轨迹段序号范围 [21, 936]
    - 依据：完整性标记缺失/矛盾轨迹段 37 条（池 P02 时段 T06），相关段不进入分子或分母
    - 异常段：行3340 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行3351 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行3355 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行3356 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行3374 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行3378 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行3382 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行3384 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行3419 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行3430 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行3431 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行3437 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行3438 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行3443 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行3470 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行3491 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行3509 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行3510 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行3526 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行3529 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行3534 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行3543 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行3554 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行3560 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行3562 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行3588 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行3589 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行3607 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行3621 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行3623 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行3627 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行3630 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行3632 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行3636 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行3637 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行3648 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行3653 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；
- `P03` / `T02` [INADMISSIBLE] 参与比较比例 12.96%（活动 7/54）；需复核轨迹段序号范围 [5, 925]
    - 依据：完整性标记缺失/矛盾轨迹段 26 条（池 P03 时段 T02），相关段不进入分子或分母
    - 异常段：行3986 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行4001 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行4057 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行4076 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行4103 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行4113 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行4114 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行4123 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行4144 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行4150 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行4170 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行4174 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行4180 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行4182 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行4211 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行4237 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行4247 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行4249 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行4257 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行4259 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行4265 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行4268 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行4273 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行4287 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行4301 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行4305 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；
- `P06` / `T01` [DRIFT_REVIEW] 参与比较比例 11.54%（活动 6/52）；需复核轨迹段序号范围 [12, 12]
    - 依据：活动比例随观测时长漂移：首现池 P06，起始轨迹段序号 12，效应 72.65 个百分点
- `P06` / `T02` [DRIFT_REVIEW] 参与比较比例 6.12%（活动 3/49）；需复核轨迹段序号范围 [12, 24]
    - 依据：活动比例随观测时长漂移：首现池 P06，起始轨迹段序号 12，效应 72.65 个百分点
- `P06` / `T03` [DRIFT_REVIEW] 参与比较比例 31.48%（活动 17/54）；需复核轨迹段序号范围 [12, 36]
    - 依据：活动比例随观测时长漂移：首现池 P06，起始轨迹段序号 12，效应 72.65 个百分点
- `P06` / `T04` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 51/51）；需复核轨迹段序号范围 [12, 48]
    - 依据：活动比例随观测时长漂移：首现池 P06，起始轨迹段序号 12，效应 72.65 个百分点
- `P06` / `T05` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 48/48）；需复核轨迹段序号范围 [12, 60]
    - 依据：活动比例随观测时长漂移：首现池 P06，起始轨迹段序号 12，效应 72.65 个百分点
- `P06` / `T06` [DRIFT_REVIEW] 参与比较比例 94.34%（活动 50/53）；需复核轨迹段序号范围 [12, 72]
    - 依据：活动比例随观测时长漂移：首现池 P06，起始轨迹段序号 12，效应 72.65 个百分点
- `P08` / `T06` [INADMISSIBLE] 参与比较比例 5.45%（活动 3/55）；需复核轨迹段序号范围 [21, 928]
    - 依据：完整性标记缺失/矛盾轨迹段 29 条（池 P08 时段 T06），相关段不进入分子或分母
    - 异常段：行14254 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行14256 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行14263 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行14271 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行14276 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行14277 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行14291 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行14313 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行14323 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行14325 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行14329 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行14332 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行14334 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行14335 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行14337 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行14338 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行14382 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行14384 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行14391 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行14414 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行14422 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行14436 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行14441 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行14468 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行14487 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行14505 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行14529 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行14584 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行14591 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；
- `P11` / `T01` [INADMISSIBLE] 参与比较比例 12.24%（活动 6/49）；需复核轨迹段序号范围 [1, 930]
    - 依据：完整性标记缺失/矛盾轨迹段 31 条（池 P11 时段 T01），相关段不进入分子或分母
    - 异常段：行18192 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行18195 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行18202 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行18212 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行18213 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行18232 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行18235 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行18238 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行18247 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行18248 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行18265 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行18280 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行18297 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行18303 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行18305 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行18312 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行18325 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行18326 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行18333 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行18338 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行18343 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行18344 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行18349 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行18389 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行18412 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行18447 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行18450 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行18468 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行18480 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行18488 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行18489 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；
- `P12` / `T05` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P12 时段 T05），无可用轨迹记录
- `P14` / `T04` [INADMISSIBLE] 参与比较比例 17.65%（活动 9/51）；需复核轨迹段序号范围 [13, 928]
    - 依据：完整性标记缺失/矛盾轨迹段 29 条（池 P14 时段 T04），相关段不进入分子或分母
    - 异常段：行24262 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行24270 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行24278 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行24310 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行24330 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行24337 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行24377 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行24393 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行24394 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行24398 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行24401 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行24429 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行24432 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行24434 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行24441 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行24442 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行24452 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行24453 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行24454 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行24463 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行24465 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行24466 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行24479 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行24494 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行24506 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行24514 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行24531 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行24548 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行24561 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；
- `P17` / `T03` [INADMISSIBLE] 参与比较比例 16.33%（活动 8/49）；需复核轨迹段序号范围 [9, 928]
    - 依据：完整性标记缺失/矛盾轨迹段 29 条（池 P17 时段 T03），相关段不进入分子或分母
    - 异常段：行29409 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行29419 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行29424 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行29437 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行29469 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行29489 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行29492 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行29493 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行29500 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行29503 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行29513 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行29530 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行29531 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行29542 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行29544 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行29547 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行29593 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行29608 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行29647 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行29654 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行29656 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行29657 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行29675 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行29677 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行29681 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行29686 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行29688 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行29696 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行29710 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；
- `P19` / `T02` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P19 时段 T02），无可用轨迹记录
- `P20` / `T05` [INADMISSIBLE] 参与比较比例 9.26%（活动 5/54）；需复核轨迹段序号范围 [17, 937]
    - 依据：完整性标记缺失/矛盾轨迹段 38 条（池 P20 时段 T05），相关段不进入分子或分母
    - 异常段：行35123 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行35126 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行35145 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行35184 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行35185 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行35186 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行35200 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行35234 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行35245 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行35248 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行35267 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行35274 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行35283 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行35285 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行35290 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行35300 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行35307 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行35320 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行35326 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行35332 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行35336 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行35339 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行35345 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行35352 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行35362 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行35370 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行35371 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行35383 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行35406 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行35408 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行35410 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行35424 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行35436 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行35450 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行35452 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行35459 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行35464 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行35468 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；
- `P22` / `T02` [INADMISSIBLE] 参与比较比例 14.29%（活动 7/49）；需复核轨迹段序号范围 [5, 930]
    - 依据：完整性标记缺失/矛盾轨迹段 31 条（池 P22 时段 T02），相关段不进入分子或分母
    - 异常段：行37887 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行37888 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行37892 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行37905 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行37944 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行37960 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行37964 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行37965 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行37993 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行37998 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行38003 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行38011 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行38015 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行38030 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行38036 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行38047 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行38048 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行38054 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行38071 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行38077 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行38080 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行38086 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行38098 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行38114 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行38135 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行38141 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行38143 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行38149 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行38154 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行38177 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行38179 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；

可入档池：P01 P04 P05 P07 P09 P10 P13 P15 P16 P18 P21 P23 P24 

需重采/复核池：P02 P03 P06 P08 P11 P12 P14 P17 P19 P20 P22 
