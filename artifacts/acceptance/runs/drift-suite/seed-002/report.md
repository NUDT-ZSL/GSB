# 鱼苗短轨迹活动比例复核报告

- 台账：`/home/liang/feedback/uid42a8691e-default-1356/work/drift-suite/seed-002/ledger.txt`
- 记录行数：43074；处理耗时：5.15 ms；吞吐：8363723 行/秒；峰值 RSS：21.7 MiB

## 一致性底线

- 与逐池活动个体计数事实的活动数差合计：0；鱼只总数差合计：0；不一致池次：0
- 两口径最大逐池差值：0.000 个百分点（界限 1.5）
- 四种口径/处置组合的次序反转：池时段 0、池级 0（均须为 0）
- 保留的全程零活动池-鱼个体：3778；单轨迹池-鱼个体：0；分母鱼只-池次合计：7306
- 去重重复行：142；不可采信完整性异常段：240；整段缺测时段：2；不可采信池时段占比：6.94%（上限 20%）

## 漂移归属

- 首现池：`P03`；起始轨迹段序号：9
- 检出池：P03(seg≥9,Δ=0.667) 

## 逐池逐时段裁定

| 池 | 时段 | 鱼总数 | 活动数 | 规范比例 | fish/mask | fish/strict | pool/mask | pool/strict | 最大口径差pp | 裁定 | 处置 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| P01 | T01 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T02 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T03 | 50 | 11 | 22.00% | 22.00% | 22.00% | 22.00% | 22.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T04 | 55 | 9 | 16.36% | 16.36% | 16.36% | 16.36% | 16.36% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T05 | 52 | 10 | 19.23% | 19.23% | 19.23% | 19.23% | 19.23% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T06 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T01 | 49 | 2 | 4.08% | 4.08% | 4.08% | 4.08% | 4.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T02 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T03 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T04 | 48 | 8 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T05 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T06 | 50 | 8 | 16.00% | 16.00% | 16.00% | 16.00% | 16.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T01 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P03 | T02 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T03 | 52 | 52 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P03 | T04 | 49 | 46 | 93.88% | 93.88% | 93.88% | 93.88% | 93.88% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P03 | T05 | 54 | 54 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P03 | T06 | 51 | 51 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P04 | T01 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T02 | 48 | 1 | 2.08% | 2.08% | 2.08% | 2.08% | 2.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T03 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T04 | 50 | 11 | 22.00% | 22.00% | 22.00% | 22.00% | 22.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T05 | 55 | 9 | 16.36% | 16.36% | 16.36% | 16.36% | 16.36% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T06 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T01 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T02 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T03 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T04 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T05 | 48 | 2 | 4.17% | 4.17% | 4.17% | 4.17% | 4.17% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T06 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T01 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T02 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T03 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T04 | 52 | 11 | 21.15% | 21.15% | 21.15% | 21.15% | 21.15% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T05 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T06 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T01 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T02 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T03 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T04 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T05 | 50 | 2 | 4.00% | 4.00% | 4.00% | 4.00% | 4.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T06 | 55 | 10 | 18.18% | 18.18% | 18.18% | 18.18% | 18.18% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T01 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T02 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T03 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T04 | 54 | 9 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T05 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T06 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | INADMISSIBLE | RECOLLECT |
| P09 | T01 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T02 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T03 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T04 | 55 | 9 | 16.36% | 16.36% | 16.36% | 16.36% | 16.36% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T05 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T06 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T01 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T02 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T03 | 51 | 2 | 3.92% | 3.92% | 3.92% | 3.92% | 3.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T04 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T05 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T06 | 50 | 2 | 4.00% | 4.00% | 4.00% | 4.00% | 4.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T01 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P11 | T02 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T03 | 52 | 3 | 5.77% | 5.77% | 5.77% | 5.77% | 5.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T04 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T05 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T06 | 51 | 10 | 19.61% | 19.61% | 19.61% | 19.61% | 19.61% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T01 | 51 | 9 | 17.65% | 17.65% | 17.65% | 17.65% | 17.65% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T02 | 48 | 10 | 20.83% | 20.83% | 20.83% | 20.83% | 20.83% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T03 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T04 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T05 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P12 | T06 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T01 | 52 | 2 | 3.85% | 3.85% | 3.85% | 3.85% | 3.85% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T02 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T03 | 54 | 9 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T04 | 51 | 1 | 1.96% | 1.96% | 1.96% | 1.96% | 1.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T05 | 48 | 1 | 2.08% | 2.08% | 2.08% | 2.08% | 2.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T06 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T01 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T02 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T03 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T04 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | INADMISSIBLE | RECOLLECT |
| P14 | T05 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T06 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T01 | 54 | 8 | 14.81% | 14.81% | 14.81% | 14.81% | 14.81% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T02 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T03 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T04 | 53 | 11 | 20.75% | 20.75% | 20.75% | 20.75% | 20.75% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T05 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T06 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T01 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T02 | 52 | 10 | 19.23% | 19.23% | 19.23% | 19.23% | 19.23% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T03 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T04 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T05 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T06 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T01 | 48 | 8 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T02 | 53 | 10 | 18.87% | 18.87% | 18.87% | 18.87% | 18.87% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T03 | 50 | 8 | 16.00% | 16.00% | 16.00% | 16.00% | 16.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P17 | T04 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T05 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T06 | 49 | 2 | 4.08% | 4.08% | 4.08% | 4.08% | 4.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T01 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T02 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T03 | 51 | 2 | 3.92% | 3.92% | 3.92% | 3.92% | 3.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T04 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T05 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T06 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T01 | 50 | 2 | 4.00% | 4.00% | 4.00% | 4.00% | 4.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T02 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P19 | T03 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T04 | 49 | 2 | 4.08% | 4.08% | 4.08% | 4.08% | 4.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T05 | 54 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T06 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T01 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T02 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T03 | 53 | 13 | 24.53% | 24.53% | 24.53% | 24.53% | 24.53% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T04 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T05 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | INADMISSIBLE | RECOLLECT |
| P20 | T06 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T01 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T02 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T03 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T04 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T05 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T06 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T01 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T02 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P22 | T03 | 55 | 1 | 1.82% | 1.82% | 1.82% | 1.82% | 1.82% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T04 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T05 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T06 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T01 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T02 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T03 | 48 | 8 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T04 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T05 | 50 | 8 | 16.00% | 16.00% | 16.00% | 16.00% | 16.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T06 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T01 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T02 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T03 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T04 | 54 | 10 | 18.52% | 18.52% | 18.52% | 18.52% | 18.52% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T05 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T06 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |

## 重采/复核范围清单

- `P02` / `T06` [INADMISSIBLE] 参与比较比例 16.00%（活动 8/50）；需复核轨迹段序号范围 [21, 933]
    - 依据：完整性标记缺失/矛盾轨迹段 34 条（池 P02 时段 T06），相关段不进入分子或分母
    - 异常段：行3329 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行3342 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行3347 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行3348 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行3357 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行3373 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行3378 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行3380 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行3383 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行3399 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行3413 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行3414 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行3418 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行3422 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行3433 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行3466 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行3489 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行3508 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行3511 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行3538 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行3543 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行3551 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行3586 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行3605 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行3614 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行3617 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行3626 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行3630 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行3637 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行3640 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行3641 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行3642 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行3643 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行3645 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；
- `P03` / `T01` [DRIFT_REVIEW] 参与比较比例 14.00%（活动 7/50）；需复核轨迹段序号范围 [9, 12]
    - 依据：活动比例随观测时长漂移：首现池 P03，起始轨迹段序号 9，效应 66.66 个百分点
- `P03` / `T02` [INADMISSIBLE] 参与比较比例 7.27%（活动 4/55）；需复核轨迹段序号范围 [5, 936]
    - 依据：完整性标记缺失/矛盾轨迹段 37 条（池 P03 时段 T02），相关段不进入分子或分母
    - 异常段：行3959 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行3963 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行3972 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行3977 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行3981 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行4007 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行4008 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行4021 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行4026 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行4031 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行4036 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行4037 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行4038 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行4049 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行4081 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行4088 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行4093 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行4119 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行4129 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行4131 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行4133 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行4139 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行4146 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行4161 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行4167 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行4171 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行4185 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行4199 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行4204 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行4242 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行4248 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行4259 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行4260 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行4266 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行4268 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行4275 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行4293 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；
- `P03` / `T03` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 52/52）；需复核轨迹段序号范围 [9, 36]
    - 依据：活动比例随观测时长漂移：首现池 P03，起始轨迹段序号 9，效应 66.66 个百分点
- `P03` / `T04` [DRIFT_REVIEW] 参与比较比例 93.88%（活动 46/49）；需复核轨迹段序号范围 [9, 48]
    - 依据：活动比例随观测时长漂移：首现池 P03，起始轨迹段序号 9，效应 66.66 个百分点
- `P03` / `T05` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 54/54）；需复核轨迹段序号范围 [9, 60]
    - 依据：活动比例随观测时长漂移：首现池 P03，起始轨迹段序号 9，效应 66.66 个百分点
- `P03` / `T06` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 51/51）；需复核轨迹段序号范围 [9, 72]
    - 依据：活动比例随观测时长漂移：首现池 P03，起始轨迹段序号 9，效应 66.66 个百分点
- `P08` / `T06` [INADMISSIBLE] 参与比较比例 14.58%（活动 7/48）；需复核轨迹段序号范围 [21, 925]
    - 依据：完整性标记缺失/矛盾轨迹段 26 条（池 P08 时段 T06），相关段不进入分子或分母
    - 异常段：行14283 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行14289 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行14300 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行14306 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行14307 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行14350 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行14361 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行14362 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行14363 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行14364 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行14370 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行14431 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行14434 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行14442 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行14443 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行14455 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行14469 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行14478 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行14503 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行14505 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行14533 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行14535 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行14538 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行14544 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行14559 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行14563 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；
- `P11` / `T01` [INADMISSIBLE] 参与比较比例 10.00%（活动 5/50）；需复核轨迹段序号范围 [1, 927]
    - 依据：完整性标记缺失/矛盾轨迹段 28 条（池 P11 时段 T01），相关段不进入分子或分母
    - 异常段：行18243 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行18265 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行18268 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行18272 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行18275 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行18283 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行18310 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行18315 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行18323 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行18325 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行18328 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行18354 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行18360 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行18384 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行18385 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行18390 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行18404 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行18412 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行18413 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行18433 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行18437 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行18443 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行18445 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行18452 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行18466 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行18470 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行18494 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行18501 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；
- `P12` / `T05` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P12 时段 T05），无可用轨迹记录
- `P14` / `T04` [INADMISSIBLE] 参与比较比例 9.62%（活动 5/52）；需复核轨迹段序号范围 [13, 925]
    - 依据：完整性标记缺失/矛盾轨迹段 26 条（池 P14 时段 T04），相关段不进入分子或分母
    - 异常段：行24280 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行24283 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行24305 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行24306 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行24328 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行24331 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行24338 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行24339 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行24375 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行24380 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行24410 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行24417 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行24426 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行24430 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行24481 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行24491 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行24503 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行24506 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行24531 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行24536 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行24540 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行24541 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行24545 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行24560 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行24575 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行24582 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；
- `P17` / `T03` [INADMISSIBLE] 参与比较比例 16.00%（活动 8/50）；需复核轨迹段序号范围 [9, 925]
    - 依据：完整性标记缺失/矛盾轨迹段 26 条（池 P17 时段 T03），相关段不进入分子或分母
    - 异常段：行29441 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行29452 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行29464 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行29466 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行29478 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行29487 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行29518 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行29524 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行29530 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行29545 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行29557 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行29559 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行29578 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行29598 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行29610 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行29616 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行29625 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行29638 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行29655 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行29669 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行29681 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行29695 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行29733 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行29735 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行29740 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行29745 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；
- `P19` / `T02` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P19 时段 T02），无可用轨迹记录
- `P20` / `T05` [INADMISSIBLE] 参与比较比例 9.09%（活动 5/55）；需复核轨迹段序号范围 [17, 934]
    - 依据：完整性标记缺失/矛盾轨迹段 35 条（池 P20 时段 T05），相关段不进入分子或分母
    - 异常段：行35159 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行35160 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行35170 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行35185 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行35209 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行35217 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行35220 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行35237 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行35271 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行35273 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行35278 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行35285 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行35292 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行35297 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行35303 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行35304 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行35315 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行35333 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行35355 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行35357 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行35368 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行35373 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行35381 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行35387 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行35425 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行35428 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行35429 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行35440 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行35442 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行35448 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行35451 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行35462 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行35466 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行35477 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行35487 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；
- `P22` / `T02` [INADMISSIBLE] 参与比较比例 8.00%（活动 4/50）；需复核轨迹段序号范围 [5, 927]
    - 依据：完整性标记缺失/矛盾轨迹段 28 条（池 P22 时段 T02），相关段不进入分子或分母
    - 异常段：行37952 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行37964 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行37975 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行37978 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行37982 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行37995 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行37998 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行37999 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行38018 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行38028 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行38058 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行38067 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行38073 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行38088 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行38094 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行38095 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行38097 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行38098 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行38099 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行38102 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行38113 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行38177 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行38182 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行38186 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行38206 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行38226 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行38238 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行38244 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；

可入档池：P01 P04 P05 P06 P07 P09 P10 P13 P15 P16 P18 P21 P23 P24 

需重采/复核池：P02 P03 P08 P11 P12 P14 P17 P19 P20 P22 
