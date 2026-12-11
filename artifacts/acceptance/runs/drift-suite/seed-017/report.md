# 鱼苗短轨迹活动比例复核报告

- 台账：`/home/liang/feedback/uid42a8691e-default-1356/work/drift-suite/seed-017/ledger.txt`
- 记录行数：43122；处理耗时：5.88 ms；吞吐：7335749 行/秒；峰值 RSS：22.6 MiB

## 一致性底线

- 与逐池活动个体计数事实的活动数差合计：0；鱼只总数差合计：0；不一致池次：0
- 两口径最大逐池差值：0.000 个百分点（界限 1.5）
- 四种口径/处置组合的次序反转：池时段 0、池级 0（均须为 0）
- 保留的全程零活动池-鱼个体：3708；单轨迹池-鱼个体：0；分母鱼只-池次合计：7316
- 去重重复行：142；不可采信完整性异常段：248；整段缺测时段：2；不可采信池时段占比：6.94%（上限 20%）

## 漂移归属

- 首现池：`P18`；起始轨迹段序号：9
- 检出池：P18(seg≥9,Δ=0.690) 

## 逐池逐时段裁定

| 池 | 时段 | 鱼总数 | 活动数 | 规范比例 | fish/mask | fish/strict | pool/mask | pool/strict | 最大口径差pp | 裁定 | 处置 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| P01 | T01 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T02 | 48 | 8 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T03 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T04 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T05 | 55 | 3 | 5.45% | 5.45% | 5.45% | 5.45% | 5.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T06 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T01 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T02 | 49 | 1 | 2.04% | 2.04% | 2.04% | 2.04% | 2.04% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T03 | 54 | 8 | 14.81% | 14.81% | 14.81% | 14.81% | 14.81% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T04 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T05 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T06 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T01 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T02 | 50 | 8 | 16.00% | 16.00% | 16.00% | 16.00% | 16.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T03 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T04 | 52 | 3 | 5.77% | 5.77% | 5.77% | 5.77% | 5.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T05 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T06 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T01 | 54 | 8 | 14.81% | 14.81% | 14.81% | 14.81% | 14.81% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T02 | 51 | 10 | 19.61% | 19.61% | 19.61% | 19.61% | 19.61% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T03 | 48 | 8 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T04 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T05 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T06 | 55 | 10 | 18.18% | 18.18% | 18.18% | 18.18% | 18.18% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T01 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T02 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T03 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T04 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T05 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T06 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T01 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T02 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T03 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T04 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T05 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T06 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T01 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T02 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T03 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T04 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T05 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T06 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T01 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T02 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T03 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T04 | 49 | 2 | 4.08% | 4.08% | 4.08% | 4.08% | 4.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T05 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T06 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | INADMISSIBLE | RECOLLECT |
| P09 | T01 | 51 | 3 | 5.88% | 5.88% | 5.88% | 5.88% | 5.88% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T02 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T03 | 53 | 9 | 16.98% | 16.98% | 16.98% | 16.98% | 16.98% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T04 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T05 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T06 | 52 | 3 | 5.77% | 5.77% | 5.77% | 5.77% | 5.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T01 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T02 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T03 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T04 | 51 | 3 | 5.88% | 5.88% | 5.88% | 5.88% | 5.88% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T05 | 48 | 9 | 18.75% | 18.75% | 18.75% | 18.75% | 18.75% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T06 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T01 | 53 | 2 | 3.77% | 3.77% | 3.77% | 3.77% | 3.77% | 0.00 | INADMISSIBLE | RECOLLECT |
| P11 | T02 | 50 | 2 | 4.00% | 4.00% | 4.00% | 4.00% | 4.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T03 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T04 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T05 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T06 | 54 | 10 | 18.52% | 18.52% | 18.52% | 18.52% | 18.52% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T01 | 54 | 12 | 22.22% | 22.22% | 22.22% | 22.22% | 22.22% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T02 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T03 | 48 | 2 | 4.17% | 4.17% | 4.17% | 4.17% | 4.17% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T04 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T05 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P12 | T06 | 55 | 2 | 3.64% | 3.64% | 3.64% | 3.64% | 3.64% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T01 | 55 | 9 | 16.36% | 16.36% | 16.36% | 16.36% | 16.36% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T02 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T03 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T04 | 54 | 9 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T05 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T06 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T01 | 48 | 8 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T02 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T03 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T04 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | INADMISSIBLE | RECOLLECT |
| P14 | T05 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T06 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T01 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T02 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T03 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T04 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T05 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T06 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T01 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T02 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T03 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T04 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T05 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T06 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T01 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T02 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T03 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | INADMISSIBLE | RECOLLECT |
| P17 | T04 | 50 | 2 | 4.00% | 4.00% | 4.00% | 4.00% | 4.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T05 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T06 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T01 | 52 | 2 | 3.85% | 3.85% | 3.85% | 3.85% | 3.85% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P18 | T02 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P18 | T03 | 54 | 54 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P18 | T04 | 51 | 51 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P18 | T05 | 48 | 47 | 97.92% | 97.92% | 97.92% | 97.92% | 97.92% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P18 | T06 | 53 | 53 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P19 | T01 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T02 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P19 | T03 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T04 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T05 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T06 | 54 | 10 | 18.52% | 18.52% | 18.52% | 18.52% | 18.52% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T01 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T02 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T03 | 48 | 11 | 22.92% | 22.92% | 22.92% | 22.92% | 22.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T04 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T05 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P20 | T06 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T01 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T02 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T03 | 49 | 5 | 10.20% | 10.20% | 10.20% | 10.20% | 10.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T04 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T05 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T06 | 48 | 8 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T01 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T02 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | INADMISSIBLE | RECOLLECT |
| P22 | T03 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T04 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T05 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T06 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T01 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T02 | 54 | 10 | 18.52% | 18.52% | 18.52% | 18.52% | 18.52% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T03 | 51 | 3 | 5.88% | 5.88% | 5.88% | 5.88% | 5.88% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T04 | 48 | 2 | 4.17% | 4.17% | 4.17% | 4.17% | 4.17% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T05 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T06 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T01 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T02 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T03 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T04 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T05 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T06 | 51 | 3 | 5.88% | 5.88% | 5.88% | 5.88% | 5.88% | 0.00 | ARCHIVE_OK | ARCHIVE |

## 重采/复核范围清单

- `P02` / `T06` [INADMISSIBLE] 参与比较比例 9.43%（活动 5/53）；需复核轨迹段序号范围 [21, 934]
    - 依据：完整性标记缺失/矛盾轨迹段 35 条（池 P02 时段 T06），相关段不进入分子或分母
    - 异常段：行3308 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行3316 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行3324 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行3326 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行3336 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行3341 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行3343 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行3360 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行3369 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行3371 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行3375 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行3385 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行3397 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行3398 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行3407 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行3420 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行3427 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行3436 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行3437 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行3454 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行3456 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行3458 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行3482 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行3498 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行3505 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行3517 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行3525 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行3526 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行3549 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行3571 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行3573 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行3576 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行3602 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行3604 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行3617 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；
- `P03` / `T02` [INADMISSIBLE] 参与比较比例 16.00%（活动 8/50）；需复核轨迹段序号范围 [5, 937]
    - 依据：完整性标记缺失/矛盾轨迹段 38 条（池 P03 时段 T02），相关段不进入分子或分母
    - 异常段：行3944 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行3955 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行3965 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行3978 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行3983 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行3997 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行4014 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行4018 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行4022 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行4023 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行4069 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行4075 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行4098 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行4104 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行4110 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行4111 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行4119 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行4120 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行4121 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行4147 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行4159 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行4160 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行4175 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行4197 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行4201 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行4204 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行4211 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行4216 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行4239 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行4240 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行4241 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行4244 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行4256 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行4259 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行4265 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行4266 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行4268 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行4271 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；
- `P08` / `T06` [INADMISSIBLE] 参与比较比例 9.80%（活动 5/51）；需复核轨迹段序号范围 [21, 926]
    - 依据：完整性标记缺失/矛盾轨迹段 27 条（池 P08 时段 T06），相关段不进入分子或分母
    - 异常段：行14292 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行14303 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行14317 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行14321 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行14336 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行14337 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行14348 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行14362 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行14365 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行14385 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行14417 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行14426 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行14441 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行14445 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行14452 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行14454 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行14471 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行14480 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行14514 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行14536 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行14549 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行14552 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行14555 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行14567 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行14571 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行14572 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行14573 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；
- `P11` / `T01` [INADMISSIBLE] 参与比较比例 3.77%（活动 2/53）；需复核轨迹段序号范围 [1, 928]
    - 依据：完整性标记缺失/矛盾轨迹段 29 条（池 P11 时段 T01），相关段不进入分子或分母
    - 异常段：行18196 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行18223 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行18245 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行18255 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行18273 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行18274 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行18276 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行18279 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行18281 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行18296 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行18301 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行18302 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行18305 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行18307 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行18346 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行18347 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行18351 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行18354 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行18376 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行18395 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行18399 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行18411 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行18424 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行18453 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行18463 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行18468 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行18493 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行18513 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行18521 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；
- `P12` / `T05` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P12 时段 T05），无可用轨迹记录
- `P14` / `T04` [INADMISSIBLE] 参与比较比例 9.09%（活动 5/55）；需复核轨迹段序号范围 [13, 926]
    - 依据：完整性标记缺失/矛盾轨迹段 27 条（池 P14 时段 T04），相关段不进入分子或分母
    - 异常段：行24279 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行24283 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行24345 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行24346 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行24348 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行24353 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行24389 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行24423 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行24436 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行24440 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行24459 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行24460 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行24462 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行24486 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行24487 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行24489 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行24501 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行24507 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行24537 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行24570 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行24572 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行24583 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行24600 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行24602 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行24612 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行24614 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行24625 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；
- `P17` / `T03` [INADMISSIBLE] 参与比较比例 7.55%（活动 4/53）；需复核轨迹段序号范围 [9, 926]
    - 依据：完整性标记缺失/矛盾轨迹段 27 条（池 P17 时段 T03），相关段不进入分子或分母
    - 异常段：行29430 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行29432 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行29439 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行29453 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行29461 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行29488 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行29499 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行29500 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行29506 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行29508 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行29522 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行29523 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行29527 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行29538 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行29541 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行29545 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行29576 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行29577 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行29595 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行29629 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行29650 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行29690 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行29692 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行29715 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行29716 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行29720 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行29723 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；
- `P18` / `T01` [DRIFT_REVIEW] 参与比较比例 3.85%（活动 2/52）；需复核轨迹段序号范围 [9, 12]
    - 依据：活动比例随观测时长漂移：首现池 P18，起始轨迹段序号 9，效应 68.98 个百分点
- `P18` / `T02` [DRIFT_REVIEW] 参与比较比例 16.33%（活动 8/49）；需复核轨迹段序号范围 [9, 24]
    - 依据：活动比例随观测时长漂移：首现池 P18，起始轨迹段序号 9，效应 68.98 个百分点
- `P18` / `T03` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 54/54）；需复核轨迹段序号范围 [9, 36]
    - 依据：活动比例随观测时长漂移：首现池 P18，起始轨迹段序号 9，效应 68.98 个百分点
- `P18` / `T04` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 51/51）；需复核轨迹段序号范围 [9, 48]
    - 依据：活动比例随观测时长漂移：首现池 P18，起始轨迹段序号 9，效应 68.98 个百分点
- `P18` / `T05` [DRIFT_REVIEW] 参与比较比例 97.92%（活动 47/48）；需复核轨迹段序号范围 [9, 60]
    - 依据：活动比例随观测时长漂移：首现池 P18，起始轨迹段序号 9，效应 68.98 个百分点
- `P18` / `T06` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 53/53）；需复核轨迹段序号范围 [9, 72]
    - 依据：活动比例随观测时长漂移：首现池 P18，起始轨迹段序号 9，效应 68.98 个百分点
- `P19` / `T02` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P19 时段 T02），无可用轨迹记录
- `P20` / `T05` [INADMISSIBLE] 参与比较比例 14.00%（活动 7/50）；需复核轨迹段序号范围 [17, 935]
    - 依据：完整性标记缺失/矛盾轨迹段 36 条（池 P20 时段 T05），相关段不进入分子或分母
    - 异常段：行35228 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行35235 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行35238 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行35240 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行35242 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行35245 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行35252 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行35261 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行35265 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行35271 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行35306 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行35331 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行35344 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行35350 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行35352 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行35370 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行35379 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行35381 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行35386 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行35393 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行35400 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行35407 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行35408 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行35415 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行35416 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行35421 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行35422 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行35437 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行35441 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行35451 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行35452 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行35485 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行35497 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行35503 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行35538 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行35542 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；
- `P22` / `T02` [INADMISSIBLE] 参与比较比例 15.09%（活动 8/53）；需复核轨迹段序号范围 [5, 928]
    - 依据：完整性标记缺失/矛盾轨迹段 29 条（池 P22 时段 T02），相关段不进入分子或分母
    - 异常段：行37942 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行37966 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行37973 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行38002 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行38007 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行38021 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行38029 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行38036 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行38049 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行38057 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行38066 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行38069 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行38101 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行38108 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行38116 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行38118 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行38120 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行38122 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行38160 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行38161 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行38175 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行38177 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行38190 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行38213 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行38227 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行38238 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行38241 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行38255 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行38262 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；

可入档池：P01 P04 P05 P06 P07 P09 P10 P13 P15 P16 P21 P23 P24 

需重采/复核池：P02 P03 P08 P11 P12 P14 P17 P18 P19 P20 P22 
