# 鱼苗短轨迹活动比例复核报告

- 台账：`/home/liang/feedback/uid42a8691e-default-1356/work/drift-suite/seed-007/ledger.txt`
- 记录行数：43132；处理耗时：4.43 ms；吞吐：9732169 行/秒；峰值 RSS：22.4 MiB

## 一致性底线

- 与逐池活动个体计数事实的活动数差合计：0；鱼只总数差合计：0；不一致池次：0
- 两口径最大逐池差值：0.000 个百分点（界限 1.5）
- 四种口径/处置组合的次序反转：池时段 0、池级 0（均须为 0）
- 保留的全程零活动池-鱼个体：3772；单轨迹池-鱼个体：0；分母鱼只-池次合计：7320
- 去重重复行：142；不可采信完整性异常段：252；整段缺测时段：2；不可采信池时段占比：6.94%（上限 20%）

## 漂移归属

- 首现池：`P08`；起始轨迹段序号：9
- 检出池：P08(seg≥9,Δ=0.678) 

## 逐池逐时段裁定

| 池 | 时段 | 鱼总数 | 活动数 | 规范比例 | fish/mask | fish/strict | pool/mask | pool/strict | 最大口径差pp | 裁定 | 处置 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| P01 | T01 | 49 | 9 | 18.37% | 18.37% | 18.37% | 18.37% | 18.37% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T02 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T03 | 51 | 3 | 5.88% | 5.88% | 5.88% | 5.88% | 5.88% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T04 | 48 | 3 | 6.25% | 6.25% | 6.25% | 6.25% | 6.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T05 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T06 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T01 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T02 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T03 | 52 | 2 | 3.85% | 3.85% | 3.85% | 3.85% | 3.85% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T04 | 49 | 2 | 4.08% | 4.08% | 4.08% | 4.08% | 4.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T05 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T06 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T01 | 51 | 2 | 3.92% | 3.92% | 3.92% | 3.92% | 3.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T02 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T03 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T04 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T05 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T06 | 52 | 10 | 19.23% | 19.23% | 19.23% | 19.23% | 19.23% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T01 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T02 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T03 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T04 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T05 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T06 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T01 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T02 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T03 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T04 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T05 | 49 | 7 | 14.29% | 14.29% | 14.29% | 14.29% | 14.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T06 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T01 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T02 | 51 | 8 | 15.69% | 15.69% | 15.69% | 15.69% | 15.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T03 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T04 | 53 | 7 | 13.21% | 13.21% | 13.21% | 13.21% | 13.21% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T05 | 50 | 2 | 4.00% | 4.00% | 4.00% | 4.00% | 4.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T06 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T01 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T02 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T03 | 49 | 6 | 12.24% | 12.24% | 12.24% | 12.24% | 12.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T04 | 54 | 9 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T05 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T06 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T01 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P08 | T02 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P08 | T03 | 50 | 48 | 96.00% | 96.00% | 96.00% | 96.00% | 96.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P08 | T04 | 55 | 55 | 100.00% | 100.00% | 100.00% | 100.00% | 100.00% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P08 | T05 | 52 | 51 | 98.08% | 98.08% | 98.08% | 98.08% | 98.08% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P08 | T06 | 49 | 47 | 95.92% | 95.92% | 95.92% | 95.92% | 95.92% | 0.00 | INADMISSIBLE | RECOLLECT |
| P09 | T01 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T02 | 54 | 4 | 7.41% | 7.41% | 7.41% | 7.41% | 7.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T03 | 51 | 7 | 13.73% | 13.73% | 13.73% | 13.73% | 13.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T04 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T05 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T06 | 50 | 11 | 22.00% | 22.00% | 22.00% | 22.00% | 22.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T01 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T02 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T03 | 52 | 3 | 5.77% | 5.77% | 5.77% | 5.77% | 5.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T04 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T05 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T06 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T01 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | INADMISSIBLE | RECOLLECT |
| P11 | T02 | 48 | 4 | 8.33% | 8.33% | 8.33% | 8.33% | 8.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T03 | 53 | 6 | 11.32% | 11.32% | 11.32% | 11.32% | 11.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T04 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T05 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T06 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T01 | 52 | 7 | 13.46% | 13.46% | 13.46% | 13.46% | 13.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T02 | 49 | 2 | 4.08% | 4.08% | 4.08% | 4.08% | 4.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T03 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T04 | 51 | 4 | 7.84% | 7.84% | 7.84% | 7.84% | 7.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T05 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P12 | T06 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T01 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T02 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T03 | 55 | 10 | 18.18% | 18.18% | 18.18% | 18.18% | 18.18% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T04 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T05 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T06 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T01 | 54 | 1 | 1.85% | 1.85% | 1.85% | 1.85% | 1.85% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T02 | 51 | 5 | 9.80% | 9.80% | 9.80% | 9.80% | 9.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T03 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T04 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | INADMISSIBLE | RECOLLECT |
| P14 | T05 | 50 | 5 | 10.00% | 10.00% | 10.00% | 10.00% | 10.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T06 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T01 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T02 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T03 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T04 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T05 | 51 | 9 | 17.65% | 17.65% | 17.65% | 17.65% | 17.65% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T06 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T01 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T02 | 53 | 8 | 15.09% | 15.09% | 15.09% | 15.09% | 15.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T03 | 50 | 6 | 12.00% | 12.00% | 12.00% | 12.00% | 12.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T04 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T05 | 52 | 4 | 7.69% | 7.69% | 7.69% | 7.69% | 7.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T06 | 49 | 9 | 18.37% | 18.37% | 18.37% | 18.37% | 18.37% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T01 | 49 | 8 | 16.33% | 16.33% | 16.33% | 16.33% | 16.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T02 | 54 | 5 | 9.26% | 9.26% | 9.26% | 9.26% | 9.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T03 | 51 | 3 | 5.88% | 5.88% | 5.88% | 5.88% | 5.88% | 0.00 | INADMISSIBLE | RECOLLECT |
| P17 | T04 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T05 | 53 | 5 | 9.43% | 9.43% | 9.43% | 9.43% | 9.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T06 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T01 | 50 | 7 | 14.00% | 14.00% | 14.00% | 14.00% | 14.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T02 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T03 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T04 | 49 | 11 | 22.45% | 22.45% | 22.45% | 22.45% | 22.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T05 | 54 | 9 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T06 | 51 | 2 | 3.92% | 3.92% | 3.92% | 3.92% | 3.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T01 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T02 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P19 | T03 | 53 | 11 | 20.75% | 20.75% | 20.75% | 20.75% | 20.75% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T04 | 50 | 11 | 22.00% | 22.00% | 22.00% | 22.00% | 22.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T05 | 55 | 7 | 12.73% | 12.73% | 12.73% | 12.73% | 12.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T06 | 52 | 12 | 23.08% | 23.08% | 23.08% | 23.08% | 23.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T01 | 52 | 10 | 19.23% | 19.23% | 19.23% | 19.23% | 19.23% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T02 | 49 | 3 | 6.12% | 6.12% | 6.12% | 6.12% | 6.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T03 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T04 | 51 | 2 | 3.92% | 3.92% | 3.92% | 3.92% | 3.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T05 | 48 | 6 | 12.50% | 12.50% | 12.50% | 12.50% | 12.50% | 0.00 | INADMISSIBLE | RECOLLECT |
| P20 | T06 | 53 | 11 | 20.75% | 20.75% | 20.75% | 20.75% | 20.75% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T01 | 53 | 3 | 5.66% | 5.66% | 5.66% | 5.66% | 5.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T02 | 50 | 4 | 8.00% | 8.00% | 8.00% | 8.00% | 8.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T03 | 55 | 4 | 7.27% | 7.27% | 7.27% | 7.27% | 7.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T04 | 52 | 6 | 11.54% | 11.54% | 11.54% | 11.54% | 11.54% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T05 | 49 | 9 | 18.37% | 18.37% | 18.37% | 18.37% | 18.37% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T06 | 54 | 3 | 5.56% | 5.56% | 5.56% | 5.56% | 5.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T01 | 54 | 6 | 11.11% | 11.11% | 11.11% | 11.11% | 11.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T02 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | INADMISSIBLE | RECOLLECT |
| P22 | T03 | 48 | 7 | 14.58% | 14.58% | 14.58% | 14.58% | 14.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T04 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T05 | 50 | 2 | 4.00% | 4.00% | 4.00% | 4.00% | 4.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T06 | 55 | 8 | 14.55% | 14.55% | 14.55% | 14.55% | 14.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T01 | 55 | 5 | 9.09% | 9.09% | 9.09% | 9.09% | 9.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T02 | 52 | 8 | 15.38% | 15.38% | 15.38% | 15.38% | 15.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T03 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T04 | 54 | 7 | 12.96% | 12.96% | 12.96% | 12.96% | 12.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T05 | 51 | 6 | 11.76% | 11.76% | 11.76% | 11.76% | 11.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T06 | 48 | 8 | 16.67% | 16.67% | 16.67% | 16.67% | 16.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T01 | 48 | 5 | 10.42% | 10.42% | 10.42% | 10.42% | 10.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T02 | 53 | 4 | 7.55% | 7.55% | 7.55% | 7.55% | 7.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T03 | 50 | 3 | 6.00% | 6.00% | 6.00% | 6.00% | 6.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T04 | 55 | 6 | 10.91% | 10.91% | 10.91% | 10.91% | 10.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T05 | 52 | 5 | 9.62% | 9.62% | 9.62% | 9.62% | 9.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T06 | 49 | 4 | 8.16% | 8.16% | 8.16% | 8.16% | 8.16% | 0.00 | ARCHIVE_OK | ARCHIVE |

## 重采/复核范围清单

- `P02` / `T06` [INADMISSIBLE] 参与比较比例 9.80%（活动 5/51）；需复核轨迹段序号范围 [21, 938]
    - 依据：完整性标记缺失/矛盾轨迹段 39 条（池 P02 时段 T06），相关段不进入分子或分母
    - 异常段：行3340 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行3344 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行3352 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行3363 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行3366 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行3371 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行3377 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行3380 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行3404 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行3414 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行3432 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行3442 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行3446 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行3452 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行3454 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行3459 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行3461 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行3463 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行3466 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行3471 鱼 F0038 seg=938 标记=`2` completeness_marker_contradictory；行3479 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行3489 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行3520 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行3521 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行3524 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行3542 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行3551 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行3555 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行3581 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行3606 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行3621 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行3623 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行3628 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行3639 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行3644 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行3649 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行3650 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行3656 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行3669 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；
- `P03` / `T02` [INADMISSIBLE] 参与比较比例 12.50%（活动 6/48）；需复核轨迹段序号范围 [5, 927]
    - 依据：完整性标记缺失/矛盾轨迹段 28 条（池 P03 时段 T02），相关段不进入分子或分母
    - 异常段：行3991 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行3995 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行4008 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行4009 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行4012 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行4017 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行4031 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行4043 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行4050 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行4055 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行4057 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行4059 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行4077 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行4093 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行4110 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行4115 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行4118 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行4125 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行4128 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行4130 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行4132 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行4143 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行4150 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行4194 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行4225 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行4227 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行4280 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行4293 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；
- `P08` / `T01` [DRIFT_REVIEW] 参与比较比例 10.42%（活动 5/48）；需复核轨迹段序号范围 [9, 12]
    - 依据：活动比例随观测时长漂移：首现池 P08，起始轨迹段序号 9，效应 67.81 个百分点
- `P08` / `T02` [DRIFT_REVIEW] 参与比较比例 9.43%（活动 5/53）；需复核轨迹段序号范围 [9, 24]
    - 依据：活动比例随观测时长漂移：首现池 P08，起始轨迹段序号 9，效应 67.81 个百分点
- `P08` / `T03` [DRIFT_REVIEW] 参与比较比例 96.00%（活动 48/50）；需复核轨迹段序号范围 [9, 36]
    - 依据：活动比例随观测时长漂移：首现池 P08，起始轨迹段序号 9，效应 67.81 个百分点
- `P08` / `T04` [DRIFT_REVIEW] 参与比较比例 100.00%（活动 55/55）；需复核轨迹段序号范围 [9, 48]
    - 依据：活动比例随观测时长漂移：首现池 P08，起始轨迹段序号 9，效应 67.81 个百分点
- `P08` / `T05` [DRIFT_REVIEW] 参与比较比例 98.08%（活动 51/52）；需复核轨迹段序号范围 [9, 60]
    - 依据：活动比例随观测时长漂移：首现池 P08，起始轨迹段序号 9，效应 67.81 个百分点
- `P08` / `T06` [INADMISSIBLE] 参与比较比例 95.92%（活动 47/49）；需复核轨迹段序号范围 [21, 930]
    - 依据：完整性标记缺失/矛盾轨迹段 31 条（池 P08 时段 T06），相关段不进入分子或分母
    - 异常段：行14277 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行14286 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行14313 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行14320 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行14327 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行14352 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行14357 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行14358 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行14364 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行14370 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行14393 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行14395 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行14402 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行14415 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行14437 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行14441 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行14447 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行14448 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行14449 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行14451 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行14457 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行14473 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行14507 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行14518 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行14539 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行14546 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行14547 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行14556 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行14562 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行14566 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行14594 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；
- `P11` / `T01` [INADMISSIBLE] 参与比较比例 7.84%（活动 4/51）；需复核轨迹段序号范围 [1, 932]
    - 依据：完整性标记缺失/矛盾轨迹段 33 条（池 P11 时段 T01），相关段不进入分子或分母
    - 异常段：行18219 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行18232 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行18242 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行18243 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行18244 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行18257 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行18292 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行18300 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行18307 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行18309 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行18314 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行18326 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行18333 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行18341 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行18344 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行18347 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行18353 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行18361 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行18366 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行18384 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行18389 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行18390 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行18393 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行18394 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行18414 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行18419 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行18430 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行18433 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行18465 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行18493 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行18495 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行18507 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行18516 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；
- `P12` / `T05` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P12 时段 T05），无可用轨迹记录
- `P14` / `T04` [INADMISSIBLE] 参与比较比例 9.43%（活动 5/53）；需复核轨迹段序号范围 [13, 930]
    - 依据：完整性标记缺失/矛盾轨迹段 31 条（池 P14 时段 T04），相关段不进入分子或分母
    - 异常段：行24291 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行24294 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行24295 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行24344 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行24359 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行24364 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行24379 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行24398 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行24424 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行24440 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行24444 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行24451 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行24456 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行24464 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行24466 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行24468 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行24471 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行24482 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行24484 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行24521 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行24534 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行24538 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行24568 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行24571 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行24579 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行24581 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行24587 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行24589 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行24607 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行24614 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行24623 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；
- `P17` / `T03` [INADMISSIBLE] 参与比较比例 5.88%（活动 3/51）；需复核轨迹段序号范围 [9, 930]
    - 依据：完整性标记缺失/矛盾轨迹段 31 条（池 P17 时段 T03），相关段不进入分子或分母
    - 异常段：行29489 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行29497 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行29506 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行29530 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行29532 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行29558 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行29573 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行29577 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行29585 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行29590 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行29600 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行29605 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行29607 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行29608 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行29615 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行29624 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行29642 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行29659 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行29661 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行29665 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行29668 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行29691 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行29699 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行29712 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行29728 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行29737 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行29740 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行29743 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行29744 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行29747 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行29786 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；
- `P19` / `T02` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P19 时段 T02），无可用轨迹记录
- `P20` / `T05` [INADMISSIBLE] 参与比较比例 12.50%（活动 6/48）；需复核轨迹段序号范围 [17, 925]
    - 依据：完整性标记缺失/矛盾轨迹段 26 条（池 P20 时段 T05），相关段不进入分子或分母
    - 异常段：行35241 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行35245 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行35261 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行35267 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行35268 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行35287 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行35298 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行35304 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行35310 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行35340 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行35371 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行35376 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行35385 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行35398 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行35408 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行35420 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行35426 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行35444 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行35462 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行35463 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行35471 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行35480 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行35496 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行35519 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行35534 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行35537 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；
- `P22` / `T02` [INADMISSIBLE] 参与比较比例 11.76%（活动 6/51）；需复核轨迹段序号范围 [5, 932]
    - 依据：完整性标记缺失/矛盾轨迹段 33 条（池 P22 时段 T02），相关段不进入分子或分母
    - 异常段：行38041 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行38042 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行38048 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行38053 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行38057 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行38069 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行38070 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行38092 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行38103 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行38118 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行38120 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行38136 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行38153 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行38166 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行38186 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行38195 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行38207 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行38215 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行38237 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行38242 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行38243 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行38247 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行38252 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行38255 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行38264 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行38272 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行38287 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行38292 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行38296 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行38298 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行38304 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行38310 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行38326 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；

可入档池：P01 P04 P05 P06 P07 P09 P10 P13 P15 P16 P18 P21 P23 P24 

需重采/复核池：P02 P03 P08 P11 P12 P14 P17 P19 P20 P22 
