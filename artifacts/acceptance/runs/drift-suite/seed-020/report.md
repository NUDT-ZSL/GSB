# 鱼苗短轨迹活动比例复核报告

- 台账：`/home/liang/feedback/uid42a8691e-default-1356/work/drift-suite/seed-020/ledger.txt`
- 记录行数：43086；处理耗时：4.48 ms；吞吐：9621760 行/秒；峰值 RSS：22.6 MiB

## 一致性底线

- 与逐池活动个体计数事实的活动数差合计：0；鱼只总数差合计：0；不一致池次：0
- 两口径最大逐池差值：0.000 个百分点（界限 1.5）
- 四种口径/处置组合的次序反转：池时段 0、池级 0（均须为 0）
- 保留的全程零活动池-鱼个体：3749；单轨迹池-鱼个体：0；分母鱼只-池次合计：7318
- 去重重复行：142；不可采信完整性异常段：258；整段缺测时段：2；不可采信池时段占比：6.94%（上限 20%）

## 漂移归属

- 首现池：`P21`；起始轨迹段序号：12
- 检出池：P21(seg≥12,Δ=0.688) 

## 逐池逐时段裁定

| 池 | 时段 | 鱼总数 | 活动数 | 规范比例 | fish/mask | fish/strict | pool/mask | pool/strict | 最大口径差pp | 裁定 | 处置 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| P01 | T01 | 50 | 8 | 16.00% | 16.00% | 16.00% | 16.00% | 16.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T02 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T03 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T04 | 49 | 2 | 4.08% | 4.08% | 4.08% | 4.08% | 4.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T05 | 54 | 10 | 18.52% | 18.52% | 18.52% | 18.52% | 18.52% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T06 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T01 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T02 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T03 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T04 | 50 | 2 | 4.00% | 4.00% | 4.00% | 4.00% | 4.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T05 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T06 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T01 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T02 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T03 | 54 | 2 | 3.70% | 3.70% | 3.70% | 3.70% | 3.70% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T04 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T05 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T06 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T01 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T02 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T03 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T04 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T05 | 49 | 2 | 4.08% | 4.08% | 4.08% | 4.08% | 4.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T06 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T01 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T02 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T03 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T04 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T05 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T06 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T01 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T02 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T03 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T04 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T05 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T06 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T01 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T02 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T03 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T04 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T05 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T06 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T01 | 49 | 9 | 18.37% | 18.37% | 18.37% | 18.37% | 18.37% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T02 | 54 | 8 | 14.81% | 14.81% | 14.81% | 14.81% | 14.81% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T03 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T04 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T05 | 53 | 2 | 3.77% | 3.77% | 3.77% | 3.77% | 3.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T06 | 50 | 8 | 16.00% | 16.00% | 16.00% | 16.00% | 16.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P09 | T01 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T02 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T03 | 52 | 3 | 5.77% | 5.77% | 5.77% | 5.77% | 5.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T04 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T05 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T06 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T01 | 51 | 10 | 19.61% | 19.61% | 19.61% | 19.61% | 19.61% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T02 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T03 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T04 | 50 | 12 | 24.00% | 24.00% | 24.00% | 24.00% | 24.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T05 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T06 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T01 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | INADMISSIBLE | RECOLLECT |
| P11 | T02 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T03 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T04 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T05 | 48 | 2 | 4.17% | 4.17% | 4.17% | 4.17% | 4.17% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T06 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T01 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T02 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T03 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T04 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T05 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P12 | T06 | 54 | 13 | 24.07% | 24.07% | 24.07% | 24.07% | 24.07% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T01 | 54 | 11 | 20.37% | 20.37% | 20.37% | 20.37% | 20.37% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T02 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T03 | 48 | 9 | 18.75% | 18.75% | 18.75% | 18.75% | 18.75% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T04 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T05 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T06 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T01 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T02 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T03 | 49 | 10 | 20.41% | 20.41% | 20.41% | 20.41% | 20.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T04 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | INADMISSIBLE | RECOLLECT |
| P14 | T05 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T06 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T01 | 48 | 9 | 18.75% | 18.75% | 18.75% | 18.75% | 18.75% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T02 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T03 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T04 | 55 | 11 | 20.00% | 20.00% | 20.00% | 20.00% | 20.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T05 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T06 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T01 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T02 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T03 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T04 | 48 | 1 | 2.08% | 2.08% | 2.08% | 2.08% | 2.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T05 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T06 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T01 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T02 | 55 | 9 | 16.36% | 16.36% | 16.36% | 16.36% | 16.36% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T03 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | INADMISSIBLE | RECOLLECT |
| P17 | T04 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T05 | 54 | 8 | 14.81% | 14.81% | 14.81% | 14.81% | 14.81% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T06 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T01 | 51 | 2 | 3.92% | 3.92% | 3.92% | 3.92% | 3.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T02 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T03 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T04 | 50 | 1 | 2.00% | 2.00% | 2.00% | 2.00% | 2.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T05 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T06 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T01 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T02 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P19 | T03 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T04 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T05 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T06 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T01 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T02 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T03 | 55 | 9 | 16.36% | 16.36% | 16.36% | 16.36% | 16.36% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T04 | 52 | 10 | 19.23% | 19.23% | 19.23% | 19.23% | 19.23% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T05 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | INADMISSIBLE | RECOLLECT |
| P20 | T06 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T01 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P21 | T02 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P21 | T03 | 48 | 12 | 25.00% | 25.00% | 25.00% | 25.00% | 25.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P21 | T04 | 53 | 53 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P21 | T05 | 50 | 49 | 98.00% | 98.00% | 98.00% | 98.00% | 98.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P21 | T06 | 55 | 53 | 96.36% | 96.36% | 96.36% | 96.36% | 96.36% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P22 | T01 | 55 | 9 | 16.36% | 16.36% | 16.36% | 16.36% | 16.36% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T02 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | INADMISSIBLE | RECOLLECT |
| P22 | T03 | 49 | 9 | 18.37% | 18.37% | 18.37% | 18.37% | 18.37% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T04 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T05 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T06 | 48 | 8 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T01 | 48 | 8 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T02 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T03 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T04 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T05 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T06 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T01 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T02 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T03 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T04 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T05 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T06 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |

## 重采/复核范围清单

- `P02` / `T06` [INADMISSIBLE] 参与比较比例 15.38%（活动 8/52）；需复核轨迹段序号范围 [21, 937]
    - 依据：完整性标记缺失/矛盾轨迹段 38 条（池 P02 时段 T06），相关段不进入分子或分母
    - 异常段：行3300 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行3308 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行3318 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行3323 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行3326 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行3353 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行3356 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行3367 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行3380 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行3386 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行3388 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行3406 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行3412 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行3423 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行3450 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行3462 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行3463 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行3464 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行3469 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行3474 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行3476 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行3482 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行3483 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行3484 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行3487 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行3514 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行3524 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行3542 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行3572 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行3579 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行3581 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行3593 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行3598 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行3604 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行3610 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行3612 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行3614 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行3634 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；
- `P03` / `T02` [INADMISSIBLE] 参与比较比例 14.29%（活动 7/49）；需复核轨迹段序号范围 [5, 926]
    - 依据：完整性标记缺失/矛盾轨迹段 27 条（池 P03 时段 T02），相关段不进入分子或分母
    - 异常段：行3970 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行3977 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行3993 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行3997 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行4008 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行4009 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行4031 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行4039 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行4067 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行4079 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行4114 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行4117 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行4128 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行4151 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行4180 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行4192 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行4194 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行4197 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行4198 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行4205 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行4214 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行4220 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行4230 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行4231 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行4245 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行4246 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行4253 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；
- `P08` / `T06` [INADMISSIBLE] 参与比较比例 16.00%（活动 8/50）；需复核轨迹段序号范围 [21, 929]
    - 依据：完整性标记缺失/矛盾轨迹段 30 条（池 P08 时段 T06），相关段不进入分子或分母
    - 异常段：行14229 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行14241 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行14248 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行14257 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行14261 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行14267 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行14268 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行14278 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行14281 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行14297 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行14302 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行14318 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行14329 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行14337 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行14356 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行14377 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行14386 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行14394 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行14397 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行14413 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行14438 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行14445 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行14452 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行14493 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行14501 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行14513 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行14516 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行14518 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行14525 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行14530 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；
- `P11` / `T01` [INADMISSIBLE] 参与比较比例 13.46%（活动 7/52）；需复核轨迹段序号范围 [1, 931]
    - 依据：完整性标记缺失/矛盾轨迹段 32 条（池 P11 时段 T01），相关段不进入分子或分母
    - 异常段：行18166 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行18175 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行18177 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行18179 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行18183 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行18187 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行18209 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行18211 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行18214 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行18218 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行18223 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行18231 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行18232 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行18242 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行18251 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行18257 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行18261 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行18277 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行18289 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行18290 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行18302 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行18306 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行18310 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行18317 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行18319 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行18368 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行18375 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行18377 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行18395 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行18405 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行18451 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行18506 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；
- `P12` / `T05` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P12 时段 T05），无可用轨迹记录
- `P14` / `T04` [INADMISSIBLE] 参与比较比例 11.11%（活动 6/54）；需复核轨迹段序号范围 [13, 929]
    - 依据：完整性标记缺失/矛盾轨迹段 30 条（池 P14 时段 T04），相关段不进入分子或分母
    - 异常段：行24253 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行24257 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行24261 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行24272 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行24301 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行24322 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行24361 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行24364 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行24378 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行24380 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行24385 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行24395 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行24401 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行24402 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行24423 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行24426 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行24432 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行24442 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行24448 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行24461 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行24462 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行24470 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行24503 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行24521 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行24529 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行24545 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行24558 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行24566 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行24576 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行24598 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；
- `P17` / `T03` [INADMISSIBLE] 参与比较比例 7.69%（活动 4/52）；需复核轨迹段序号范围 [9, 929]
    - 依据：完整性标记缺失/矛盾轨迹段 30 条（池 P17 时段 T03），相关段不进入分子或分母
    - 异常段：行29415 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行29416 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行29426 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行29436 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行29440 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行29444 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行29477 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行29488 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行29510 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行29511 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行29512 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行29572 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行29575 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行29588 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行29591 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行29597 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行29605 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行29609 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行29624 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行29625 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行29626 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行29642 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行29643 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行29657 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行29675 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行29676 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行29697 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行29705 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行29712 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行29723 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；
- `P19` / `T02` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P19 时段 T02），无可用轨迹记录
- `P20` / `T05` [INADMISSIBLE] 参与比较比例 12.24%（活动 6/49）；需复核轨迹段序号范围 [17, 938]
    - 依据：完整性标记缺失/矛盾轨迹段 39 条（池 P20 时段 T05），相关段不进入分子或分母
    - 异常段：行35202 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行35216 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行35225 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行35229 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行35235 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行35252 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行35253 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行35255 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行35258 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行35272 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行35277 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行35283 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行35318 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行35332 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行35340 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行35344 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行35345 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行35346 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行35356 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行35365 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行35370 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行35372 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行35374 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行35393 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行35396 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行35398 鱼 F0038 seg=938 标记=`2` completeness_marker_contradictory；行35402 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行35409 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行35411 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行35414 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行35423 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行35437 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行35441 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行35461 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行35463 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行35476 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行35478 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行35482 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行35493 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；
- `P21` / `T01` [DRIFT_REVIEW] 参与比较比例 9.26%（活动 5/54）；需复核轨迹段序号范围 [12, 12]
    - 依据：活动比例随观测时长漂移：首现池 P21，起始轨迹段序号 12，效应 68.79 个百分点
- `P21` / `T02` [DRIFT_REVIEW] 参与比较比例 7.84%（活动 4/51）；需复核轨迹段序号范围 [12, 24]
    - 依据：活动比例随观测时长漂移：首现池 P21，起始轨迹段序号 12，效应 68.79 个百分点
- `P21` / `T03` [DRIFT_REVIEW] 参与比较比例 25.00%（活动 12/48）；需复核轨迹段序号范围 [12, 36]
    - 依据：活动比例随观测时长漂移：首现池 P21，起始轨迹段序号 12，效应 68.79 个百分点
- `P21` / `T04` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 53/53）；需复核轨迹段序号范围 [12, 48]
    - 依据：活动比例随观测时长漂移：首现池 P21，起始轨迹段序号 12，效应 68.79 个百分点
- `P21` / `T05` [DRIFT_REVIEW] 参与比较比例 98.00%（活动 49/50）；需复核轨迹段序号范围 [12, 60]
    - 依据：活动比例随观测时长漂移：首现池 P21，起始轨迹段序号 12，效应 68.79 个百分点
- `P21` / `T06` [DRIFT_REVIEW] 参与比较比例 96.36%（活动 53/55）；需复核轨迹段序号范围 [12, 72]
    - 依据：活动比例随观测时长漂移：首现池 P21，起始轨迹段序号 12，效应 68.79 个百分点
- `P22` / `T02` [INADMISSIBLE] 参与比较比例 13.46%（活动 7/52）；需复核轨迹段序号范围 [5, 931]
    - 依据：完整性标记缺失/矛盾轨迹段 32 条（池 P22 时段 T02），相关段不进入分子或分母
    - 异常段：行37944 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行37949 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行37960 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行37967 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行37970 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行37971 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行37979 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行37981 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行37982 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行37990 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行38030 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行38043 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行38044 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行38072 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行38078 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行38093 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行38097 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行38104 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行38112 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行38127 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行38144 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行38146 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行38151 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行38158 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行38160 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行38161 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行38162 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行38176 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行38217 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行38219 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行38228 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行38264 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；

可入档池：P01 P04 P05 P06 P07 P09 P10 P13 P15 P16 P18 P23 P24 

需重采/复核池：P02 P03 P08 P11 P12 P14 P17 P19 P20 P21 P22 
