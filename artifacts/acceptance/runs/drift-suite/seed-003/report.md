# 鱼苗短轨迹活动比例复核报告

- 台账：`/home/liang/feedback/uid42a8691e-default-1356/work/drift-suite/seed-003/ledger.txt`
- 记录行数：43008；处理耗时：4.31 ms；吞吐：9974382 行/秒；峰值 RSS：22.2 MiB

## 一致性底线

- 与逐池活动个体计数事实的活动数差合计：0；鱼只总数差合计：0；不一致池次：0
- 两口径最大逐池差值：0.000 个百分点（界限 1.5）
- 四种口径/处置组合的次序反转：池时段 0、池级 0（均须为 0）
- 保留的全程零活动池-鱼个体：3666；单轨迹池-鱼个体：0；分母鱼只-池次合计：7312
- 去重重复行：142；不可采信完整性异常段：248；整段缺测时段：2；不可采信池时段占比：6.94%（上限 20%）

## 漂移归属

- 首现池：`P04`；起始轨迹段序号：10
- 检出池：P04(seg≥10,Δ=0.692) 

## 逐池逐时段裁定

| 池 | 时段 | 鱼总数 | 活动数 | 规范比例 | fish/mask | fish/strict | pool/mask | pool/strict | 最大口径差pp | 裁定 | 处置 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| P01 | T01 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T02 | 50 | 1 | 2.00% | 2.00% | 2.00% | 2.00% | 2.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T03 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T04 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T05 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T06 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T01 | 54 | 8 | 14.81% | 14.81% | 14.81% | 14.81% | 14.81% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T02 | 51 | 2 | 3.92% | 3.92% | 3.92% | 3.92% | 3.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T03 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T04 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T05 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T06 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T01 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T02 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T03 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T04 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T05 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T06 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T01 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P04 | T02 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P04 | T03 | 50 | 46 | 92.00% | 92.00% | 92.00% | 92.00% | 92.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P04 | T04 | 55 | 53 | 96.36% | 96.36% | 96.36% | 96.36% | 96.36% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P04 | T05 | 52 | 52 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P04 | T06 | 49 | 47 | 95.92% | 95.92% | 95.92% | 95.92% | 95.92% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P05 | T01 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T02 | 54 | 11 | 20.37% | 20.37% | 20.37% | 20.37% | 20.37% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T03 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T04 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T05 | 53 | 9 | 16.98% | 16.98% | 16.98% | 16.98% | 16.98% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T06 | 50 | 9 | 18.00% | 18.00% | 18.00% | 18.00% | 18.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T01 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T02 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T03 | 52 | 9 | 17.31% | 17.31% | 17.31% | 17.31% | 17.31% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T04 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T05 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T06 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T01 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T02 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T03 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T04 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T05 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T06 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T01 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T02 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T03 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T04 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T05 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T06 | 53 | 9 | 16.98% | 16.98% | 16.98% | 16.98% | 16.98% | 0.00 | INADMISSIBLE | RECOLLECT |
| P09 | T01 | 53 | 10 | 18.87% | 18.87% | 18.87% | 18.87% | 18.87% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T02 | 50 | 8 | 16.00% | 16.00% | 16.00% | 16.00% | 16.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T03 | 55 | 9 | 16.36% | 16.36% | 16.36% | 16.36% | 16.36% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T04 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T05 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T06 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T01 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T02 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T03 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T04 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T05 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T06 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T01 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | INADMISSIBLE | RECOLLECT |
| P11 | T02 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T03 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T04 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T05 | 51 | 2 | 3.92% | 3.92% | 3.92% | 3.92% | 3.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T06 | 48 | 10 | 20.83% | 20.83% | 20.83% | 20.83% | 20.83% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T01 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T02 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T03 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T04 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T05 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P12 | T06 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T01 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T02 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T03 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T04 | 48 | 2 | 4.17% | 4.17% | 4.17% | 4.17% | 4.17% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T05 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T06 | 50 | 2 | 4.00% | 4.00% | 4.00% | 4.00% | 4.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T01 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T02 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T03 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T04 | 49 | 1 | 2.04% | 2.04% | 2.04% | 2.04% | 2.04% | 0.00 | INADMISSIBLE | RECOLLECT |
| P14 | T05 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T06 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T01 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T02 | 48 | 2 | 4.17% | 4.17% | 4.17% | 4.17% | 4.17% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T03 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T04 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T05 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T06 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T01 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T02 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T03 | 54 | 11 | 20.37% | 20.37% | 20.37% | 20.37% | 20.37% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T04 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T05 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T06 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T01 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T02 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T03 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | INADMISSIBLE | RECOLLECT |
| P17 | T04 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T05 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T06 | 54 | 9 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T01 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T02 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T03 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T04 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T05 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T06 | 55 | 2 | 3.64% | 3.64% | 3.64% | 3.64% | 3.64% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T01 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T02 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P19 | T03 | 49 | 2 | 4.08% | 4.08% | 4.08% | 4.08% | 4.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T04 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T05 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T06 | 48 | 2 | 4.17% | 4.17% | 4.17% | 4.17% | 4.17% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T01 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T02 | 53 | 10 | 18.87% | 18.87% | 18.87% | 18.87% | 18.87% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T03 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T04 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T05 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | INADMISSIBLE | RECOLLECT |
| P20 | T06 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T01 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T02 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T03 | 51 | 3 | 5.88% | 5.88% | 5.88% | 5.88% | 5.88% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T04 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T05 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T06 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T01 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T02 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | INADMISSIBLE | RECOLLECT |
| P22 | T03 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T04 | 49 | 9 | 18.37% | 18.37% | 18.37% | 18.37% | 18.37% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T05 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T06 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T01 | 51 | 11 | 21.57% | 21.57% | 21.57% | 21.57% | 21.57% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T02 | 48 | 9 | 18.75% | 18.75% | 18.75% | 18.75% | 18.75% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T03 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T04 | 50 | 2 | 4.00% | 4.00% | 4.00% | 4.00% | 4.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T05 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T06 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T01 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T02 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T03 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T04 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T05 | 48 | 2 | 4.17% | 4.17% | 4.17% | 4.17% | 4.17% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T06 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |

## 重采/复核范围清单

- `P02` / `T06` [INADMISSIBLE] 参与比较比例 5.45%（活动 3/55）；需复核轨迹段序号范围 [21, 934]
    - 依据：完整性标记缺失/矛盾轨迹段 35 条（池 P02 时段 T06），相关段不进入分子或分母
    - 异常段：行3359 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行3363 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行3370 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行3386 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行3390 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行3404 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行3411 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行3416 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行3430 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行3437 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行3453 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行3463 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行3466 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行3468 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行3498 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行3507 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行3536 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行3540 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行3544 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行3555 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行3568 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行3574 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行3582 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行3588 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行3595 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行3603 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行3615 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行3617 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行3622 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行3626 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行3641 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行3653 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行3677 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行3679 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行3692 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；
- `P03` / `T02` [INADMISSIBLE] 参与比较比例 13.46%（活动 7/52）；需复核轨迹段序号范围 [5, 937]
    - 依据：完整性标记缺失/矛盾轨迹段 38 条（池 P03 时段 T02），相关段不进入分子或分母
    - 异常段：行4041 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行4043 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行4047 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行4056 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行4062 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行4065 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行4066 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行4069 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行4078 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行4088 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行4097 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行4113 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行4116 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行4161 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行4171 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行4180 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行4208 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行4226 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行4230 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行4234 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行4235 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行4238 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行4244 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行4250 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行4251 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行4253 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行4266 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行4279 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行4293 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行4298 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行4300 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行4302 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行4307 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行4315 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行4316 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行4357 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行4361 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行4362 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；
- `P04` / `T01` [DRIFT_REVIEW] 参与比较比例 14.58%（活动 7/48）；需复核轨迹段序号范围 [10, 12]
    - 依据：活动比例随观测时长漂移：首现池 P04，起始轨迹段序号 10，效应 69.23 个百分点
- `P04` / `T02` [DRIFT_REVIEW] 参与比较比例 11.32%（活动 6/53）；需复核轨迹段序号范围 [10, 24]
    - 依据：活动比例随观测时长漂移：首现池 P04，起始轨迹段序号 10，效应 69.23 个百分点
- `P04` / `T03` [DRIFT_REVIEW] 参与比较比例 92.00%（活动 46/50）；需复核轨迹段序号范围 [10, 36]
    - 依据：活动比例随观测时长漂移：首现池 P04，起始轨迹段序号 10，效应 69.23 个百分点
- `P04` / `T04` [DRIFT_REVIEW] 参与比较比例 96.36%（活动 53/55）；需复核轨迹段序号范围 [10, 48]
    - 依据：活动比例随观测时长漂移：首现池 P04，起始轨迹段序号 10，效应 69.23 个百分点
- `P04` / `T05` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 52/52）；需复核轨迹段序号范围 [10, 60]
    - 依据：活动比例随观测时长漂移：首现池 P04，起始轨迹段序号 10，效应 69.23 个百分点
- `P04` / `T06` [DRIFT_REVIEW] 参与比较比例 95.92%（活动 47/49）；需复核轨迹段序号范围 [10, 72]
    - 依据：活动比例随观测时长漂移：首现池 P04，起始轨迹段序号 10，效应 69.23 个百分点
- `P08` / `T06` [INADMISSIBLE] 参与比较比例 16.98%（活动 9/53）；需复核轨迹段序号范围 [21, 926]
    - 依据：完整性标记缺失/矛盾轨迹段 27 条（池 P08 时段 T06），相关段不进入分子或分母
    - 异常段：行14280 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行14296 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行14298 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行14308 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行14328 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行14336 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行14337 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行14340 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行14349 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行14377 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行14381 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行14389 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行14399 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行14404 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行14417 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行14445 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行14447 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行14478 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行14510 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行14527 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行14542 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行14543 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行14544 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行14549 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行14556 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行14559 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行14585 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；
- `P11` / `T01` [INADMISSIBLE] 参与比较比例 7.27%（活动 4/55）；需复核轨迹段序号范围 [1, 928]
    - 依据：完整性标记缺失/矛盾轨迹段 29 条（池 P11 时段 T01），相关段不进入分子或分母
    - 异常段：行18228 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行18239 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行18245 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行18246 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行18260 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行18279 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行18309 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行18314 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行18330 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行18364 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行18392 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行18405 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行18409 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行18411 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行18416 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行18419 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行18420 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行18430 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行18437 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行18438 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行18453 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行18461 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行18462 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行18463 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行18471 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行18477 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行18498 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行18519 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行18521 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；
- `P12` / `T05` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P12 时段 T05），无可用轨迹记录
- `P14` / `T04` [INADMISSIBLE] 参与比较比例 2.04%（活动 1/49）；需复核轨迹段序号范围 [13, 926]
    - 依据：完整性标记缺失/矛盾轨迹段 27 条（池 P14 时段 T04），相关段不进入分子或分母
    - 异常段：行24276 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行24282 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行24283 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行24303 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行24313 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行24343 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行24345 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行24353 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行24369 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行24371 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行24372 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行24388 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行24398 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行24403 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行24412 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行24418 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行24424 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行24446 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行24449 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行24452 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行24477 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行24493 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行24518 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行24522 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行24543 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行24547 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行24562 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；
- `P17` / `T03` [INADMISSIBLE] 参与比较比例 9.09%（活动 5/55）；需复核轨迹段序号范围 [9, 926]
    - 依据：完整性标记缺失/矛盾轨迹段 27 条（池 P17 时段 T03），相关段不进入分子或分母
    - 异常段：行29403 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行29433 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行29467 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行29476 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行29484 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行29503 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行29508 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行29522 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行29545 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行29547 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行29558 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行29572 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行29595 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行29603 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行29618 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行29622 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行29627 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行29632 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行29635 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行29650 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行29669 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行29672 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行29692 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行29694 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行29696 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行29704 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行29719 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；
- `P19` / `T02` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P19 时段 T02），无可用轨迹记录
- `P20` / `T05` [INADMISSIBLE] 参与比较比例 13.46%（活动 7/52）；需复核轨迹段序号范围 [17, 935]
    - 依据：完整性标记缺失/矛盾轨迹段 36 条（池 P20 时段 T05），相关段不进入分子或分母
    - 异常段：行35173 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行35179 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行35183 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行35187 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行35190 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行35192 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行35196 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行35279 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行35282 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行35284 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行35286 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行35290 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行35298 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行35338 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行35340 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行35347 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行35348 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行35355 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行35369 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行35376 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行35394 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行35419 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行35422 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行35424 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行35432 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行35438 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行35441 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行35442 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行35444 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行35450 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行35451 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行35474 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行35475 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行35481 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行35487 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行35497 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；
- `P22` / `T02` [INADMISSIBLE] 参与比较比例 14.55%（活动 8/55）；需复核轨迹段序号范围 [5, 928]
    - 依据：完整性标记缺失/矛盾轨迹段 29 条（池 P22 时段 T02），相关段不进入分子或分母
    - 异常段：行37872 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行37891 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行37899 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行37923 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行37924 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行37928 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行37934 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行37950 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行37980 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行37985 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行37994 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行38001 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行38004 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行38010 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行38014 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行38021 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行38025 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行38028 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行38049 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行38050 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行38057 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行38075 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行38100 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行38137 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行38153 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行38154 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行38157 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行38158 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行38164 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；

可入档池：P01 P05 P06 P07 P09 P10 P13 P15 P16 P18 P21 P23 P24 

需重采/复核池：P02 P03 P04 P08 P11 P12 P14 P17 P19 P20 P22 
