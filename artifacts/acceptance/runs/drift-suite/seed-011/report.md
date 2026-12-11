# 鱼苗短轨迹活动比例复核报告

- 台账：`/home/liang/feedback/uid42a8691e-default-1356/work/drift-suite/seed-011/ledger.txt`
- 记录行数：43116；处理耗时：6.08 ms；吞吐：7096408 行/秒；峰值 RSS：22.4 MiB

## 一致性底线

- 与逐池活动个体计数事实的活动数差合计：0；鱼只总数差合计：0；不一致池次：0
- 两口径最大逐池差值：0.000 个百分点（界限 1.5）
- 四种口径/处置组合的次序反转：池时段 0、池级 0（均须为 0）
- 保留的全程零活动池-鱼个体：3692；单轨迹池-鱼个体：0；分母鱼只-池次合计：7312
- 去重重复行：142；不可采信完整性异常段：270；整段缺测时段：2；不可采信池时段占比：6.94%（上限 20%）

## 漂移归属

- 首现池：`P12`；起始轨迹段序号：8
- 检出池：P12(seg≥8,Δ=0.725) 

## 逐池逐时段裁定

| 池 | 时段 | 鱼总数 | 活动数 | 规范比例 | fish/mask | fish/strict | pool/mask | pool/strict | 最大口径差pp | 裁定 | 处置 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| P01 | T01 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T02 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T03 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T04 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T05 | 49 | 9 | 18.37% | 18.37% | 18.37% | 18.37% | 18.37% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T06 | 54 | 8 | 14.81% | 14.81% | 14.81% | 14.81% | 14.81% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T01 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T02 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T03 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T04 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T05 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T06 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T01 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T02 | 52 | 9 | 17.31% | 17.31% | 17.31% | 17.31% | 17.31% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T03 | 49 | 10 | 20.41% | 20.41% | 20.41% | 20.41% | 20.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T04 | 54 | 10 | 18.52% | 18.52% | 18.52% | 18.52% | 18.52% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T05 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T06 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T01 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T02 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T03 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T04 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T05 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T06 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T01 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T02 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T03 | 51 | 9 | 17.65% | 17.65% | 17.65% | 17.65% | 17.65% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T04 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T05 | 53 | 2 | 3.77% | 3.77% | 3.77% | 3.77% | 3.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T06 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T01 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T02 | 55 | 9 | 16.36% | 16.36% | 16.36% | 16.36% | 16.36% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T03 | 52 | 3 | 5.77% | 5.77% | 5.77% | 5.77% | 5.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T04 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T05 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T06 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T01 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T02 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T03 | 53 | 9 | 16.98% | 16.98% | 16.98% | 16.98% | 16.98% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T04 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T05 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T06 | 52 | 2 | 3.85% | 3.85% | 3.85% | 3.85% | 3.85% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T01 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T02 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T03 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T04 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T05 | 48 | 8 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T06 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | INADMISSIBLE | RECOLLECT |
| P09 | T01 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T02 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T03 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T04 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T05 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T06 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T01 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T02 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T03 | 48 | 9 | 18.75% | 18.75% | 18.75% | 18.75% | 18.75% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T04 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T05 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T06 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T01 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | INADMISSIBLE | RECOLLECT |
| P11 | T02 | 52 | 10 | 19.23% | 19.23% | 19.23% | 19.23% | 19.23% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T03 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T04 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T05 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T06 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T01 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P12 | T02 | 53 | 16 | 30.19% | 30.19% | 30.19% | 30.19% | 30.19% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P12 | T03 | 50 | 50 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P12 | T04 | 55 | 55 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P12 | T05 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P12 | T06 | 49 | 48 | 97.96% | 97.96% | 97.96% | 97.96% | 97.96% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P13 | T01 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T02 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T03 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T04 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T05 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T06 | 50 | 12 | 24.00% | 24.00% | 24.00% | 24.00% | 24.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T01 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T02 | 55 | 2 | 3.64% | 3.64% | 3.64% | 3.64% | 3.64% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T03 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T04 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | INADMISSIBLE | RECOLLECT |
| P14 | T05 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T06 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T01 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T02 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T03 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T04 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T05 | 55 | 10 | 18.18% | 18.18% | 18.18% | 18.18% | 18.18% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T06 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T01 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T02 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T03 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T04 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T05 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T06 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T01 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T02 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T03 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | INADMISSIBLE | RECOLLECT |
| P17 | T04 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T05 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T06 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T01 | 54 | 1 | 1.85% | 1.85% | 1.85% | 1.85% | 1.85% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T02 | 51 | 9 | 17.65% | 17.65% | 17.65% | 17.65% | 17.65% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T03 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T04 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T05 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T06 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T01 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T02 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P19 | T03 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T04 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T05 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T06 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T01 | 48 | 8 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T02 | 53 | 2 | 3.77% | 3.77% | 3.77% | 3.77% | 3.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T03 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T04 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T05 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | INADMISSIBLE | RECOLLECT |
| P20 | T06 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T01 | 49 | 9 | 18.37% | 18.37% | 18.37% | 18.37% | 18.37% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T02 | 54 | 2 | 3.70% | 3.70% | 3.70% | 3.70% | 3.70% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T03 | 51 | 9 | 17.65% | 17.65% | 17.65% | 17.65% | 17.65% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T04 | 48 | 10 | 20.83% | 20.83% | 20.83% | 20.83% | 20.83% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T05 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T06 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T01 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T02 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | INADMISSIBLE | RECOLLECT |
| P22 | T03 | 52 | 9 | 17.31% | 17.31% | 17.31% | 17.31% | 17.31% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T04 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T05 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T06 | 51 | 3 | 5.88% | 5.88% | 5.88% | 5.88% | 5.88% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T01 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T02 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T03 | 53 | 9 | 16.98% | 16.98% | 16.98% | 16.98% | 16.98% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T04 | 50 | 8 | 16.00% | 16.00% | 16.00% | 16.00% | 16.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T05 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T06 | 52 | 9 | 17.31% | 17.31% | 17.31% | 17.31% | 17.31% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T01 | 52 | 11 | 21.15% | 21.15% | 21.15% | 21.15% | 21.15% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T02 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T03 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T04 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T05 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T06 | 53 | 1 | 1.89% | 1.89% | 1.89% | 1.89% | 1.89% | 0.00 | ARCHIVE_OK | ARCHIVE |

## 重采/复核范围清单

- `P02` / `T06` [INADMISSIBLE] 参与比较比例 10.91%（活动 6/55）；需复核轨迹段序号范围 [21, 928]
    - 依据：完整性标记缺失/矛盾轨迹段 29 条（池 P02 时段 T06），相关段不进入分子或分母
    - 异常段：行3356 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行3359 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行3375 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行3391 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行3396 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行3431 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行3438 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行3458 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行3464 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行3467 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行3475 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行3477 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行3485 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行3490 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行3511 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行3513 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行3518 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行3548 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行3562 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行3572 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行3573 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行3597 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行3599 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行3609 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行3631 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行3634 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行3654 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行3660 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行3675 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；
- `P03` / `T02` [INADMISSIBLE] 参与比较比例 17.31%（活动 9/52）；需复核轨迹段序号范围 [5, 931]
    - 依据：完整性标记缺失/矛盾轨迹段 32 条（池 P03 时段 T02），相关段不进入分子或分母
    - 异常段：行3997 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行4005 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行4016 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行4046 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行4052 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行4089 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行4092 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行4100 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行4101 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行4128 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行4135 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行4137 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行4142 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行4166 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行4171 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行4173 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行4178 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行4179 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行4181 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行4187 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行4196 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行4200 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行4201 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行4234 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行4248 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行4257 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行4269 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行4275 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行4290 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行4309 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行4313 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行4315 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；
- `P08` / `T06` [INADMISSIBLE] 参与比较比例 11.32%（活动 6/53）；需复核轨迹段序号范围 [21, 934]
    - 依据：完整性标记缺失/矛盾轨迹段 35 条（池 P08 时段 T06），相关段不进入分子或分母
    - 异常段：行14272 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行14290 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行14296 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行14299 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行14301 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行14312 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行14315 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行14317 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行14325 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行14333 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行14340 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行14347 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行14349 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行14357 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行14366 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行14396 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行14407 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行14412 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行14418 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行14421 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行14436 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行14443 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行14446 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行14463 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行14469 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行14481 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行14493 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行14495 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行14531 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行14536 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行14560 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行14572 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行14574 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行14579 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行14582 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；
- `P11` / `T01` [INADMISSIBLE] 参与比较比例 10.91%（活动 6/55）；需复核轨迹段序号范围 [1, 936]
    - 依据：完整性标记缺失/矛盾轨迹段 37 条（池 P11 时段 T01），相关段不进入分子或分母
    - 异常段：行18219 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行18224 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行18233 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行18249 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行18257 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行18261 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行18272 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行18273 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行18286 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行18288 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行18293 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行18316 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行18337 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行18338 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行18349 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行18353 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行18354 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行18365 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行18404 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行18409 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行18419 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行18428 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行18432 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行18442 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行18467 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行18479 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行18480 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行18488 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行18489 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行18506 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行18507 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行18513 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行18521 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行18529 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行18532 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行18533 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行18536 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；
- `P12` / `T01` [DRIFT_REVIEW] 参与比较比例 10.42%（活动 5/48）；需复核轨迹段序号范围 [8, 12]
    - 依据：活动比例随观测时长漂移：首现池 P12，起始轨迹段序号 8，效应 72.53 个百分点
- `P12` / `T02` [DRIFT_REVIEW] 参与比较比例 30.19%（活动 16/53）；需复核轨迹段序号范围 [8, 24]
    - 依据：活动比例随观测时长漂移：首现池 P12，起始轨迹段序号 8，效应 72.53 个百分点
- `P12` / `T03` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 50/50）；需复核轨迹段序号范围 [8, 36]
    - 依据：活动比例随观测时长漂移：首现池 P12，起始轨迹段序号 8，效应 72.53 个百分点
- `P12` / `T04` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 55/55）；需复核轨迹段序号范围 [8, 48]
    - 依据：活动比例随观测时长漂移：首现池 P12，起始轨迹段序号 8，效应 72.53 个百分点
- `P12` / `T05` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P12 时段 T05），无可用轨迹记录
- `P12` / `T06` [DRIFT_REVIEW] 参与比较比例 97.96%（活动 48/49）；需复核轨迹段序号范围 [8, 72]
    - 依据：活动比例随观测时长漂移：首现池 P12，起始轨迹段序号 8，效应 72.53 个百分点
- `P14` / `T04` [INADMISSIBLE] 参与比较比例 8.16%（活动 4/49）；需复核轨迹段序号范围 [13, 934]
    - 依据：完整性标记缺失/矛盾轨迹段 35 条（池 P14 时段 T04），相关段不进入分子或分母
    - 异常段：行24281 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行24289 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行24311 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行24312 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行24314 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行24351 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行24365 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行24369 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行24385 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行24397 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行24411 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行24421 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行24423 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行24431 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行24438 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行24455 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行24457 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行24458 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行24467 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行24480 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行24484 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行24491 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行24496 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行24502 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行24516 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行24522 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行24525 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行24527 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行24532 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行24539 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行24546 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行24562 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行24575 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行24594 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行24604 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；
- `P17` / `T03` [INADMISSIBLE] 参与比较比例 7.27%（活动 4/55）；需复核轨迹段序号范围 [9, 934]
    - 依据：完整性标记缺失/矛盾轨迹段 35 条（池 P17 时段 T03），相关段不进入分子或分母
    - 异常段：行29432 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行29448 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行29474 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行29475 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行29479 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行29489 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行29506 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行29512 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行29526 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行29527 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行29557 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行29564 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行29574 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行29593 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行29596 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行29600 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行29604 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行29609 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行29620 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行29633 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行29651 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行29657 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行29664 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行29684 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行29715 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行29723 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行29727 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行29747 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行29751 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行29752 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行29759 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行29761 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行29762 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行29773 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行29774 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；
- `P19` / `T02` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P19 时段 T02），无可用轨迹记录
- `P20` / `T05` [INADMISSIBLE] 参与比较比例 7.69%（活动 4/52）；需复核轨迹段序号范围 [17, 929]
    - 依据：完整性标记缺失/矛盾轨迹段 30 条（池 P20 时段 T05），相关段不进入分子或分母
    - 异常段：行35255 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行35272 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行35279 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行35280 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行35295 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行35307 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行35325 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行35326 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行35330 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行35336 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行35345 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行35361 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行35374 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行35391 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行35401 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行35413 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行35453 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行35464 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行35470 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行35514 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行35516 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行35517 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行35518 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行35525 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行35538 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行35546 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行35549 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行35552 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行35555 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行35584 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；
- `P22` / `T02` [INADMISSIBLE] 参与比较比例 12.73%（活动 7/55）；需复核轨迹段序号范围 [5, 936]
    - 依据：完整性标记缺失/矛盾轨迹段 37 条（池 P22 时段 T02），相关段不进入分子或分母
    - 异常段：行37927 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行37930 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行37934 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行37935 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行37952 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行37961 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行37964 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行37981 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行37997 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行38023 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行38024 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行38040 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行38048 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行38050 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行38062 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行38074 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行38080 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行38098 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行38103 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行38111 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行38113 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行38136 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行38137 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行38144 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行38158 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行38171 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行38176 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行38183 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行38189 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行38202 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行38214 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行38224 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行38240 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行38243 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行38258 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行38260 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行38272 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；

可入档池：P01 P04 P05 P06 P07 P09 P10 P13 P15 P16 P18 P21 P23 P24 

需重采/复核池：P02 P03 P08 P11 P12 P14 P17 P19 P20 P22 
