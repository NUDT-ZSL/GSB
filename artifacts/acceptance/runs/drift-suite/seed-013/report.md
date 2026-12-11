# 鱼苗短轨迹活动比例复核报告

- 台账：`/home/liang/feedback/uid42a8691e-default-1356/work/drift-suite/seed-013/ledger.txt`
- 记录行数：43040；处理耗时：5.32 ms；吞吐：8097754 行/秒；峰值 RSS：22.6 MiB

## 一致性底线

- 与逐池活动个体计数事实的活动数差合计：0；鱼只总数差合计：0；不一致池次：0
- 两口径最大逐池差值：0.000 个百分点（界限 1.5）
- 四种口径/处置组合的次序反转：池时段 0、池级 0（均须为 0）
- 保留的全程零活动池-鱼个体：3794；单轨迹池-鱼个体：0；分母鱼只-池次合计：7308
- 去重重复行：142；不可采信完整性异常段：286；整段缺测时段：2；不可采信池时段占比：6.94%（上限 20%）

## 漂移归属

- 首现池：`P14`；起始轨迹段序号：10
- 检出池：P14(seg≥10,Δ=0.705) 

## 逐池逐时段裁定

| 池 | 时段 | 鱼总数 | 活动数 | 规范比例 | fish/mask | fish/strict | pool/mask | pool/strict | 最大口径差pp | 裁定 | 处置 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| P01 | T01 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T02 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T03 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T04 | 54 | 2 | 3.70% | 3.70% | 3.70% | 3.70% | 3.70% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T05 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T06 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T01 | 48 | 9 | 18.75% | 18.75% | 18.75% | 18.75% | 18.75% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T02 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T03 | 50 | 1 | 2.00% | 2.00% | 2.00% | 2.00% | 2.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T04 | 55 | 10 | 18.18% | 18.18% | 18.18% | 18.18% | 18.18% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T05 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T06 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T01 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T02 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T03 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T04 | 48 | 1 | 2.08% | 2.08% | 2.08% | 2.08% | 2.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T05 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T06 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T01 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T02 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T03 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T04 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T05 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T06 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T01 | 51 | 9 | 17.65% | 17.65% | 17.65% | 17.65% | 17.65% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T02 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T03 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T04 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T05 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T06 | 52 | 3 | 5.77% | 5.77% | 5.77% | 5.77% | 5.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T01 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T02 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T03 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T04 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T05 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T06 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T01 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T02 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T03 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T04 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T05 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T06 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T01 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T02 | 51 | 3 | 5.88% | 5.88% | 5.88% | 5.88% | 5.88% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T03 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T04 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T05 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T06 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | INADMISSIBLE | RECOLLECT |
| P09 | T01 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T02 | 52 | 2 | 3.85% | 3.85% | 3.85% | 3.85% | 3.85% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T03 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T04 | 54 | 2 | 3.70% | 3.70% | 3.70% | 3.70% | 3.70% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T05 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T06 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T01 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T02 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T03 | 50 | 2 | 4.00% | 4.00% | 4.00% | 4.00% | 4.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T04 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T05 | 52 | 3 | 5.77% | 5.77% | 5.77% | 5.77% | 5.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T06 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T01 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | INADMISSIBLE | RECOLLECT |
| P11 | T02 | 54 | 8 | 14.81% | 14.81% | 14.81% | 14.81% | 14.81% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T03 | 51 | 1 | 1.96% | 1.96% | 1.96% | 1.96% | 1.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T04 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T05 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T06 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T01 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T02 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T03 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T04 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T05 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P12 | T06 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T01 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T02 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T03 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T04 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T05 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T06 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T01 | 52 | 9 | 17.31% | 17.31% | 17.31% | 17.31% | 17.31% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P14 | T02 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P14 | T03 | 54 | 51 | 94.44% | 94.44% | 94.44% | 94.44% | 94.44% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P14 | T04 | 51 | 50 | 98.04% | 98.04% | 98.04% | 98.04% | 98.04% | 0.00 | INADMISSIBLE | RECOLLECT |
| P14 | T05 | 48 | 48 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P14 | T06 | 53 | 52 | 98.11% | 98.11% | 98.11% | 98.11% | 98.11% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P15 | T01 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T02 | 50 | 1 | 2.00% | 2.00% | 2.00% | 2.00% | 2.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T03 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T04 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T05 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T06 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T01 | 54 | 9 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T02 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T03 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T04 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T05 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T06 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T01 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T02 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T03 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | INADMISSIBLE | RECOLLECT |
| P17 | T04 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T05 | 51 | 3 | 5.88% | 5.88% | 5.88% | 5.88% | 5.88% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T06 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T01 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T02 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T03 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T04 | 55 | 9 | 16.36% | 16.36% | 16.36% | 16.36% | 16.36% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T05 | 52 | 10 | 19.23% | 19.23% | 19.23% | 19.23% | 19.23% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T06 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T01 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T02 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P19 | T03 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T04 | 48 | 2 | 4.17% | 4.17% | 4.17% | 4.17% | 4.17% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T05 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T06 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T01 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T02 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T03 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T04 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T05 | 54 | 8 | 14.81% | 14.81% | 14.81% | 14.81% | 14.81% | 0.00 | INADMISSIBLE | RECOLLECT |
| P20 | T06 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T01 | 51 | 1 | 1.96% | 1.96% | 1.96% | 1.96% | 1.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T02 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T03 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T04 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T05 | 55 | 15 | 27.27% | 27.27% | 27.27% | 27.27% | 27.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T06 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T01 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T02 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | INADMISSIBLE | RECOLLECT |
| P22 | T03 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T04 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T05 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T06 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T01 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T02 | 50 | 8 | 16.00% | 16.00% | 16.00% | 16.00% | 16.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T03 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T04 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T05 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T06 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T01 | 54 | 9 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T02 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T03 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T04 | 53 | 10 | 18.87% | 18.87% | 18.87% | 18.87% | 18.87% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T05 | 50 | 9 | 18.00% | 18.00% | 18.00% | 18.00% | 18.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T06 | 55 | 9 | 16.36% | 16.36% | 16.36% | 16.36% | 16.36% | 0.00 | ARCHIVE_OK | ARCHIVE |

## 重采/复核范围清单

- `P02` / `T06` [INADMISSIBLE] 参与比较比例 8.16%（活动 4/49）；需复核轨迹段序号范围 [21, 930]
    - 依据：完整性标记缺失/矛盾轨迹段 31 条（池 P02 时段 T06），相关段不进入分子或分母
    - 异常段：行3307 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行3319 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行3344 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行3361 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行3363 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行3385 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行3389 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行3391 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行3392 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行3403 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行3404 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行3409 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行3411 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行3462 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行3477 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行3486 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行3505 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行3506 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行3518 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行3519 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行3526 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行3530 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行3549 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行3564 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行3566 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行3569 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行3573 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行3594 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行3597 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行3603 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行3606 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；
- `P03` / `T02` [INADMISSIBLE] 参与比较比例 5.56%（活动 3/54）；需复核轨迹段序号范围 [5, 933]
    - 依据：完整性标记缺失/矛盾轨迹段 34 条（池 P03 时段 T02），相关段不进入分子或分母
    - 异常段：行3901 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行3904 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行3920 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行3930 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行3939 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行3940 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行3941 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行3946 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行3961 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行3962 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行3973 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行3996 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行4018 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行4027 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行4032 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行4043 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行4060 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行4062 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行4071 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行4072 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行4076 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行4082 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行4096 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行4101 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行4107 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行4135 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行4148 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行4166 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行4191 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行4193 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行4195 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行4202 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行4207 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行4237 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；
- `P08` / `T06` [INADMISSIBLE] 参与比较比例 9.09%（活动 5/55）；需复核轨迹段序号范围 [21, 936]
    - 依据：完整性标记缺失/矛盾轨迹段 37 条（池 P08 时段 T06），相关段不进入分子或分母
    - 异常段：行14201 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行14241 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行14248 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行14262 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行14274 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行14289 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行14290 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行14298 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行14305 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行14307 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行14313 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行14343 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行14360 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行14361 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行14366 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行14376 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行14389 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行14393 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行14400 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行14403 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行14404 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行14413 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行14417 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行14429 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行14438 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行14455 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行14468 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行14471 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行14473 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行14474 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行14475 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行14490 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行14516 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行14520 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行14530 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行14531 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行14532 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；
- `P11` / `T01` [INADMISSIBLE] 参与比较比例 14.29%（活动 7/49）；需复核轨迹段序号范围 [1, 938]
    - 依据：完整性标记缺失/矛盾轨迹段 39 条（池 P11 时段 T01），相关段不进入分子或分母
    - 异常段：行18165 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行18168 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行18170 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行18179 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行18181 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行18183 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行18185 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行18197 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行18198 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行18199 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行18201 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行18214 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行18216 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行18231 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行18232 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行18239 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行18262 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行18265 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行18272 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行18288 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行18302 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行18310 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行18315 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行18316 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行18322 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行18326 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行18328 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行18349 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行18366 鱼 F0038 seg=938 标记=`2` completeness_marker_contradictory；行18395 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行18397 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行18403 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行18410 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行18417 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行18419 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行18422 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行18429 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行18430 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行18448 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；
- `P12` / `T05` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P12 时段 T05），无可用轨迹记录
- `P14` / `T01` [DRIFT_REVIEW] 参与比较比例 17.31%（活动 9/52）；需复核轨迹段序号范围 [10, 12]
    - 依据：活动比例随观测时长漂移：首现池 P14，起始轨迹段序号 10，效应 70.51 个百分点
- `P14` / `T02` [DRIFT_REVIEW] 参与比较比例 12.24%（活动 6/49）；需复核轨迹段序号范围 [10, 24]
    - 依据：活动比例随观测时长漂移：首现池 P14，起始轨迹段序号 10，效应 70.51 个百分点
- `P14` / `T03` [DRIFT_REVIEW] 参与比较比例 94.44%（活动 51/54）；需复核轨迹段序号范围 [10, 36]
    - 依据：活动比例随观测时长漂移：首现池 P14，起始轨迹段序号 10，效应 70.51 个百分点
- `P14` / `T04` [INADMISSIBLE] 参与比较比例 98.04%（活动 50/51）；需复核轨迹段序号范围 [13, 936]
    - 依据：完整性标记缺失/矛盾轨迹段 37 条（池 P14 时段 T04），相关段不进入分子或分母
    - 异常段：行24178 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行24189 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行24201 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行24203 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行24211 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行24219 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行24224 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行24261 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行24264 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行24291 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行24298 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行24322 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行24327 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行24330 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行24332 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行24347 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行24349 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行24365 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行24368 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行24371 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行24377 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行24401 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行24407 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行24423 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行24427 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行24428 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行24429 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行24431 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行24439 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行24448 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行24468 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行24470 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行24484 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行24495 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行24498 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行24508 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行24510 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；
- `P14` / `T05` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 48/48）；需复核轨迹段序号范围 [10, 60]
    - 依据：活动比例随观测时长漂移：首现池 P14，起始轨迹段序号 10，效应 70.51 个百分点
- `P14` / `T06` [DRIFT_REVIEW] 参与比较比例 98.11%（活动 52/53）；需复核轨迹段序号范围 [10, 72]
    - 依据：活动比例随观测时长漂移：首现池 P14，起始轨迹段序号 10，效应 70.51 个百分点
- `P17` / `T03` [INADMISSIBLE] 参与比较比例 12.24%（活动 6/49）；需复核轨迹段序号范围 [9, 936]
    - 依据：完整性标记缺失/矛盾轨迹段 37 条（池 P17 时段 T03），相关段不进入分子或分母
    - 异常段：行29371 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行29384 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行29390 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行29398 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行29401 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行29421 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行29449 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行29453 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行29462 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行29483 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行29500 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行29506 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行29513 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行29526 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行29532 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行29542 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行29549 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行29550 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行29553 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行29557 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行29561 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行29562 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行29564 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行29580 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行29585 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行29591 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行29601 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行29604 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行29609 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行29610 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行29623 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行29624 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行29631 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行29640 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行29660 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行29681 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行29697 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；
- `P19` / `T02` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P19 时段 T02），无可用轨迹记录
- `P20` / `T05` [INADMISSIBLE] 参与比较比例 14.81%（活动 8/54）；需复核轨迹段序号范围 [17, 931]
    - 依据：完整性标记缺失/矛盾轨迹段 32 条（池 P20 时段 T05），相关段不进入分子或分母
    - 异常段：行35123 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行35127 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行35142 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行35151 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行35176 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行35182 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行35186 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行35194 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行35210 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行35219 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行35226 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行35237 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行35239 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行35256 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行35264 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行35272 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行35277 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行35279 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行35294 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行35301 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行35329 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行35330 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行35340 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行35349 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行35397 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行35402 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行35412 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行35416 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行35417 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行35421 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行35433 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行35438 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；
- `P22` / `T02` [INADMISSIBLE] 参与比较比例 6.12%（活动 3/49）；需复核轨迹段序号范围 [5, 938]
    - 依据：完整性标记缺失/矛盾轨迹段 39 条（池 P22 时段 T02），相关段不进入分子或分母
    - 异常段：行37847 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行37848 鱼 F0038 seg=938 标记=`2` completeness_marker_contradictory；行37858 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行37860 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行37869 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行37876 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行37914 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行37925 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行37933 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行37934 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行37937 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行37943 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行37944 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行37949 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行37957 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行37983 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行37986 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行37992 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行37993 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行38000 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行38002 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行38010 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行38024 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行38025 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行38033 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行38034 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行38041 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行38056 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行38062 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行38070 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行38086 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行38112 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行38114 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行38119 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行38122 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行38128 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行38136 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行38137 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行38156 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；

可入档池：P01 P04 P05 P06 P07 P09 P10 P13 P15 P16 P18 P21 P23 P24 

需重采/复核池：P02 P03 P08 P11 P12 P14 P17 P19 P20 P22 
