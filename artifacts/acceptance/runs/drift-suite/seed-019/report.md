# 鱼苗短轨迹活动比例复核报告

- 台账：`/home/liang/feedback/uid42a8691e-default-1356/work/drift-suite/seed-019/ledger.txt`
- 记录行数：43032；处理耗时：4.39 ms；吞吐：9811090 行/秒；峰值 RSS：22.6 MiB

## 一致性底线

- 与逐池活动个体计数事实的活动数差合计：0；鱼只总数差合计：0；不一致池次：0
- 两口径最大逐池差值：0.000 个百分点（界限 1.5）
- 四种口径/处置组合的次序反转：池时段 0、池级 0（均须为 0）
- 保留的全程零活动池-鱼个体：3771；单轨迹池-鱼个体：0；分母鱼只-池次合计：7312
- 去重重复行：142；不可采信完整性异常段：250；整段缺测时段：2；不可采信池时段占比：6.94%（上限 20%）

## 漂移归属

- 首现池：`P20`；起始轨迹段序号：11
- 检出池：P20(seg≥11,Δ=0.698) 

## 逐池逐时段裁定

| 池 | 时段 | 鱼总数 | 活动数 | 规范比例 | fish/mask | fish/strict | pool/mask | pool/strict | 最大口径差pp | 裁定 | 处置 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| P01 | T01 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T02 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T03 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T04 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T05 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T06 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T01 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T02 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T03 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T04 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T05 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T06 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T01 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T02 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T03 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T04 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T05 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T06 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T01 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T02 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T03 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T04 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T05 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T06 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T01 | 49 | 9 | 18.37% | 18.37% | 18.37% | 18.37% | 18.37% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T02 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T03 | 51 | 3 | 5.88% | 5.88% | 5.88% | 5.88% | 5.88% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T04 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T05 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T06 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T01 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T02 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T03 | 52 | 3 | 5.77% | 5.77% | 5.77% | 5.77% | 5.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T04 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T05 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T06 | 51 | 3 | 5.88% | 5.88% | 5.88% | 5.88% | 5.88% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T01 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T02 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T03 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T04 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T05 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T06 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T01 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T02 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T03 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T04 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T05 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T06 | 53 | 10 | 18.87% | 18.87% | 18.87% | 18.87% | 18.87% | 0.00 | INADMISSIBLE | RECOLLECT |
| P09 | T01 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T02 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T03 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T04 | 52 | 9 | 17.31% | 17.31% | 17.31% | 17.31% | 17.31% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T05 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T06 | 54 | 2 | 3.70% | 3.70% | 3.70% | 3.70% | 3.70% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T01 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T02 | 51 | 2 | 3.92% | 3.92% | 3.92% | 3.92% | 3.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T03 | 48 | 1 | 2.08% | 2.08% | 2.08% | 2.08% | 2.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T04 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T05 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T06 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T01 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | INADMISSIBLE | RECOLLECT |
| P11 | T02 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T03 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T04 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T05 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T06 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T01 | 48 | 8 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T02 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T03 | 50 | 12 | 24.00% | 24.00% | 24.00% | 24.00% | 24.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T04 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T05 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P12 | T06 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T01 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T02 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T03 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T04 | 48 | 9 | 18.75% | 18.75% | 18.75% | 18.75% | 18.75% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T05 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T06 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T01 | 50 | 13 | 26.00% | 26.00% | 26.00% | 26.00% | 26.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T02 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T03 | 52 | 9 | 17.31% | 17.31% | 17.31% | 17.31% | 17.31% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T04 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | INADMISSIBLE | RECOLLECT |
| P14 | T05 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T06 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T01 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T02 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T03 | 53 | 2 | 3.77% | 3.77% | 3.77% | 3.77% | 3.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T04 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T05 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T06 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T01 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T02 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T03 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T04 | 51 | 9 | 17.65% | 17.65% | 17.65% | 17.65% | 17.65% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T05 | 48 | 2 | 4.17% | 4.17% | 4.17% | 4.17% | 4.17% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T06 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T01 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T02 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T03 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | INADMISSIBLE | RECOLLECT |
| P17 | T04 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T05 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T06 | 54 | 1 | 1.85% | 1.85% | 1.85% | 1.85% | 1.85% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T01 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T02 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T03 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T04 | 53 | 9 | 16.98% | 16.98% | 16.98% | 16.98% | 16.98% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T05 | 50 | 10 | 20.00% | 20.00% | 20.00% | 20.00% | 20.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T06 | 55 | 2 | 3.64% | 3.64% | 3.64% | 3.64% | 3.64% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T01 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T02 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P19 | T03 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T04 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T05 | 51 | 2 | 3.92% | 3.92% | 3.92% | 3.92% | 3.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T06 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T01 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P20 | T02 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P20 | T03 | 50 | 37 | 74.00% | 74.00% | 74.00% | 74.00% | 74.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P20 | T04 | 55 | 55 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P20 | T05 | 52 | 51 | 98.08% | 98.08% | 98.08% | 98.08% | 98.08% | 0.00 | INADMISSIBLE | RECOLLECT |
| P20 | T06 | 49 | 49 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P21 | T01 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T02 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T03 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T04 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T05 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T06 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T01 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T02 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | INADMISSIBLE | RECOLLECT |
| P22 | T03 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T04 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T05 | 54 | 10 | 18.52% | 18.52% | 18.52% | 18.52% | 18.52% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T06 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T01 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T02 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T03 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T04 | 50 | 8 | 16.00% | 16.00% | 16.00% | 16.00% | 16.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T05 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T06 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T01 | 52 | 1 | 1.92% | 1.92% | 1.92% | 1.92% | 1.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T02 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T03 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T04 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T05 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T06 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |

## 重采/复核范围清单

- `P02` / `T06` [INADMISSIBLE] 参与比较比例 12.73%（活动 7/55）；需复核轨迹段序号范围 [21, 936]
    - 依据：完整性标记缺失/矛盾轨迹段 37 条（池 P02 时段 T06），相关段不进入分子或分母
    - 异常段：行3319 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行3336 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行3342 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行3354 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行3393 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行3395 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行3396 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行3400 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行3407 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行3417 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行3423 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行3424 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行3425 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行3432 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行3433 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行3446 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行3455 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行3475 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行3476 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行3491 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行3501 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行3532 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行3535 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行3551 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行3564 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行3570 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行3603 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行3624 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行3630 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行3637 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行3646 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行3649 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行3650 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行3652 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行3656 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行3663 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行3667 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；
- `P03` / `T02` [INADMISSIBLE] 参与比较比例 7.69%（活动 4/52）；需复核轨迹段序号范围 [5, 925]
    - 依据：完整性标记缺失/矛盾轨迹段 26 条（池 P03 时段 T02），相关段不进入分子或分母
    - 异常段：行4020 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行4024 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行4044 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行4045 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行4053 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行4060 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行4069 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行4070 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行4097 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行4110 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行4118 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行4126 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行4149 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行4151 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行4173 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行4181 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行4186 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行4203 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行4213 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行4216 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行4222 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行4226 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行4244 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行4275 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行4279 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行4295 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；
- `P08` / `T06` [INADMISSIBLE] 参与比较比例 18.87%（活动 10/53）；需复核轨迹段序号范围 [21, 928]
    - 依据：完整性标记缺失/矛盾轨迹段 29 条（池 P08 时段 T06），相关段不进入分子或分母
    - 异常段：行14219 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行14223 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行14231 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行14240 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行14246 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行14262 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行14267 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行14272 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行14289 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行14299 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行14309 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行14323 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行14339 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行14369 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行14380 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行14398 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行14409 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行14411 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行14414 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行14418 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行14423 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行14428 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行14435 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行14441 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行14451 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行14476 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行14485 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行14498 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行14533 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；
- `P11` / `T01` [INADMISSIBLE] 参与比较比例 10.91%（活动 6/55）；需复核轨迹段序号范围 [1, 930]
    - 依据：完整性标记缺失/矛盾轨迹段 31 条（池 P11 时段 T01），相关段不进入分子或分母
    - 异常段：行18181 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行18208 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行18212 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行18216 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行18221 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行18231 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行18235 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行18237 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行18243 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行18274 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行18295 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行18323 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行18336 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行18348 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行18370 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行18371 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行18377 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行18379 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行18418 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行18429 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行18432 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行18462 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行18476 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行18477 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行18482 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行18489 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行18493 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行18503 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行18517 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行18523 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行18529 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；
- `P12` / `T05` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P12 时段 T05），无可用轨迹记录
- `P14` / `T04` [INADMISSIBLE] 参与比较比例 6.12%（活动 3/49）；需复核轨迹段序号范围 [13, 928]
    - 依据：完整性标记缺失/矛盾轨迹段 29 条（池 P14 时段 T04），相关段不进入分子或分母
    - 异常段：行24220 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行24232 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行24269 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行24270 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行24272 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行24285 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行24313 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行24319 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行24320 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行24331 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行24334 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行24341 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行24342 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行24355 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行24367 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行24368 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行24397 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行24429 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行24433 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行24435 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行24451 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行24459 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行24483 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行24505 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行24532 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行24534 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行24542 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行24547 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行24548 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；
- `P17` / `T03` [INADMISSIBLE] 参与比较比例 12.73%（活动 7/55）；需复核轨迹段序号范围 [9, 928]
    - 依据：完整性标记缺失/矛盾轨迹段 29 条（池 P17 时段 T03），相关段不进入分子或分母
    - 异常段：行29378 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行29390 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行29392 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行29407 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行29422 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行29451 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行29452 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行29459 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行29464 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行29515 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行29529 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行29536 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行29539 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行29547 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行29552 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行29559 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行29577 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行29592 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行29603 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行29621 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行29626 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行29639 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行29654 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行29664 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行29672 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行29683 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行29684 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行29685 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行29697 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；
- `P19` / `T02` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P19 时段 T02），无可用轨迹记录
- `P20` / `T01` [DRIFT_REVIEW] 参与比较比例 6.25%（活动 3/48）；需复核轨迹段序号范围 [11, 12]
    - 依据：活动比例随观测时长漂移：首现池 P20，起始轨迹段序号 11，效应 69.80 个百分点
- `P20` / `T02` [DRIFT_REVIEW] 参与比较比例 11.32%（活动 6/53）；需复核轨迹段序号范围 [11, 24]
    - 依据：活动比例随观测时长漂移：首现池 P20，起始轨迹段序号 11，效应 69.80 个百分点
- `P20` / `T03` [DRIFT_REVIEW] 参与比较比例 74.00%（活动 37/50）；需复核轨迹段序号范围 [11, 36]
    - 依据：活动比例随观测时长漂移：首现池 P20，起始轨迹段序号 11，效应 69.80 个百分点
- `P20` / `T04` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 55/55）；需复核轨迹段序号范围 [11, 48]
    - 依据：活动比例随观测时长漂移：首现池 P20，起始轨迹段序号 11，效应 69.80 个百分点
- `P20` / `T05` [INADMISSIBLE] 参与比较比例 98.08%（活动 51/52）；需复核轨迹段序号范围 [17, 937]
    - 依据：完整性标记缺失/矛盾轨迹段 38 条（池 P20 时段 T05），相关段不进入分子或分母
    - 异常段：行35160 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行35162 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行35170 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行35174 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行35180 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行35205 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行35235 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行35237 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行35254 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行35271 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行35279 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行35286 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行35297 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行35316 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行35330 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行35333 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行35342 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行35350 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行35359 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行35371 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行35380 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行35385 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行35393 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行35398 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行35409 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行35422 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行35428 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行35429 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行35432 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行35433 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行35438 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行35439 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行35445 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行35447 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行35451 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行35462 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行35463 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行35476 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；
- `P20` / `T06` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 49/49）；需复核轨迹段序号范围 [11, 72]
    - 依据：活动比例随观测时长漂移：首现池 P20，起始轨迹段序号 11，效应 69.80 个百分点
- `P22` / `T02` [INADMISSIBLE] 参与比较比例 12.73%（活动 7/55）；需复核轨迹段序号范围 [5, 930]
    - 依据：完整性标记缺失/矛盾轨迹段 31 条（池 P22 时段 T02），相关段不进入分子或分母
    - 异常段：行37864 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行37873 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行37878 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行37891 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行37894 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行37910 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行37917 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行37938 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行37942 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行37944 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行37949 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行37953 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行37967 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行37968 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行37979 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行37998 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行38016 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行38035 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行38071 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行38072 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行38083 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行38099 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行38103 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行38108 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行38135 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行38148 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行38160 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行38172 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行38173 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行38180 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行38181 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；

可入档池：P01 P04 P05 P06 P07 P09 P10 P13 P15 P16 P18 P21 P23 P24 

需重采/复核池：P02 P03 P08 P11 P12 P14 P17 P19 P20 P22 
