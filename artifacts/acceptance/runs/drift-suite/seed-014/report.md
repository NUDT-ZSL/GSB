# 鱼苗短轨迹活动比例复核报告

- 台账：`/home/liang/feedback/uid42a8691e-default-1356/work/drift-suite/seed-014/ledger.txt`
- 记录行数：43066；处理耗时：6.34 ms；吞吐：6791181 行/秒；峰值 RSS：22.6 MiB

## 一致性底线

- 与逐池活动个体计数事实的活动数差合计：0；鱼只总数差合计：0；不一致池次：0
- 两口径最大逐池差值：0.000 个百分点（界限 1.5）
- 四种口径/处置组合的次序反转：池时段 0、池级 0（均须为 0）
- 保留的全程零活动池-鱼个体：3679；单轨迹池-鱼个体：0；分母鱼只-池次合计：7314
- 去重重复行：142；不可采信完整性异常段：266；整段缺测时段：2；不可采信池时段占比：6.94%（上限 20%）

## 漂移归属

- 首现池：`P15`；起始轨迹段序号：11
- 检出池：P15(seg≥11,Δ=0.684) 

## 逐池逐时段裁定

| 池 | 时段 | 鱼总数 | 活动数 | 规范比例 | fish/mask | fish/strict | pool/mask | pool/strict | 最大口径差pp | 裁定 | 处置 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| P01 | T01 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T02 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T03 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T04 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T05 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T06 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T01 | 53 | 10 | 18.87% | 18.87% | 18.87% | 18.87% | 18.87% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T02 | 50 | 9 | 18.00% | 18.00% | 18.00% | 18.00% | 18.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T03 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T04 | 52 | 3 | 5.77% | 5.77% | 5.77% | 5.77% | 5.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T05 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T06 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T01 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T02 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T03 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T04 | 53 | 9 | 16.98% | 16.98% | 16.98% | 16.98% | 16.98% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T05 | 50 | 9 | 18.00% | 18.00% | 18.00% | 18.00% | 18.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T06 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T01 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T02 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T03 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T04 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T05 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T06 | 48 | 8 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T01 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T02 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T03 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T04 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T05 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T06 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T01 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T02 | 54 | 9 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T03 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T04 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T05 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T06 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T01 | 50 | 8 | 16.00% | 16.00% | 16.00% | 16.00% | 16.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T02 | 55 | 11 | 20.00% | 20.00% | 20.00% | 20.00% | 20.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T03 | 52 | 3 | 5.77% | 5.77% | 5.77% | 5.77% | 5.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T04 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T05 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T06 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T01 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T02 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T03 | 53 | 9 | 16.98% | 16.98% | 16.98% | 16.98% | 16.98% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T04 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T05 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T06 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | INADMISSIBLE | RECOLLECT |
| P09 | T01 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T02 | 49 | 11 | 22.45% | 22.45% | 22.45% | 22.45% | 22.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T03 | 54 | 8 | 14.81% | 14.81% | 14.81% | 14.81% | 14.81% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T04 | 51 | 2 | 3.92% | 3.92% | 3.92% | 3.92% | 3.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T05 | 48 | 8 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T06 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T01 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T02 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T03 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T04 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T05 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T06 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T01 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | INADMISSIBLE | RECOLLECT |
| P11 | T02 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T03 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T04 | 53 | 9 | 16.98% | 16.98% | 16.98% | 16.98% | 16.98% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T05 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T06 | 55 | 12 | 21.82% | 21.82% | 21.82% | 21.82% | 21.82% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T01 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T02 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T03 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T04 | 54 | 1 | 1.85% | 1.85% | 1.85% | 1.85% | 1.85% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T05 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P12 | T06 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T01 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T02 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T03 | 50 | 9 | 18.00% | 18.00% | 18.00% | 18.00% | 18.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T04 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T05 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T06 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T01 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T02 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T03 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T04 | 48 | 9 | 18.75% | 18.75% | 18.75% | 18.75% | 18.75% | 0.00 | INADMISSIBLE | RECOLLECT |
| P14 | T05 | 53 | 2 | 3.77% | 3.77% | 3.77% | 3.77% | 3.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T06 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T01 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P15 | T02 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P15 | T03 | 52 | 42 | 80.77% | 80.77% | 80.77% | 80.77% | 80.77% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P15 | T04 | 49 | 48 | 97.96% | 97.96% | 97.96% | 97.96% | 97.96% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P15 | T05 | 54 | 53 | 98.15% | 98.15% | 98.15% | 98.15% | 98.15% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P15 | T06 | 51 | 49 | 96.08% | 96.08% | 96.08% | 96.08% | 96.08% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P16 | T01 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T02 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T03 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T04 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T05 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T06 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T01 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T02 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T03 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | INADMISSIBLE | RECOLLECT |
| P17 | T04 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T05 | 48 | 2 | 4.17% | 4.17% | 4.17% | 4.17% | 4.17% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T06 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T01 | 53 | 9 | 16.98% | 16.98% | 16.98% | 16.98% | 16.98% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T02 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T03 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T04 | 52 | 3 | 5.77% | 5.77% | 5.77% | 5.77% | 5.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T05 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T06 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T01 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T02 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P19 | T03 | 48 | 11 | 22.92% | 22.92% | 22.92% | 22.92% | 22.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T04 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T05 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T06 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T01 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T02 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T03 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T04 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T05 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | INADMISSIBLE | RECOLLECT |
| P20 | T06 | 48 | 11 | 22.92% | 22.92% | 22.92% | 22.92% | 22.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T01 | 48 | 2 | 4.17% | 4.17% | 4.17% | 4.17% | 4.17% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T02 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T03 | 50 | 9 | 18.00% | 18.00% | 18.00% | 18.00% | 18.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T04 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T05 | 52 | 12 | 23.08% | 23.08% | 23.08% | 23.08% | 23.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T06 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T01 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T02 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | INADMISSIBLE | RECOLLECT |
| P22 | T03 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T04 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T05 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T06 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T01 | 50 | 9 | 18.00% | 18.00% | 18.00% | 18.00% | 18.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T02 | 55 | 2 | 3.64% | 3.64% | 3.64% | 3.64% | 3.64% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T03 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T04 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T05 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T06 | 51 | 1 | 1.96% | 1.96% | 1.96% | 1.96% | 1.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T01 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T02 | 48 | 2 | 4.17% | 4.17% | 4.17% | 4.17% | 4.17% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T03 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T04 | 50 | 8 | 16.00% | 16.00% | 16.00% | 16.00% | 16.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T05 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T06 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |

## 重采/复核范围清单

- `P02` / `T06` [INADMISSIBLE] 参与比较比例 9.26%（活动 5/54）；需复核轨迹段序号范围 [21, 931]
    - 依据：完整性标记缺失/矛盾轨迹段 32 条（池 P02 时段 T06），相关段不进入分子或分母
    - 异常段：行3339 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行3347 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行3348 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行3365 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行3379 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行3384 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行3392 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行3417 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行3420 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行3446 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行3447 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行3454 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行3455 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行3467 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行3481 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行3482 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行3484 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行3504 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行3531 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行3546 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行3561 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行3568 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行3578 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行3580 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行3588 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行3591 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行3592 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行3604 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行3611 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行3614 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行3623 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行3639 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；
- `P03` / `T02` [INADMISSIBLE] 参与比较比例 9.80%（活动 5/51）；需复核轨迹段序号范围 [5, 934]
    - 依据：完整性标记缺失/矛盾轨迹段 35 条（池 P03 时段 T02），相关段不进入分子或分母
    - 异常段：行3952 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行3953 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行3955 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行3960 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行3965 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行3971 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行3975 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行3983 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行3986 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行3993 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行4003 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行4010 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行4011 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行4012 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行4014 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行4016 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行4028 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行4056 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行4113 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行4122 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行4126 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行4132 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行4136 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行4141 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行4146 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行4163 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行4166 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行4193 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行4224 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行4227 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行4234 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行4243 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行4267 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行4273 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行4275 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；
- `P08` / `T06` [INADMISSIBLE] 参与比较比例 15.38%（活动 8/52）；需复核轨迹段序号范围 [21, 937]
    - 依据：完整性标记缺失/矛盾轨迹段 38 条（池 P08 时段 T06），相关段不进入分子或分母
    - 异常段：行14234 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行14241 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行14259 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行14268 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行14293 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行14301 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行14345 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行14346 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行14362 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行14364 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行14369 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行14371 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行14375 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行14390 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行14413 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行14415 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行14420 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行14422 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行14425 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行14431 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行14437 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行14455 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行14459 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行14473 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行14486 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行14490 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行14498 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行14513 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行14521 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行14528 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行14535 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行14536 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行14537 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行14538 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行14539 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行14544 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行14555 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行14558 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；
- `P11` / `T01` [INADMISSIBLE] 参与比较比例 12.96%（活动 7/54）；需复核轨迹段序号范围 [1, 925]
    - 依据：完整性标记缺失/矛盾轨迹段 26 条（池 P11 时段 T01），相关段不进入分子或分母
    - 异常段：行18207 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行18209 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行18223 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行18239 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行18246 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行18247 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行18249 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行18257 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行18263 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行18283 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行18319 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行18356 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行18365 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行18368 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行18370 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行18378 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行18382 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行18387 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行18419 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行18434 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行18438 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行18445 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行18449 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行18461 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行18465 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行18494 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；
- `P12` / `T05` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P12 时段 T05），无可用轨迹记录
- `P14` / `T04` [INADMISSIBLE] 参与比较比例 18.75%（活动 9/48）；需复核轨迹段序号范围 [13, 937]
    - 依据：完整性标记缺失/矛盾轨迹段 38 条（池 P14 时段 T04），相关段不进入分子或分母
    - 异常段：行24234 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行24246 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行24267 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行24279 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行24284 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行24292 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行24309 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行24315 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行24320 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行24341 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行24342 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行24352 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行24357 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行24360 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行24361 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行24377 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行24381 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行24402 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行24412 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行24421 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行24440 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行24443 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行24444 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行24458 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行24463 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行24468 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行24471 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行24473 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行24477 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行24480 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行24482 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行24492 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行24496 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行24503 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行24530 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行24531 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行24532 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行24539 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；
- `P15` / `T01` [DRIFT_REVIEW] 参与比较比例 8.00%（活动 4/50）；需复核轨迹段序号范围 [11, 12]
    - 依据：活动比例随观测时长漂移：首现池 P15，起始轨迹段序号 11，效应 68.41 个百分点
- `P15` / `T02` [DRIFT_REVIEW] 参与比较比例 7.27%（活动 4/55）；需复核轨迹段序号范围 [11, 24]
    - 依据：活动比例随观测时长漂移：首现池 P15，起始轨迹段序号 11，效应 68.41 个百分点
- `P15` / `T03` [DRIFT_REVIEW] 参与比较比例 80.77%（活动 42/52）；需复核轨迹段序号范围 [11, 36]
    - 依据：活动比例随观测时长漂移：首现池 P15，起始轨迹段序号 11，效应 68.41 个百分点
- `P15` / `T04` [DRIFT_REVIEW] 参与比较比例 97.96%（活动 48/49）；需复核轨迹段序号范围 [11, 48]
    - 依据：活动比例随观测时长漂移：首现池 P15，起始轨迹段序号 11，效应 68.41 个百分点
- `P15` / `T05` [DRIFT_REVIEW] 参与比较比例 98.15%（活动 53/54）；需复核轨迹段序号范围 [11, 60]
    - 依据：活动比例随观测时长漂移：首现池 P15，起始轨迹段序号 11，效应 68.41 个百分点
- `P15` / `T06` [DRIFT_REVIEW] 参与比较比例 96.08%（活动 49/51）；需复核轨迹段序号范围 [11, 72]
    - 依据：活动比例随观测时长漂移：首现池 P15，起始轨迹段序号 11，效应 68.41 个百分点
- `P17` / `T03` [INADMISSIBLE] 参与比较比例 9.26%（活动 5/54）；需复核轨迹段序号范围 [9, 937]
    - 依据：完整性标记缺失/矛盾轨迹段 38 条（池 P17 时段 T03），相关段不进入分子或分母
    - 异常段：行29380 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行29382 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行29385 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行29387 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行29394 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行29399 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行29404 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行29408 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行29418 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行29424 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行29425 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行29438 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行29450 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行29454 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行29479 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行29490 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行29497 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行29514 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行29521 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行29523 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行29540 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行29541 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行29563 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行29568 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行29601 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行29654 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行29663 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行29669 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行29673 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行29675 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行29677 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行29679 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行29683 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行29687 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行29694 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行29707 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行29711 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行29712 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；
- `P19` / `T02` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P19 时段 T02），无可用轨迹记录
- `P20` / `T05` [INADMISSIBLE] 参与比较比例 7.84%（活动 4/51）；需复核轨迹段序号范围 [17, 932]
    - 依据：完整性标记缺失/矛盾轨迹段 33 条（池 P20 时段 T05），相关段不进入分子或分母
    - 异常段：行35190 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行35198 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行35208 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行35219 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行35236 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行35249 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行35251 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行35253 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行35260 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行35276 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行35298 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行35299 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行35307 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行35312 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行35322 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行35325 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行35328 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行35349 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行35371 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行35374 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行35395 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行35408 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行35425 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行35426 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行35429 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行35451 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行35454 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行35467 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行35495 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行35500 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行35502 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行35532 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行35533 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；
- `P22` / `T02` [INADMISSIBLE] 参与比较比例 9.26%（活动 5/54）；需复核轨迹段序号范围 [5, 925]
    - 依据：完整性标记缺失/矛盾轨迹段 26 条（池 P22 时段 T02），相关段不进入分子或分母
    - 异常段：行37898 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行37899 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行37910 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行37921 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行37927 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行37940 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行37966 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行37967 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行37969 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行37996 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行37999 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行38004 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行38007 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行38019 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行38031 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行38032 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行38033 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行38037 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行38043 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行38084 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行38117 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行38120 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行38182 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行38199 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行38221 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行38227 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；

可入档池：P01 P04 P05 P06 P07 P09 P10 P13 P16 P18 P21 P23 P24 

需重采/复核池：P02 P03 P08 P11 P12 P14 P15 P17 P19 P20 P22 
