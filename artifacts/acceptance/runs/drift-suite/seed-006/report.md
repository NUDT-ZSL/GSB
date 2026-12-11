# 鱼苗短轨迹活动比例复核报告

- 台账：`/home/liang/feedback/uid42a8691e-default-1356/work/drift-suite/seed-006/ledger.txt`
- 记录行数：43092；处理耗时：6.00 ms；吞吐：7184451 行/秒；峰值 RSS：22.4 MiB

## 一致性底线

- 与逐池活动个体计数事实的活动数差合计：0；鱼只总数差合计：0；不一致池次：0
- 两口径最大逐池差值：0.000 个百分点（界限 1.5）
- 四种口径/处置组合的次序反转：池时段 0、池级 0（均须为 0）
- 保留的全程零活动池-鱼个体：3705；单轨迹池-鱼个体：0；分母鱼只-池次合计：7314
- 去重重复行：142；不可采信完整性异常段：258；整段缺测时段：2；不可采信池时段占比：6.94%（上限 20%）

## 漂移归属

- 首现池：`P07`；起始轨迹段序号：8
- 检出池：P07(seg≥8,Δ=0.713) 

## 逐池逐时段裁定

| 池 | 时段 | 鱼总数 | 活动数 | 规范比例 | fish/mask | fish/strict | pool/mask | pool/strict | 最大口径差pp | 裁定 | 处置 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| P01 | T01 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T02 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T03 | 54 | 9 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T04 | 51 | 3 | 5.88% | 5.88% | 5.88% | 5.88% | 5.88% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T05 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T06 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T01 | 53 | 2 | 3.77% | 3.77% | 3.77% | 3.77% | 3.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T02 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T03 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T04 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T05 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T06 | 54 | 8 | 14.81% | 14.81% | 14.81% | 14.81% | 14.81% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T01 | 54 | 9 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T02 | 51 | 2 | 3.92% | 3.92% | 3.92% | 3.92% | 3.92% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T03 | 48 | 2 | 4.17% | 4.17% | 4.17% | 4.17% | 4.17% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T04 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T05 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T06 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T01 | 55 | 10 | 18.18% | 18.18% | 18.18% | 18.18% | 18.18% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T02 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T03 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T04 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T05 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T06 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T01 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T02 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T03 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T04 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T05 | 52 | 2 | 3.85% | 3.85% | 3.85% | 3.85% | 3.85% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T06 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T01 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T02 | 54 | 12 | 22.22% | 22.22% | 22.22% | 22.22% | 22.22% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T03 | 51 | 9 | 17.65% | 17.65% | 17.65% | 17.65% | 17.65% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T04 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T05 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T06 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T01 | 50 | 2 | 4.00% | 4.00% | 4.00% | 4.00% | 4.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P07 | T02 | 55 | 23 | 41.82% | 41.82% | 41.82% | 41.82% | 41.82% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P07 | T03 | 52 | 51 | 98.08% | 98.08% | 98.08% | 98.08% | 98.08% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P07 | T04 | 49 | 48 | 97.96% | 97.96% | 97.96% | 97.96% | 97.96% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P07 | T05 | 54 | 53 | 98.15% | 98.15% | 98.15% | 98.15% | 98.15% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P07 | T06 | 51 | 51 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P08 | T01 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T02 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T03 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T04 | 50 | 10 | 20.00% | 20.00% | 20.00% | 20.00% | 20.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T05 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T06 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | INADMISSIBLE | RECOLLECT |
| P09 | T01 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T02 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T03 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T04 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T05 | 48 | 8 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T06 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T01 | 53 | 10 | 18.87% | 18.87% | 18.87% | 18.87% | 18.87% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T02 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T03 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T04 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T05 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T06 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T01 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | INADMISSIBLE | RECOLLECT |
| P11 | T02 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T03 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T04 | 53 | 11 | 20.75% | 20.75% | 20.75% | 20.75% | 20.75% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T05 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T06 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T01 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T02 | 52 | 3 | 5.77% | 5.77% | 5.77% | 5.77% | 5.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T03 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T04 | 54 | 11 | 20.37% | 20.37% | 20.37% | 20.37% | 20.37% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T05 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P12 | T06 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T01 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T02 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T03 | 50 | 8 | 16.00% | 16.00% | 16.00% | 16.00% | 16.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T04 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T05 | 52 | 2 | 3.85% | 3.85% | 3.85% | 3.85% | 3.85% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T06 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T01 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T02 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T03 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T04 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | INADMISSIBLE | RECOLLECT |
| P14 | T05 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T06 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T01 | 50 | 8 | 16.00% | 16.00% | 16.00% | 16.00% | 16.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T02 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T03 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T04 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T05 | 54 | 12 | 22.22% | 22.22% | 22.22% | 22.22% | 22.22% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T06 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T01 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T02 | 48 | 2 | 4.17% | 4.17% | 4.17% | 4.17% | 4.17% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T03 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T04 | 50 | 9 | 18.00% | 18.00% | 18.00% | 18.00% | 18.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T05 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T06 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T01 | 52 | 9 | 17.31% | 17.31% | 17.31% | 17.31% | 17.31% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T02 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T03 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | INADMISSIBLE | RECOLLECT |
| P17 | T04 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T05 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T06 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T01 | 53 | 12 | 22.64% | 22.64% | 22.64% | 22.64% | 22.64% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T02 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T03 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T04 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T05 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T06 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T01 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T02 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P19 | T03 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T04 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T05 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T06 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T01 | 55 | 10 | 18.18% | 18.18% | 18.18% | 18.18% | 18.18% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T02 | 52 | 15 | 28.85% | 28.85% | 28.85% | 28.85% | 28.85% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T03 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T04 | 54 | 2 | 3.70% | 3.70% | 3.70% | 3.70% | 3.70% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T05 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | INADMISSIBLE | RECOLLECT |
| P20 | T06 | 48 | 10 | 20.83% | 20.83% | 20.83% | 20.83% | 20.83% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T01 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T02 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T03 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T04 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T05 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T06 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T01 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T02 | 54 | 9 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | INADMISSIBLE | RECOLLECT |
| P22 | T03 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T04 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T05 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T06 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T01 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T02 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T03 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T04 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T05 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T06 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T01 | 51 | 9 | 17.65% | 17.65% | 17.65% | 17.65% | 17.65% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T02 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T03 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T04 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T05 | 55 | 9 | 16.36% | 16.36% | 16.36% | 16.36% | 16.36% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T06 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |

## 重采/复核范围清单

- `P02` / `T06` [INADMISSIBLE] 参与比较比例 14.81%（活动 8/54）；需复核轨迹段序号范围 [21, 937]
    - 依据：完整性标记缺失/矛盾轨迹段 38 条（池 P02 时段 T06），相关段不进入分子或分母
    - 异常段：行3327 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行3328 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行3334 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行3336 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行3359 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行3361 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行3362 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行3363 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行3376 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行3377 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行3381 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行3382 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行3389 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行3401 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行3417 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行3433 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行3453 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行3459 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行3472 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行3493 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行3497 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行3513 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行3519 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行3537 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行3541 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行3553 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行3579 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行3583 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行3584 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行3596 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行3601 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行3627 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行3629 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行3658 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行3665 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行3666 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行3675 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行3676 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；
- `P03` / `T02` [INADMISSIBLE] 参与比较比例 3.92%（活动 2/51）；需复核轨迹段序号范围 [5, 926]
    - 依据：完整性标记缺失/矛盾轨迹段 27 条（池 P03 时段 T02），相关段不进入分子或分母
    - 异常段：行4019 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行4022 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行4035 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行4041 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行4066 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行4069 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行4077 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行4080 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行4096 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行4120 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行4129 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行4133 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行4143 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行4165 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行4175 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行4187 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行4216 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行4219 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行4222 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行4231 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行4232 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行4246 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行4249 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行4275 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行4294 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行4317 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行4318 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；
- `P07` / `T01` [DRIFT_REVIEW] 参与比较比例 4.00%（活动 2/50）；需复核轨迹段序号范围 [8, 12]
    - 依据：活动比例随观测时长漂移：首现池 P07，起始轨迹段序号 8，效应 71.33 个百分点
- `P07` / `T02` [DRIFT_REVIEW] 参与比较比例 41.82%（活动 23/55）；需复核轨迹段序号范围 [8, 24]
    - 依据：活动比例随观测时长漂移：首现池 P07，起始轨迹段序号 8，效应 71.33 个百分点
- `P07` / `T03` [DRIFT_REVIEW] 参与比较比例 98.08%（活动 51/52）；需复核轨迹段序号范围 [8, 36]
    - 依据：活动比例随观测时长漂移：首现池 P07，起始轨迹段序号 8，效应 71.33 个百分点
- `P07` / `T04` [DRIFT_REVIEW] 参与比较比例 97.96%（活动 48/49）；需复核轨迹段序号范围 [8, 48]
    - 依据：活动比例随观测时长漂移：首现池 P07，起始轨迹段序号 8，效应 71.33 个百分点
- `P07` / `T05` [DRIFT_REVIEW] 参与比较比例 98.15%（活动 53/54）；需复核轨迹段序号范围 [8, 60]
    - 依据：活动比例随观测时长漂移：首现池 P07，起始轨迹段序号 8，效应 71.33 个百分点
- `P07` / `T06` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 51/51）；需复核轨迹段序号范围 [8, 72]
    - 依据：活动比例随观测时长漂移：首现池 P07，起始轨迹段序号 8，效应 71.33 个百分点
- `P08` / `T06` [INADMISSIBLE] 参与比较比例 13.46%（活动 7/52）；需复核轨迹段序号范围 [21, 929]
    - 依据：完整性标记缺失/矛盾轨迹段 30 条（池 P08 时段 T06），相关段不进入分子或分母
    - 异常段：行14249 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行14258 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行14261 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行14304 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行14317 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行14319 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行14333 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行14350 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行14361 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行14372 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行14384 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行14391 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行14402 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行14403 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行14406 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行14408 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行14417 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行14418 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行14425 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行14440 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行14463 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行14466 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行14473 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行14478 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行14482 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行14486 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行14502 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行14520 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行14552 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行14563 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；
- `P11` / `T01` [INADMISSIBLE] 参与比较比例 9.26%（活动 5/54）；需复核轨迹段序号范围 [1, 931]
    - 依据：完整性标记缺失/矛盾轨迹段 32 条（池 P11 时段 T01），相关段不进入分子或分母
    - 异常段：行18205 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行18207 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行18210 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行18259 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行18269 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行18284 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行18290 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行18297 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行18302 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行18303 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行18319 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行18320 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行18330 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行18364 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行18373 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行18375 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行18387 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行18405 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行18422 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行18434 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行18435 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行18444 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行18453 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行18454 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行18464 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行18484 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行18486 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行18490 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行18498 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行18504 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行18522 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行18524 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；
- `P12` / `T05` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P12 时段 T05），无可用轨迹记录
- `P14` / `T04` [INADMISSIBLE] 参与比较比例 6.25%（活动 3/48）；需复核轨迹段序号范围 [13, 929]
    - 依据：完整性标记缺失/矛盾轨迹段 30 条（池 P14 时段 T04），相关段不进入分子或分母
    - 异常段：行24264 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行24272 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行24283 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行24313 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行24315 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行24334 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行24350 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行24362 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行24371 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行24381 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行24410 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行24431 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行24435 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行24444 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行24447 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行24455 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行24464 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行24467 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行24474 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行24479 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行24486 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行24487 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行24497 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行24501 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行24513 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行24516 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行24517 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行24525 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行24567 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行24571 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；
- `P17` / `T03` [INADMISSIBLE] 参与比较比例 9.26%（活动 5/54）；需复核轨迹段序号范围 [9, 929]
    - 依据：完整性标记缺失/矛盾轨迹段 30 条（池 P17 时段 T03），相关段不进入分子或分母
    - 异常段：行29402 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行29408 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行29411 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行29412 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行29432 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行29446 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行29448 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行29453 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行29484 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行29526 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行29534 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行29537 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行29543 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行29549 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行29587 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行29608 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行29613 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行29615 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行29618 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行29621 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行29622 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行29630 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行29645 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行29667 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行29673 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行29676 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行29709 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行29719 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行29728 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行29729 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；
- `P19` / `T02` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P19 时段 T02），无可用轨迹记录
- `P20` / `T05` [INADMISSIBLE] 参与比较比例 7.84%（活动 4/51）；需复核轨迹段序号范围 [17, 938]
    - 依据：完整性标记缺失/矛盾轨迹段 39 条（池 P20 时段 T05），相关段不进入分子或分母
    - 异常段：行35207 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行35212 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行35230 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行35235 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行35240 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行35248 鱼 F0038 seg=938 标记=`2` completeness_marker_contradictory；行35262 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行35274 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行35286 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行35287 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行35307 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行35326 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行35330 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行35331 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行35333 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行35335 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行35343 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行35349 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行35352 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行35362 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行35364 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行35370 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行35376 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行35391 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行35407 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行35414 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行35417 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行35428 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行35430 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行35436 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行35437 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行35449 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行35454 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行35503 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行35509 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行35517 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行35528 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行35539 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行35541 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；
- `P22` / `T02` [INADMISSIBLE] 参与比较比例 16.67%（活动 9/54）；需复核轨迹段序号范围 [5, 931]
    - 依据：完整性标记缺失/矛盾轨迹段 32 条（池 P22 时段 T02），相关段不进入分子或分母
    - 异常段：行37934 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行37956 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行37957 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行37959 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行37961 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行37997 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行38007 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行38011 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行38022 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行38040 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行38045 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行38051 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行38055 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行38066 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行38080 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行38087 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行38107 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行38131 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行38133 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行38135 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行38150 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行38161 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行38190 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行38211 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行38215 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行38240 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行38241 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行38252 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行38254 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行38255 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行38256 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行38270 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；

可入档池：P01 P04 P05 P06 P09 P10 P13 P15 P16 P18 P21 P23 P24 

需重采/复核池：P02 P03 P07 P08 P11 P12 P14 P17 P19 P20 P22 
