# 鱼苗短轨迹活动比例复核报告

- 台账：`/home/liang/feedback/uid42a8691e-default-1356/work/drift-suite/seed-015/ledger.txt`
- 记录行数：43120；处理耗时：4.70 ms；吞吐：9167696 行/秒；峰值 RSS：22.6 MiB

## 一致性底线

- 与逐池活动个体计数事实的活动数差合计：0；鱼只总数差合计：0；不一致池次：0
- 两口径最大逐池差值：0.000 个百分点（界限 1.5）
- 四种口径/处置组合的次序反转：池时段 0、池级 0（均须为 0）
- 保留的全程零活动池-鱼个体：3682；单轨迹池-鱼个体：0；分母鱼只-池次合计：7320
- 去重重复行：142；不可采信完整性异常段：274；整段缺测时段：2；不可采信池时段占比：6.94%（上限 20%）

## 漂移归属

- 首现池：`P16`；起始轨迹段序号：12
- 检出池：P03(seg≥9,Δ=-0.109) P16(seg≥12,Δ=0.718) 

## 逐池逐时段裁定

| 池 | 时段 | 鱼总数 | 活动数 | 规范比例 | fish/mask | fish/strict | pool/mask | pool/strict | 最大口径差pp | 裁定 | 处置 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| P01 | T01 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T02 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T03 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T04 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T05 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T06 | 50 | 9 | 18.00% | 18.00% | 18.00% | 18.00% | 18.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T01 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T02 | 55 | 9 | 16.36% | 16.36% | 16.36% | 16.36% | 16.36% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T03 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T04 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T05 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T06 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T01 | 51 | 11 | 21.57% | 21.57% | 21.57% | 21.57% | 21.57% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T02 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T03 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T04 | 50 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T05 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T06 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T01 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T02 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T03 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T04 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T05 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T06 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T01 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T02 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T03 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T04 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T05 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T06 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T01 | 54 | 8 | 14.81% | 14.81% | 14.81% | 14.81% | 14.81% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T02 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T03 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T04 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T05 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T06 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T01 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T02 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T03 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T04 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T05 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T06 | 48 | 2 | 4.17% | 4.17% | 4.17% | 4.17% | 4.17% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T01 | 48 | 8 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T02 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T03 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T04 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T05 | 52 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T06 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | INADMISSIBLE | RECOLLECT |
| P09 | T01 | 49 | 1 | 2.04% | 2.04% | 2.04% | 2.04% | 2.04% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T02 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T03 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T04 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T05 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T06 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T01 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T02 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T03 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T04 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T05 | 54 | 8 | 14.81% | 14.81% | 14.81% | 14.81% | 14.81% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T06 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T01 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | INADMISSIBLE | RECOLLECT |
| P11 | T02 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T03 | 53 | 2 | 3.77% | 3.77% | 3.77% | 3.77% | 3.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T04 | 50 | 10 | 20.00% | 20.00% | 20.00% | 20.00% | 20.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T05 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T06 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T01 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T02 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T03 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T04 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T05 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P12 | T06 | 53 | 9 | 16.98% | 16.98% | 16.98% | 16.98% | 16.98% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T01 | 53 | 2 | 3.77% | 3.77% | 3.77% | 3.77% | 3.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T02 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T03 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T04 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T05 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T06 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T01 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T02 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T03 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T04 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | INADMISSIBLE | RECOLLECT |
| P14 | T05 | 50 | 9 | 18.00% | 18.00% | 18.00% | 18.00% | 18.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T06 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T01 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T02 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T03 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T04 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T05 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T06 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T01 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P16 | T02 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P16 | T03 | 50 | 17 | 34.00% | 34.00% | 34.00% | 34.00% | 34.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P16 | T04 | 55 | 55 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P16 | T05 | 52 | 52 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P16 | T06 | 49 | 49 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P17 | T01 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T02 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T03 | 51 | 9 | 17.65% | 17.65% | 17.65% | 17.65% | 17.65% | 0.00 | INADMISSIBLE | RECOLLECT |
| P17 | T04 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T05 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T06 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T01 | 50 | 8 | 16.00% | 16.00% | 16.00% | 16.00% | 16.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T02 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T03 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T04 | 49 | 12 | 24.49% | 24.49% | 24.49% | 24.49% | 24.49% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T05 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T06 | 51 | 2 | 3.92% | 3.92% | 3.92% | 3.92% | 3.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T01 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T02 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P19 | T03 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T04 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T05 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T06 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T01 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T02 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T03 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T04 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T05 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | INADMISSIBLE | RECOLLECT |
| P20 | T06 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T01 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T02 | 50 | 9 | 18.00% | 18.00% | 18.00% | 18.00% | 18.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T03 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T04 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T05 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T06 | 54 | 12 | 22.22% | 22.22% | 22.22% | 22.22% | 22.22% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T01 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T02 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | INADMISSIBLE | RECOLLECT |
| P22 | T03 | 48 | 8 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T04 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T05 | 50 | 9 | 18.00% | 18.00% | 18.00% | 18.00% | 18.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T06 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T01 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T02 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T03 | 49 | 9 | 18.37% | 18.37% | 18.37% | 18.37% | 18.37% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T04 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T05 | 51 | 11 | 21.57% | 21.57% | 21.57% | 21.57% | 21.57% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T06 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T01 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T02 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T03 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T04 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T05 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T06 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |

## 重采/复核范围清单

- `P02` / `T06` [INADMISSIBLE] 参与比较比例 15.69%（活动 8/51）；需复核轨迹段序号范围 [21, 932]
    - 依据：完整性标记缺失/矛盾轨迹段 33 条（池 P02 时段 T06），相关段不进入分子或分母
    - 异常段：行3289 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行3290 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行3293 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行3297 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行3304 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行3305 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行3314 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行3351 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行3356 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行3360 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行3363 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行3365 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行3409 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行3412 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行3413 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行3443 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行3472 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行3474 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行3496 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行3503 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行3510 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行3517 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行3522 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行3555 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行3556 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行3560 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行3588 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行3592 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行3594 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行3598 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行3604 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行3605 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行3610 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；
- `P03` / `T02` [INADMISSIBLE] 参与比较比例 14.58%（活动 7/48）；需复核轨迹段序号范围 [5, 935]
    - 依据：完整性标记缺失/矛盾轨迹段 36 条（池 P03 时段 T02），相关段不进入分子或分母
    - 异常段：行3908 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行3914 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行3915 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行3918 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行3923 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行3930 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行3972 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行3978 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行3980 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行3991 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行3997 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行3999 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行4020 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行4026 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行4036 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行4053 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行4058 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行4062 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行4068 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行4087 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行4088 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行4102 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行4107 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行4115 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行4117 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行4122 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行4123 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行4135 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行4137 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行4148 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行4153 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行4174 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行4178 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行4185 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行4193 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行4195 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；
- `P08` / `T06` [INADMISSIBLE] 参与比较比例 8.16%（活动 4/49）；需复核轨迹段序号范围 [21, 938]
    - 依据：完整性标记缺失/矛盾轨迹段 39 条（池 P08 时段 T06），相关段不进入分子或分母
    - 异常段：行14240 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行14249 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行14259 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行14269 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行14271 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行14277 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行14280 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行14286 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行14289 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行14317 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行14321 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行14326 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行14330 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行14342 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行14346 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行14362 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行14380 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行14389 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行14390 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行14402 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行14405 鱼 F0038 seg=938 标记=`2` completeness_marker_contradictory；行14408 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行14410 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行14417 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行14421 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行14443 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行14451 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行14458 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行14459 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行14474 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行14481 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行14486 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行14505 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行14506 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行14521 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行14522 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行14526 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行14538 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行14544 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；
- `P11` / `T01` [INADMISSIBLE] 参与比较比例 15.69%（活动 8/51）；需复核轨迹段序号范围 [1, 926]
    - 依据：完整性标记缺失/矛盾轨迹段 27 条（池 P11 时段 T01），相关段不进入分子或分母
    - 异常段：行18179 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行18181 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行18186 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行18189 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行18194 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行18226 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行18228 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行18247 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行18255 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行18285 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行18290 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行18311 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行18313 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行18314 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行18318 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行18328 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行18330 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行18336 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行18349 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行18359 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行18364 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行18387 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行18401 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行18408 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行18431 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行18469 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行18478 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；
- `P12` / `T05` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P12 时段 T05），无可用轨迹记录
- `P14` / `T04` [INADMISSIBLE] 参与比较比例 15.09%（活动 8/53）；需复核轨迹段序号范围 [13, 938]
    - 依据：完整性标记缺失/矛盾轨迹段 39 条（池 P14 时段 T04），相关段不进入分子或分母
    - 异常段：行24255 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行24256 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行24260 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行24275 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行24278 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行24288 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行24317 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行24326 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行24340 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行24346 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行24356 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行24357 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行24362 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行24363 鱼 F0038 seg=938 标记=`2` completeness_marker_contradictory；行24367 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行24368 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行24372 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行24378 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行24385 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行24388 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行24392 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行24393 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行24395 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行24408 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行24416 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行24418 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行24434 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行24463 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行24474 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行24494 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行24499 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行24504 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行24527 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行24541 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行24542 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行24552 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行24556 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行24568 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行24596 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；
- `P16` / `T01` [DRIFT_REVIEW] 参与比较比例 12.50%（活动 6/48）；需复核轨迹段序号范围 [12, 12]
    - 依据：活动比例随观测时长漂移：首现池 P16，起始轨迹段序号 12，效应 71.84 个百分点
- `P16` / `T02` [DRIFT_REVIEW] 参与比较比例 11.32%（活动 6/53）；需复核轨迹段序号范围 [12, 24]
    - 依据：活动比例随观测时长漂移：首现池 P16，起始轨迹段序号 12，效应 71.84 个百分点
- `P16` / `T03` [DRIFT_REVIEW] 参与比较比例 34.00%（活动 17/50）；需复核轨迹段序号范围 [12, 36]
    - 依据：活动比例随观测时长漂移：首现池 P16，起始轨迹段序号 12，效应 71.84 个百分点
- `P16` / `T04` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 55/55）；需复核轨迹段序号范围 [12, 48]
    - 依据：活动比例随观测时长漂移：首现池 P16，起始轨迹段序号 12，效应 71.84 个百分点
- `P16` / `T05` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 52/52）；需复核轨迹段序号范围 [12, 60]
    - 依据：活动比例随观测时长漂移：首现池 P16，起始轨迹段序号 12，效应 71.84 个百分点
- `P16` / `T06` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 49/49）；需复核轨迹段序号范围 [12, 72]
    - 依据：活动比例随观测时长漂移：首现池 P16，起始轨迹段序号 12，效应 71.84 个百分点
- `P17` / `T03` [INADMISSIBLE] 参与比较比例 17.65%（活动 9/51）；需复核轨迹段序号范围 [9, 938]
    - 依据：完整性标记缺失/矛盾轨迹段 39 条（池 P17 时段 T03），相关段不进入分子或分母
    - 异常段：行29416 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行29418 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行29440 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行29445 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行29447 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行29456 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行29461 鱼 F0038 seg=938 标记=`2` completeness_marker_contradictory；行29490 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行29493 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行29499 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行29507 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行29521 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行29524 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行29537 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行29541 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行29554 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行29557 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行29560 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行29561 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行29569 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行29572 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行29578 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行29588 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行29602 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行29607 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行29613 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行29622 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行29627 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行29631 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行29656 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行29659 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行29661 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行29667 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行29671 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行29691 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行29699 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行29704 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行29723 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行29724 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；
- `P19` / `T02` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P19 时段 T02），无可用轨迹记录
- `P20` / `T05` [INADMISSIBLE] 参与比较比例 6.25%（活动 3/48）；需复核轨迹段序号范围 [17, 933]
    - 依据：完整性标记缺失/矛盾轨迹段 34 条（池 P20 时段 T05），相关段不进入分子或分母
    - 异常段：行35236 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行35240 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行35249 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行35257 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行35260 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行35262 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行35263 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行35268 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行35270 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行35276 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行35298 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行35301 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行35303 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行35324 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行35341 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行35346 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行35347 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行35348 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行35349 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行35355 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行35375 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行35379 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行35382 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行35386 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行35392 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行35416 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行35419 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行35429 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行35443 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行35453 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行35462 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行35465 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行35482 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行35509 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；
- `P22` / `T02` [INADMISSIBLE] 参与比较比例 11.76%（活动 6/51）；需复核轨迹段序号范围 [5, 926]
    - 依据：完整性标记缺失/矛盾轨迹段 27 条（池 P22 时段 T02），相关段不进入分子或分母
    - 异常段：行37952 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行37953 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行37965 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行37967 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行37970 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行38008 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行38022 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行38024 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行38068 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行38071 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行38072 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行38086 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行38087 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行38089 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行38092 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行38110 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行38122 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行38151 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行38164 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行38171 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行38181 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行38191 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行38220 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行38221 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行38223 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行38225 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行38261 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；

可入档池：P01 P04 P05 P06 P07 P09 P10 P13 P15 P18 P21 P23 P24 

需重采/复核池：P02 P03 P08 P11 P12 P14 P16 P17 P19 P20 P22 
