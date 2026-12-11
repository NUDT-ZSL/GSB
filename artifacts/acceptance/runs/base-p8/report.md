# 鱼苗短轨迹活动比例复核报告

- 台账：`work/base/ledger.txt`
- 记录行数：1114930；处理耗时：0.00 ms；吞吐：0 行/秒；峰值 RSS：124 MiB

## 一致性底线

- 与逐池活动个体计数事实的活动数差合计：0；鱼只总数差合计：0；不一致池次：0
- 两口径最大逐池差值：0.000 个百分点（界限 1.5）
- 四种口径/处置组合的次序反转：池时段 0、池级 0（均须为 0）
- 保留的全程零活动池-鱼个体：1602；单轨迹池-鱼个体：413；分母鱼只-池次合计：92899
- 去重重复行：4306；不可采信完整性异常段：261；整段缺测时段：2；不可采信池时段占比：6.94%（上限 20%）

## 漂移归属

- 首现池：`P07`；起始轨迹段序号：37
- 检出池：P07(seg≥37,Δ=0.28) P08(seg≥49,Δ=0.13) 

## 逐池逐时段裁定

| 池 | 时段 | 鱼总数 | 活动数 | 规范比例 | fish/mask | fish/strict | pool/mask | pool/strict | 最大口径差pp | 裁定 | 处置 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| P01 | T01 | 638 | 109 | 17.08% | 17.08% | 17.08% | 17.08% | 17.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T02 | 638 | 109 | 17.08% | 17.08% | 17.08% | 17.08% | 17.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T03 | 637 | 107 | 16.80% | 16.80% | 16.80% | 16.80% | 16.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T04 | 637 | 113 | 17.74% | 17.74% | 17.74% | 17.74% | 17.74% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T05 | 637 | 108 | 16.95% | 16.95% | 16.95% | 16.95% | 16.95% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T06 | 637 | 115 | 18.05% | 18.05% | 18.05% | 18.05% | 18.05% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T01 | 595 | 111 | 18.66% | 18.66% | 18.66% | 18.66% | 18.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T02 | 595 | 124 | 20.84% | 20.84% | 20.84% | 20.84% | 20.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T03 | 595 | 115 | 19.33% | 19.33% | 19.33% | 19.33% | 19.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T04 | 594 | 129 | 21.72% | 21.72% | 21.72% | 21.72% | 21.72% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T05 | 594 | 118 | 19.87% | 19.87% | 19.87% | 19.87% | 19.87% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T06 | 594 | 116 | 19.53% | 19.53% | 19.53% | 19.53% | 19.53% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T01 | 600 | 128 | 21.33% | 21.33% | 21.33% | 21.33% | 21.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T02 | 600 | 133 | 22.17% | 22.17% | 22.17% | 22.17% | 22.17% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T03 | 600 | 132 | 22.00% | 22.00% | 22.00% | 22.00% | 22.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T04 | 600 | 135 | 22.50% | 22.50% | 22.50% | 22.50% | 22.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T05 | 599 | 136 | 22.70% | 22.70% | 22.70% | 22.70% | 22.70% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T06 | 599 | 137 | 22.87% | 22.87% | 22.87% | 22.87% | 22.87% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T01 | 667 | 160 | 23.99% | 23.99% | 23.99% | 23.99% | 23.99% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T02 | 666 | 171 | 25.68% | 25.68% | 25.68% | 25.68% | 25.68% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T03 | 666 | 169 | 25.38% | 25.38% | 25.38% | 25.38% | 25.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T04 | 666 | 177 | 26.58% | 26.58% | 26.58% | 26.58% | 26.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T05 | 666 | 157 | 23.57% | 23.57% | 23.57% | 23.57% | 23.57% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T06 | 666 | 172 | 25.83% | 25.83% | 25.83% | 25.83% | 25.83% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T01 | 662 | 171 | 25.83% | 25.83% | 25.83% | 25.83% | 25.83% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T02 | 662 | 184 | 27.79% | 27.79% | 27.79% | 27.79% | 27.79% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T03 | 661 | 176 | 26.63% | 26.63% | 26.63% | 26.63% | 26.63% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T04 | 661 | 191 | 28.90% | 28.90% | 28.90% | 28.90% | 28.90% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T05 | 661 | 179 | 27.08% | 27.08% | 27.08% | 27.08% | 27.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T06 | 661 | 189 | 28.59% | 28.59% | 28.59% | 28.59% | 28.59% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T01 | 694 | 202 | 29.11% | 29.11% | 29.11% | 29.11% | 29.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T02 | 694 | 212 | 30.55% | 30.55% | 30.55% | 30.55% | 30.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T03 | 693 | 197 | 28.43% | 28.43% | 28.43% | 28.43% | 28.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T04 | 693 | 212 | 30.59% | 30.59% | 30.59% | 30.59% | 30.59% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T05 | 693 | 200 | 28.86% | 28.86% | 28.86% | 28.86% | 28.86% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T06 | 693 | 215 | 31.02% | 31.02% | 31.02% | 31.02% | 31.02% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T01 | 672 | 203 | 30.21% | 30.21% | 30.21% | 30.21% | 30.21% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P07 | T02 | 672 | 227 | 33.78% | 33.78% | 33.78% | 33.78% | 33.78% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P07 | T03 | 672 | 214 | 31.85% | 31.85% | 31.85% | 31.85% | 31.85% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P07 | T04 | 672 | 409 | 60.86% | 60.86% | 60.86% | 60.86% | 60.86% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P07 | T05 | 672 | 387 | 57.59% | 57.59% | 57.59% | 57.59% | 57.59% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P07 | T06 | 672 | 406 | 60.42% | 60.42% | 60.42% | 60.42% | 60.42% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P08 | T01 | 695 | 230 | 33.09% | 33.09% | 33.09% | 33.09% | 33.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T02 | 695 | 245 | 35.25% | 35.25% | 35.25% | 35.25% | 35.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T03 | 695 | 236 | 33.96% | 33.96% | 33.96% | 33.96% | 33.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T04 | 695 | 253 | 36.40% | 36.40% | 36.40% | 36.40% | 36.40% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T05 | 695 | 328 | 47.19% | 47.19% | 47.19% | 47.19% | 47.19% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P08 | T06 | 695 | 333 | 47.91% | 47.91% | 47.91% | 47.91% | 47.91% | 0.00 | INADMISSIBLE | RECOLLECT |
| P09 | T01 | 611 | 213 | 34.86% | 34.86% | 34.86% | 34.86% | 34.86% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T02 | 610 | 233 | 38.20% | 38.20% | 38.20% | 38.20% | 38.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T03 | 610 | 228 | 37.38% | 37.38% | 37.38% | 37.38% | 37.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T04 | 610 | 238 | 39.02% | 39.02% | 39.02% | 39.02% | 39.02% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T05 | 610 | 221 | 36.23% | 36.23% | 36.23% | 36.23% | 36.23% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T06 | 610 | 281 | 46.07% | 46.07% | 46.07% | 46.07% | 46.07% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P10 | T01 | 616 | 230 | 37.34% | 37.34% | 37.34% | 37.34% | 37.34% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T02 | 616 | 244 | 39.61% | 39.61% | 39.61% | 39.61% | 39.61% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T03 | 616 | 240 | 38.96% | 38.96% | 38.96% | 38.96% | 38.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T04 | 616 | 257 | 41.72% | 41.72% | 41.72% | 41.72% | 41.72% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T05 | 616 | 236 | 38.31% | 38.31% | 38.31% | 38.31% | 38.31% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T06 | 615 | 247 | 40.16% | 40.16% | 40.16% | 40.16% | 40.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T01 | 699 | 284 | 40.63% | 40.63% | 40.63% | 40.63% | 40.63% | 0.00 | INADMISSIBLE | RECOLLECT |
| P11 | T02 | 699 | 301 | 43.06% | 43.06% | 43.06% | 43.06% | 43.06% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P11 | T03 | 699 | 289 | 41.34% | 41.34% | 41.34% | 41.34% | 41.34% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T04 | 699 | 305 | 43.63% | 43.63% | 43.63% | 43.63% | 43.63% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P11 | T05 | 699 | 281 | 40.20% | 40.20% | 40.20% | 40.20% | 40.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T06 | 699 | 301 | 43.06% | 43.06% | 43.06% | 43.06% | 43.06% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P12 | T01 | 702 | 305 | 43.45% | 43.45% | 43.45% | 43.45% | 43.45% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P12 | T02 | 702 | 320 | 45.58% | 45.58% | 45.58% | 45.58% | 45.58% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P12 | T03 | 702 | 314 | 44.73% | 44.73% | 44.73% | 44.73% | 44.73% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P12 | T04 | 701 | 323 | 46.08% | 46.08% | 46.08% | 46.08% | 46.08% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P12 | T05 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P12 | T06 | 701 | 314 | 44.79% | 44.79% | 44.79% | 44.79% | 44.79% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P13 | T01 | 666 | 308 | 46.25% | 46.25% | 46.25% | 46.25% | 46.25% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P13 | T02 | 666 | 322 | 48.35% | 48.35% | 48.35% | 48.35% | 48.35% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T03 | 666 | 311 | 46.70% | 46.70% | 46.70% | 46.70% | 46.70% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P13 | T04 | 665 | 333 | 50.08% | 50.08% | 50.08% | 50.08% | 50.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T05 | 665 | 308 | 46.32% | 46.32% | 46.32% | 46.32% | 46.32% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P13 | T06 | 665 | 326 | 49.02% | 49.02% | 49.02% | 49.02% | 49.02% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T01 | 700 | 335 | 47.86% | 47.86% | 47.86% | 47.86% | 47.86% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T02 | 700 | 358 | 51.14% | 51.14% | 51.14% | 51.14% | 51.14% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T03 | 700 | 344 | 49.14% | 49.14% | 49.14% | 49.14% | 49.14% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T04 | 700 | 361 | 51.57% | 51.57% | 51.57% | 51.57% | 51.57% | 0.00 | INADMISSIBLE | RECOLLECT |
| P14 | T05 | 699 | 332 | 47.50% | 47.50% | 47.50% | 47.50% | 47.50% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P14 | T06 | 699 | 355 | 50.79% | 50.79% | 50.79% | 50.79% | 50.79% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T01 | 617 | 307 | 49.76% | 49.76% | 49.76% | 49.76% | 49.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T02 | 617 | 330 | 53.48% | 53.48% | 53.48% | 53.48% | 53.48% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T03 | 617 | 316 | 51.22% | 51.22% | 51.22% | 51.22% | 51.22% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T04 | 616 | 340 | 55.19% | 55.19% | 55.19% | 55.19% | 55.19% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T05 | 616 | 310 | 50.32% | 50.32% | 50.32% | 50.32% | 50.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T06 | 616 | 324 | 52.60% | 52.60% | 52.60% | 52.60% | 52.60% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T01 | 693 | 367 | 52.96% | 52.96% | 52.96% | 52.96% | 52.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T02 | 693 | 395 | 57.00% | 57.00% | 57.00% | 57.00% | 57.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T03 | 692 | 375 | 54.19% | 54.19% | 54.19% | 54.19% | 54.19% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T04 | 692 | 406 | 58.67% | 58.67% | 58.67% | 58.67% | 58.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T05 | 692 | 366 | 52.89% | 52.89% | 52.89% | 52.89% | 52.89% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T06 | 692 | 381 | 55.06% | 55.06% | 55.06% | 55.06% | 55.06% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T01 | 646 | 348 | 53.87% | 53.87% | 53.87% | 53.87% | 53.87% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T02 | 646 | 371 | 57.43% | 57.43% | 57.43% | 57.43% | 57.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T03 | 646 | 357 | 55.26% | 55.26% | 55.26% | 55.26% | 55.26% | 0.00 | INADMISSIBLE | RECOLLECT |
| P17 | T04 | 646 | 381 | 58.98% | 58.98% | 58.98% | 58.98% | 58.98% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T05 | 646 | 358 | 55.42% | 55.42% | 55.42% | 55.42% | 55.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T06 | 645 | 375 | 58.14% | 58.14% | 58.14% | 58.14% | 58.14% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T01 | 615 | 365 | 59.35% | 59.35% | 59.35% | 59.35% | 59.35% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T02 | 615 | 372 | 60.49% | 60.49% | 60.49% | 60.49% | 60.49% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T03 | 614 | 363 | 59.12% | 59.12% | 59.12% | 59.12% | 59.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T04 | 614 | 387 | 63.03% | 63.03% | 63.03% | 63.03% | 63.03% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T05 | 614 | 362 | 58.96% | 58.96% | 58.96% | 58.96% | 58.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T06 | 614 | 378 | 61.56% | 61.56% | 61.56% | 61.56% | 61.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T01 | 690 | 408 | 59.13% | 59.13% | 59.13% | 59.13% | 59.13% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T02 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P19 | T03 | 690 | 423 | 61.30% | 61.30% | 61.30% | 61.30% | 61.30% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T04 | 690 | 446 | 64.64% | 64.64% | 64.64% | 64.64% | 64.64% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T05 | 689 | 419 | 60.81% | 60.81% | 60.81% | 60.81% | 60.81% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T06 | 689 | 434 | 62.99% | 62.99% | 62.99% | 62.99% | 62.99% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T01 | 642 | 394 | 61.37% | 61.37% | 61.37% | 61.37% | 61.37% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T02 | 642 | 421 | 65.58% | 65.58% | 65.58% | 65.58% | 65.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T03 | 641 | 411 | 64.12% | 64.12% | 64.12% | 64.12% | 64.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T04 | 641 | 438 | 68.33% | 68.33% | 68.33% | 68.33% | 68.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T05 | 641 | 397 | 61.93% | 61.93% | 61.93% | 61.93% | 61.93% | 0.00 | INADMISSIBLE | RECOLLECT |
| P20 | T06 | 641 | 409 | 63.81% | 63.81% | 63.81% | 63.81% | 63.81% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T01 | 642 | 406 | 63.24% | 63.24% | 63.24% | 63.24% | 63.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T02 | 642 | 438 | 68.22% | 68.22% | 68.22% | 68.22% | 68.22% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T03 | 642 | 424 | 66.04% | 66.04% | 66.04% | 66.04% | 66.04% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T04 | 642 | 445 | 69.31% | 69.31% | 69.31% | 69.31% | 69.31% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T05 | 642 | 418 | 65.11% | 65.11% | 65.11% | 65.11% | 65.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T06 | 642 | 425 | 66.20% | 66.20% | 66.20% | 66.20% | 66.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T01 | 668 | 455 | 68.11% | 68.11% | 68.11% | 68.11% | 68.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T02 | 667 | 484 | 72.56% | 72.56% | 72.56% | 72.56% | 72.56% | 0.00 | INADMISSIBLE | RECOLLECT |
| P22 | T03 | 667 | 460 | 68.97% | 68.97% | 68.97% | 68.97% | 68.97% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T04 | 667 | 500 | 74.96% | 74.96% | 74.96% | 74.96% | 74.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T05 | 667 | 452 | 67.77% | 67.77% | 67.77% | 67.77% | 67.77% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T06 | 667 | 473 | 70.91% | 70.91% | 70.91% | 70.91% | 70.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T01 | 695 | 486 | 69.93% | 69.93% | 69.93% | 69.93% | 69.93% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T02 | 695 | 509 | 73.24% | 73.24% | 73.24% | 73.24% | 73.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T03 | 695 | 495 | 71.22% | 71.22% | 71.22% | 71.22% | 71.22% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T04 | 694 | 518 | 74.64% | 74.64% | 74.64% | 74.64% | 74.64% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T05 | 694 | 485 | 69.88% | 69.88% | 69.88% | 69.88% | 69.88% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T06 | 694 | 506 | 72.91% | 72.91% | 72.91% | 72.91% | 72.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T01 | 601 | 437 | 72.71% | 72.71% | 72.71% | 72.71% | 72.71% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T02 | 601 | 470 | 78.20% | 78.20% | 78.20% | 78.20% | 78.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T03 | 600 | 459 | 76.50% | 76.50% | 76.50% | 76.50% | 76.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T04 | 600 | 484 | 80.67% | 80.67% | 80.67% | 80.67% | 80.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T05 | 600 | 444 | 74.00% | 74.00% | 74.00% | 74.00% | 74.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T06 | 600 | 462 | 77.00% | 77.00% | 77.00% | 77.00% | 77.00% | 0.00 | ARCHIVE_OK | ARCHIVE |

## 重采/复核范围清单

- `P02` / `T06` [INADMISSIBLE] 参与比较比例 19.53%（活动 116/594）；需复核轨迹段序号范围 [1, 925]
    - 依据：完整性标记缺失/矛盾轨迹段 26 条（池 P02 时段 T06），相关段不进入分子或分母
    - 异常段：行883689 鱼 FC020608 seg=917 标记=`9` completeness_marker_contradictory
    - 异常段：行885429 鱼 FC020605 seg=923 标记=`9` completeness_marker_contradictory
    - 异常段：行890091 鱼 FT020604 seg=904 标记=`2` completeness_marker_contradictory
    - 异常段：行899787 鱼 FC020602 seg=902 标记=`9` completeness_marker_contradictory
    - 异常段：行900823 鱼 FT020601 seg=910 标记=`2` completeness_marker_contradictory
    - 异常段：行902436 鱼 FT020607 seg=916 标记=`2` completeness_marker_contradictory
    - 异常段：行902795 鱼 FG020606 seg=906 标记=`NA` completeness_marker_missing
    - 异常段：行903760 鱼 FG020603 seg=912 标记=`NA` completeness_marker_missing
    - 异常段：行904063 鱼 FG020600 seg=918 标记=`NA` completeness_marker_missing
    - 异常段：行905284 鱼 FT020607 seg=925 标记=`2` completeness_marker_contradictory
    - 异常段：行906116 鱼 FG020603 seg=921 标记=`NA` completeness_marker_missing
    - 异常段：行906575 鱼 FG020600 seg=900 标记=`NA` completeness_marker_missing
    - 异常段：行906811 鱼 FT020601 seg=901 标记=`2` completeness_marker_contradictory
    - 异常段：行906857 鱼 FG020606 seg=915 标记=`NA` completeness_marker_missing
    - 异常段：行909040 鱼 FT020601 seg=919 标记=`2` completeness_marker_contradictory
    - 异常段：行909108 鱼 FG020606 seg=924 标记=`NA` completeness_marker_missing
    - 异常段：行909916 鱼 FT020604 seg=913 标记=`2` completeness_marker_contradictory
    - 异常段：行910639 鱼 FC020605 seg=905 标记=`9` completeness_marker_contradictory
    - 异常段：行910678 鱼 FC020608 seg=908 标记=`9` completeness_marker_contradictory
    - 异常段：行912283 鱼 FT020604 seg=922 标记=`2` completeness_marker_contradictory
    - 异常段：行913749 鱼 FC020605 seg=914 标记=`9` completeness_marker_contradictory
    - 异常段：行914365 鱼 FT020607 seg=907 标记=`2` completeness_marker_contradictory
    - 异常段：行920330 鱼 FG020603 seg=903 标记=`NA` completeness_marker_missing
    - 异常段：行922929 鱼 FG020600 seg=909 标记=`NA` completeness_marker_missing
    - 异常段：行924101 鱼 FC020602 seg=920 标记=`9` completeness_marker_contradictory
    - 异常段：行929930 鱼 FC020602 seg=911 标记=`9` completeness_marker_contradictory
- `P03` / `T02` [INADMISSIBLE] 参与比较比例 22.17%（活动 133/600）；需复核轨迹段序号范围 [1, 928]
    - 依据：完整性标记缺失/矛盾轨迹段 29 条（池 P03 时段 T02），相关段不进入分子或分母
    - 异常段：行936610 鱼 FG030206 seg=906 标记=`NA` completeness_marker_missing
    - 异常段：行937145 鱼 FC030202 seg=902 标记=`9` completeness_marker_contradictory
    - 异常段：行937793 鱼 FT030207 seg=925 标记=`2` completeness_marker_contradictory
    - 异常段：行938748 鱼 FG030200 seg=918 标记=`NA` completeness_marker_missing
    - 异常段：行942424 鱼 FG030203 seg=903 标记=`NA` completeness_marker_missing
    - 异常段：行943930 鱼 FT030207 seg=907 标记=`2` completeness_marker_contradictory
    - 异常段：行946433 鱼 FT030204 seg=904 标记=`2` completeness_marker_contradictory
    - 异常段：行949528 鱼 FG030206 seg=915 标记=`NA` completeness_marker_missing
    - 异常段：行951803 鱼 FC030208 seg=926 标记=`9` completeness_marker_contradictory
    - 异常段：行952449 鱼 FC030205 seg=914 标记=`9` completeness_marker_contradictory
    - 异常段：行956713 鱼 FT030201 seg=919 标记=`2` completeness_marker_contradictory
    - 异常段：行958631 鱼 FC030202 seg=920 标记=`9` completeness_marker_contradictory
    - 异常段：行959367 鱼 FG030203 seg=912 标记=`NA` completeness_marker_missing
    - 异常段：行959696 鱼 FC030208 seg=917 标记=`9` completeness_marker_contradictory
    - 异常段：行959861 鱼 FG030200 seg=909 标记=`NA` completeness_marker_missing
    - 异常段：行962275 鱼 FC030208 seg=908 标记=`9` completeness_marker_contradictory
    - 异常段：行965352 鱼 FG030200 seg=927 标记=`NA` completeness_marker_missing
    - 异常段：行969367 鱼 FT030207 seg=916 标记=`2` completeness_marker_contradictory
    - 异常段：行970639 鱼 FC030202 seg=911 标记=`9` completeness_marker_contradictory
    - 异常段：行970733 鱼 FC030205 seg=923 标记=`9` completeness_marker_contradictory
    - 异常段：行971464 鱼 FG030203 seg=921 标记=`NA` completeness_marker_missing
    - 异常段：行980472 鱼 FC030205 seg=905 标记=`9` completeness_marker_contradictory
    - 异常段：行981137 鱼 FT030204 seg=913 标记=`2` completeness_marker_contradictory
    - 异常段：行982291 鱼 FG030206 seg=924 标记=`NA` completeness_marker_missing
    - 异常段：行984889 鱼 FT030201 seg=901 标记=`2` completeness_marker_contradictory
    - 异常段：行985125 鱼 FT030201 seg=928 标记=`2` completeness_marker_contradictory
    - 异常段：行986673 鱼 FT030201 seg=910 标记=`2` completeness_marker_contradictory
    - 异常段：行987097 鱼 FT030204 seg=922 标记=`2` completeness_marker_contradictory
    - 异常段：行987642 鱼 FG030200 seg=900 标记=`NA` completeness_marker_missing
- `P07` / `T01` [DRIFT_REVIEW] 参与比较比例 30.21%（活动 203/672）；需复核轨迹段序号范围 [37, 12]
    - 依据：活动比例随观测时长漂移：首现池 P07，起始轨迹段序号 37，效应 3051 分
- `P07` / `T02` [DRIFT_REVIEW] 参与比较比例 33.78%（活动 227/672）；需复核轨迹段序号范围 [37, 24]
    - 依据：活动比例随观测时长漂移：首现池 P07，起始轨迹段序号 37，效应 3051 分
- `P07` / `T03` [DRIFT_REVIEW] 参与比较比例 31.85%（活动 214/672）；需复核轨迹段序号范围 [37, 36]
    - 依据：活动比例随观测时长漂移：首现池 P07，起始轨迹段序号 37，效应 3051 分
- `P07` / `T04` [DRIFT_REVIEW] 参与比较比例 60.86%（活动 409/672）；需复核轨迹段序号范围 [37, 48]
    - 依据：活动比例随观测时长漂移：首现池 P07，起始轨迹段序号 37，效应 3051 分
- `P07` / `T05` [DRIFT_REVIEW] 参与比较比例 57.59%（活动 387/672）；需复核轨迹段序号范围 [37, 60]
    - 依据：活动比例随观测时长漂移：首现池 P07，起始轨迹段序号 37，效应 3051 分
- `P07` / `T06` [DRIFT_REVIEW] 参与比较比例 60.42%（活动 406/672）；需复核轨迹段序号范围 [37, 72]
    - 依据：活动比例随观测时长漂移：首现池 P07，起始轨迹段序号 37，效应 3051 分
- `P08` / `T05` [DISPUTED_BOUNDARY] 参与比较比例 47.19%（活动 328/695）；需复核轨迹段序号范围 [1, 60]
    - 依据： canonical 比例 47.19% 贴近入档基线 45.00%（带宽 ±2.500000pp）
- `P08` / `T06` [INADMISSIBLE] 参与比较比例 47.91%（活动 333/695）；需复核轨迹段序号范围 [1, 938]
    - 依据：完整性标记缺失/矛盾轨迹段 39 条（池 P08 时段 T06），相关段不进入分子或分母
    - 异常段：行744211 鱼 FC080605 seg=932 标记=`9` completeness_marker_contradictory
    - 异常段：行748379 鱼 FC080602 seg=911 标记=`9` completeness_marker_contradictory
    - 异常段：行750364 鱼 FC080608 seg=926 标记=`9` completeness_marker_contradictory
    - 异常段：行752076 鱼 FT080604 seg=913 标记=`2` completeness_marker_contradictory
    - 异常段：行753854 鱼 FC080602 seg=920 标记=`9` completeness_marker_contradictory
    - 异常段：行755271 鱼 FT080607 seg=916 标记=`2` completeness_marker_contradictory
    - 异常段：行755287 鱼 FC080608 seg=935 标记=`9` completeness_marker_contradictory
    - 异常段：行755557 鱼 FG080603 seg=903 标记=`NA` completeness_marker_missing
    - 异常段：行760763 鱼 FC080602 seg=902 标记=`9` completeness_marker_contradictory
    - 异常段：行761082 鱼 FT080607 seg=934 标记=`2` completeness_marker_contradictory
    - 异常段：行763949 鱼 FG080600 seg=918 标记=`NA` completeness_marker_missing
    - 异常段：行764297 鱼 FG080606 seg=924 标记=`NA` completeness_marker_missing
    - 异常段：行767796 鱼 FT080601 seg=928 标记=`2` completeness_marker_contradictory
    - 异常段：行768066 鱼 FC080605 seg=923 标记=`9` completeness_marker_contradictory
    - 异常段：行769353 鱼 FC080605 seg=914 标记=`9` completeness_marker_contradictory
    - 异常段：行770863 鱼 FG080603 seg=921 标记=`NA` completeness_marker_missing
    - 异常段：行773822 鱼 FT080604 seg=904 标记=`2` completeness_marker_contradictory
    - 异常段：行774997 鱼 FG080600 seg=936 标记=`NA` completeness_marker_missing
    - 异常段：行777742 鱼 FC080608 seg=917 标记=`9` completeness_marker_contradictory
    - 异常段：行777956 鱼 FG080606 seg=933 标记=`NA` completeness_marker_missing
    - 异常段：行778544 鱼 FT080607 seg=907 标记=`2` completeness_marker_contradictory
    - 异常段：行782852 鱼 FG080606 seg=906 标记=`NA` completeness_marker_missing
    - 异常段：行783403 鱼 FG080603 seg=930 标记=`NA` completeness_marker_missing
    - 异常段：行783720 鱼 FT080604 seg=922 标记=`2` completeness_marker_contradictory
    - 异常段：行785968 鱼 FT080607 seg=925 标记=`2` completeness_marker_contradictory
    - 异常段：行787445 鱼 FG080600 seg=909 标记=`NA` completeness_marker_missing
    - 异常段：行788681 鱼 FG080600 seg=900 标记=`NA` completeness_marker_missing
    - 异常段：行789193 鱼 FT080601 seg=910 标记=`2` completeness_marker_contradictory
    - 异常段：行789750 鱼 FT080601 seg=919 标记=`2` completeness_marker_contradictory
    - 异常段：行790459 鱼 FC080602 seg=938 标记=`9` completeness_marker_contradictory
    - 异常段：行790862 鱼 FC080605 seg=905 标记=`9` completeness_marker_contradictory
    - 异常段：行791547 鱼 FG080606 seg=915 标记=`NA` completeness_marker_missing
    - 异常段：行803116 鱼 FC080602 seg=929 标记=`9` completeness_marker_contradictory
    - 异常段：行803261 鱼 FC080608 seg=908 标记=`9` completeness_marker_contradictory
    - 异常段：行804022 鱼 FT080604 seg=931 标记=`2` completeness_marker_contradictory
    - 异常段：行804205 鱼 FG080600 seg=927 标记=`NA` completeness_marker_missing
    - 异常段：行805435 鱼 FT080601 seg=901 标记=`2` completeness_marker_contradictory
    - 异常段：行806494 鱼 FG080603 seg=912 标记=`NA` completeness_marker_missing
    - 异常段：行809203 鱼 FT080601 seg=937 标记=`2` completeness_marker_contradictory
- `P09` / `T06` [DISPUTED_BOUNDARY] 参与比较比例 46.07%（活动 281/610）；需复核轨迹段序号范围 [1, 72]
    - 依据： canonical 比例 46.07% 贴近入档基线 45.00%（带宽 ±2.500000pp）
- `P11` / `T01` [INADMISSIBLE] 参与比较比例 40.63%（活动 284/699）；需复核轨迹段序号范围 [1, 927]
    - 依据：完整性标记缺失/矛盾轨迹段 28 条（池 P11 时段 T01），相关段不进入分子或分母
    - 异常段：行1113114 鱼 FT110104 seg=904 标记=`2` completeness_marker_contradictory
    - 异常段：行1114086 鱼 FG110100 seg=909 标记=`NA` completeness_marker_missing
    - 异常段：行1114195 鱼 FT110107 seg=916 标记=`2` completeness_marker_contradictory
    - 异常段：行1114497 鱼 FG110106 seg=906 标记=`NA` completeness_marker_missing
    - 异常段：行1114799 鱼 FC110102 seg=911 标记=`9` completeness_marker_contradictory
    - 异常段：行4835 鱼 FC110105 seg=905 标记=`9` completeness_marker_contradictory
    - 异常段：行6677 鱼 FG110103 seg=912 标记=`NA` completeness_marker_missing
    - 异常段：行7153 鱼 FT110107 seg=925 标记=`2` completeness_marker_contradictory
    - 异常段：行10398 鱼 FG110103 seg=903 标记=`NA` completeness_marker_missing
    - 异常段：行10410 鱼 FT110101 seg=901 标记=`2` completeness_marker_contradictory
    - 异常段：行11868 鱼 FC110108 seg=908 标记=`9` completeness_marker_contradictory
    - 异常段：行12037 鱼 FT110104 seg=922 标记=`2` completeness_marker_contradictory
    - 异常段：行13827 鱼 FT110104 seg=913 标记=`2` completeness_marker_contradictory
    - 异常段：行14282 鱼 FC110108 seg=926 标记=`9` completeness_marker_contradictory
    - 异常段：行14958 鱼 FC110102 seg=920 标记=`9` completeness_marker_contradictory
    - 异常段：行16926 鱼 FC110105 seg=923 标记=`9` completeness_marker_contradictory
    - 异常段：行18099 鱼 FT110101 seg=910 标记=`2` completeness_marker_contradictory
    - 异常段：行18595 鱼 FT110101 seg=919 标记=`2` completeness_marker_contradictory
    - 异常段：行20381 鱼 FG110100 seg=927 标记=`NA` completeness_marker_missing
    - 异常段：行21281 鱼 FG110106 seg=924 标记=`NA` completeness_marker_missing
    - 异常段：行25516 鱼 FC110108 seg=917 标记=`9` completeness_marker_contradictory
    - 异常段：行27202 鱼 FG110100 seg=900 标记=`NA` completeness_marker_missing
    - 异常段：行39004 鱼 FC110105 seg=914 标记=`9` completeness_marker_contradictory
    - 异常段：行41951 鱼 FC110102 seg=902 标记=`9` completeness_marker_contradictory
    - 异常段：行42299 鱼 FT110107 seg=907 标记=`2` completeness_marker_contradictory
    - 异常段：行42676 鱼 FG110106 seg=915 标记=`NA` completeness_marker_missing
    - 异常段：行52037 鱼 FG110100 seg=918 标记=`NA` completeness_marker_missing
    - 异常段：行53852 鱼 FG110103 seg=921 标记=`NA` completeness_marker_missing
- `P11` / `T02` [DISPUTED_BOUNDARY] 参与比较比例 43.06%（活动 301/699）；需复核轨迹段序号范围 [1, 24]
    - 依据： canonical 比例 43.06% 贴近入档基线 45.00%（带宽 ±2.500000pp）
- `P11` / `T04` [DISPUTED_BOUNDARY] 参与比较比例 43.63%（活动 305/699）；需复核轨迹段序号范围 [1, 48]
    - 依据： canonical 比例 43.63% 贴近入档基线 45.00%（带宽 ±2.500000pp）
- `P11` / `T06` [DISPUTED_BOUNDARY] 参与比较比例 43.06%（活动 301/699）；需复核轨迹段序号范围 [1, 72]
    - 依据： canonical 比例 43.06% 贴近入档基线 45.00%（带宽 ±2.500000pp）
- `P12` / `T01` [DISPUTED_BOUNDARY] 参与比较比例 43.45%（活动 305/702）；需复核轨迹段序号范围 [1, 12]
    - 依据： canonical 比例 43.45% 贴近入档基线 45.00%（带宽 ±2.500000pp）
- `P12` / `T02` [DISPUTED_BOUNDARY] 参与比较比例 45.58%（活动 320/702）；需复核轨迹段序号范围 [1, 24]
    - 依据： canonical 比例 45.58% 贴近入档基线 45.00%（带宽 ±2.500000pp）
- `P12` / `T03` [DISPUTED_BOUNDARY] 参与比较比例 44.73%（活动 314/702）；需复核轨迹段序号范围 [1, 36]
    - 依据： canonical 比例 44.73% 贴近入档基线 45.00%（带宽 ±2.500000pp）
- `P12` / `T04` [DISPUTED_BOUNDARY] 参与比较比例 46.08%（活动 323/701）；需复核轨迹段序号范围 [1, 48]
    - 依据： canonical 比例 46.08% 贴近入档基线 45.00%（带宽 ±2.500000pp）
- `P12` / `T05` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P12 时段 T05），无可用轨迹记录
- `P12` / `T06` [DISPUTED_BOUNDARY] 参与比较比例 44.79%（活动 314/701）；需复核轨迹段序号范围 [1, 72]
    - 依据： canonical 比例 44.79% 贴近入档基线 45.00%（带宽 ±2.500000pp）
- `P13` / `T01` [DISPUTED_BOUNDARY] 参与比较比例 46.25%（活动 308/666）；需复核轨迹段序号范围 [1, 12]
    - 依据： canonical 比例 46.25% 贴近入档基线 45.00%（带宽 ±2.500000pp）
- `P13` / `T03` [DISPUTED_BOUNDARY] 参与比较比例 46.70%（活动 311/666）；需复核轨迹段序号范围 [1, 36]
    - 依据： canonical 比例 46.70% 贴近入档基线 45.00%（带宽 ±2.500000pp）
- `P13` / `T05` [DISPUTED_BOUNDARY] 参与比较比例 46.32%（活动 308/665）；需复核轨迹段序号范围 [1, 60]
    - 依据： canonical 比例 46.32% 贴近入档基线 45.00%（带宽 ±2.500000pp）
- `P14` / `T04` [INADMISSIBLE] 参与比较比例 51.57%（活动 361/700）；需复核轨迹段序号范围 [1, 937]
    - 依据：完整性标记缺失/矛盾轨迹段 38 条（池 P14 时段 T04），相关段不进入分子或分母
    - 异常段：行876912 鱼 FC140402 seg=920 标记=`9` completeness_marker_contradictory
    - 异常段：行878545 鱼 FG140400 seg=927 标记=`NA` completeness_marker_missing
    - 异常段：行881238 鱼 FT140401 seg=919 标记=`2` completeness_marker_contradictory
    - 异常段：行881527 鱼 FC140405 seg=914 标记=`9` completeness_marker_contradictory
    - 异常段：行884270 鱼 FT140407 seg=916 标记=`2` completeness_marker_contradictory
    - 异常段：行884666 鱼 FT140401 seg=901 标记=`2` completeness_marker_contradictory
    - 异常段：行885768 鱼 FG140400 seg=918 标记=`NA` completeness_marker_missing
    - 异常段：行885949 鱼 FG140406 seg=924 标记=`NA` completeness_marker_missing
    - 异常段：行886032 鱼 FC140402 seg=911 标记=`9` completeness_marker_contradictory
    - 异常段：行886494 鱼 FG140403 seg=912 标记=`NA` completeness_marker_missing
    - 异常段：行886651 鱼 FG140403 seg=903 标记=`NA` completeness_marker_missing
    - 异常段：行887126 鱼 FT140407 seg=925 标记=`2` completeness_marker_contradictory
    - 异常段：行887931 鱼 FC140402 seg=902 标记=`9` completeness_marker_contradictory
    - 异常段：行888123 鱼 FT140401 seg=928 标记=`2` completeness_marker_contradictory
    - 异常段：行890003 鱼 FG140406 seg=915 标记=`NA` completeness_marker_missing
    - 异常段：行890723 鱼 FT140401 seg=937 标记=`2` completeness_marker_contradictory
    - 异常段：行891912 鱼 FT140404 seg=931 标记=`2` completeness_marker_contradictory
    - 异常段：行894411 鱼 FC140408 seg=926 标记=`9` completeness_marker_contradictory
    - 异常段：行894916 鱼 FC140408 seg=917 标记=`9` completeness_marker_contradictory
    - 异常段：行897366 鱼 FC140402 seg=929 标记=`9` completeness_marker_contradictory
    - 异常段：行898319 鱼 FG140403 seg=930 标记=`NA` completeness_marker_missing
    - 异常段：行901472 鱼 FG140400 seg=909 标记=`NA` completeness_marker_missing
    - 异常段：行901745 鱼 FT140407 seg=934 标记=`2` completeness_marker_contradictory
    - 异常段：行906804 鱼 FG140406 seg=933 标记=`NA` completeness_marker_missing
    - 异常段：行912859 鱼 FT140401 seg=910 标记=`2` completeness_marker_contradictory
    - 异常段：行913642 鱼 FG140403 seg=921 标记=`NA` completeness_marker_missing
    - 异常段：行914744 鱼 FC140405 seg=905 标记=`9` completeness_marker_contradictory
    - 异常段：行915917 鱼 FC140408 seg=908 标记=`9` completeness_marker_contradictory
    - 异常段：行916598 鱼 FG140406 seg=906 标记=`NA` completeness_marker_missing
    - 异常段：行917022 鱼 FC140408 seg=935 标记=`9` completeness_marker_contradictory
    - 异常段：行917908 鱼 FG140400 seg=936 标记=`NA` completeness_marker_missing
    - 异常段：行918240 鱼 FT140404 seg=922 标记=`2` completeness_marker_contradictory
    - 异常段：行918875 鱼 FC140405 seg=932 标记=`9` completeness_marker_contradictory
    - 异常段：行919509 鱼 FT140404 seg=913 标记=`2` completeness_marker_contradictory
    - 异常段：行921066 鱼 FT140404 seg=904 标记=`2` completeness_marker_contradictory
    - 异常段：行922555 鱼 FG140400 seg=900 标记=`NA` completeness_marker_missing
    - 异常段：行926808 鱼 FT140407 seg=907 标记=`2` completeness_marker_contradictory
    - 异常段：行931652 鱼 FC140405 seg=923 标记=`9` completeness_marker_contradictory
- `P14` / `T05` [DISPUTED_BOUNDARY] 参与比较比例 47.50%（活动 332/699）；需复核轨迹段序号范围 [1, 60]
    - 依据： canonical 比例 47.50% 贴近入档基线 45.00%（带宽 ±2.500000pp）
- `P17` / `T03` [INADMISSIBLE] 参与比较比例 55.26%（活动 357/646）；需复核轨迹段序号范围 [1, 928]
    - 依据：完整性标记缺失/矛盾轨迹段 29 条（池 P17 时段 T03），相关段不进入分子或分母
    - 异常段：行644251 鱼 FT170301 seg=901 标记=`2` completeness_marker_contradictory
    - 异常段：行646550 鱼 FG170306 seg=906 标记=`NA` completeness_marker_missing
    - 异常段：行648059 鱼 FC170302 seg=911 标记=`9` completeness_marker_contradictory
    - 异常段：行648433 鱼 FT170301 seg=919 标记=`2` completeness_marker_contradictory
    - 异常段：行648772 鱼 FG170300 seg=900 标记=`NA` completeness_marker_missing
    - 异常段：行651183 鱼 FT170304 seg=922 标记=`2` completeness_marker_contradictory
    - 异常段：行652514 鱼 FC170305 seg=914 标记=`9` completeness_marker_contradictory
    - 异常段：行654143 鱼 FG170303 seg=921 标记=`NA` completeness_marker_missing
    - 异常段：行656713 鱼 FC170308 seg=917 标记=`9` completeness_marker_contradictory
    - 异常段：行658826 鱼 FT170304 seg=913 标记=`2` completeness_marker_contradictory
    - 异常段：行659833 鱼 FC170302 seg=902 标记=`9` completeness_marker_contradictory
    - 异常段：行660427 鱼 FC170308 seg=908 标记=`9` completeness_marker_contradictory
    - 异常段：行661160 鱼 FT170307 seg=916 标记=`2` completeness_marker_contradictory
    - 异常段：行662732 鱼 FG170300 seg=918 标记=`NA` completeness_marker_missing
    - 异常段：行664982 鱼 FC170302 seg=920 标记=`9` completeness_marker_contradictory
    - 异常段：行672530 鱼 FG170300 seg=909 标记=`NA` completeness_marker_missing
    - 异常段：行673382 鱼 FT170304 seg=904 标记=`2` completeness_marker_contradictory
    - 异常段：行677921 鱼 FT170301 seg=910 标记=`2` completeness_marker_contradictory
    - 异常段：行679208 鱼 FT170307 seg=925 标记=`2` completeness_marker_contradictory
    - 异常段：行680227 鱼 FC170305 seg=923 标记=`9` completeness_marker_contradictory
    - 异常段：行685490 鱼 FG170306 seg=924 标记=`NA` completeness_marker_missing
    - 异常段：行687268 鱼 FG170306 seg=915 标记=`NA` completeness_marker_missing
    - 异常段：行693345 鱼 FC170308 seg=926 标记=`9` completeness_marker_contradictory
    - 异常段：行695771 鱼 FG170300 seg=927 标记=`NA` completeness_marker_missing
    - 异常段：行697733 鱼 FG170303 seg=912 标记=`NA` completeness_marker_missing
    - 异常段：行698061 鱼 FT170307 seg=907 标记=`2` completeness_marker_contradictory
    - 异常段：行699974 鱼 FT170301 seg=928 标记=`2` completeness_marker_contradictory
    - 异常段：行700492 鱼 FG170303 seg=903 标记=`NA` completeness_marker_missing
    - 异常段：行700993 鱼 FC170305 seg=905 标记=`9` completeness_marker_contradictory
- `P19` / `T02` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P19 时段 T02），无可用轨迹记录
- `P20` / `T05` [INADMISSIBLE] 参与比较比例 61.93%（活动 397/641）；需复核轨迹段序号范围 [1, 933]
    - 依据：完整性标记缺失/矛盾轨迹段 34 条（池 P20 时段 T05），相关段不进入分子或分母
    - 异常段：行765447 鱼 FC200505 seg=932 标记=`9` completeness_marker_contradictory
    - 异常段：行771122 鱼 FC200508 seg=917 标记=`9` completeness_marker_contradictory
    - 异常段：行772148 鱼 FC200502 seg=929 标记=`9` completeness_marker_contradictory
    - 异常段：行772679 鱼 FG200503 seg=921 标记=`NA` completeness_marker_missing
    - 异常段：行775114 鱼 FT200501 seg=919 标记=`2` completeness_marker_contradictory
    - 异常段：行777542 鱼 FC200502 seg=911 标记=`9` completeness_marker_contradictory
    - 异常段：行777922 鱼 FC200502 seg=920 标记=`9` completeness_marker_contradictory
    - 异常段：行779180 鱼 FC200505 seg=923 标记=`9` completeness_marker_contradictory
    - 异常段：行780142 鱼 FC200505 seg=914 标记=`9` completeness_marker_contradictory
    - 异常段：行780461 鱼 FG200506 seg=906 标记=`NA` completeness_marker_missing
    - 异常段：行780756 鱼 FT200501 seg=910 标记=`2` completeness_marker_contradictory
    - 异常段：行782806 鱼 FT200504 seg=913 标记=`2` completeness_marker_contradictory
    - 异常段：行786138 鱼 FG200500 seg=918 标记=`NA` completeness_marker_missing
    - 异常段：行786543 鱼 FT200501 seg=928 标记=`2` completeness_marker_contradictory
    - 异常段：行787885 鱼 FC200508 seg=908 标记=`9` completeness_marker_contradictory
    - 异常段：行789778 鱼 FG200506 seg=915 标记=`NA` completeness_marker_missing
    - 异常段：行791743 鱼 FT200501 seg=901 标记=`2` completeness_marker_contradictory
    - 异常段：行793214 鱼 FT200507 seg=916 标记=`2` completeness_marker_contradictory
    - 异常段：行794023 鱼 FG200503 seg=912 标记=`NA` completeness_marker_missing
    - 异常段：行795457 鱼 FC200505 seg=905 标记=`9` completeness_marker_contradictory
    - 异常段：行796893 鱼 FG200506 seg=924 标记=`NA` completeness_marker_missing
    - 异常段：行797313 鱼 FG200506 seg=933 标记=`NA` completeness_marker_missing
    - 异常段：行798027 鱼 FT200504 seg=931 标记=`2` completeness_marker_contradictory
    - 异常段：行798705 鱼 FG200500 seg=927 标记=`NA` completeness_marker_missing
    - 异常段：行800604 鱼 FG200500 seg=900 标记=`NA` completeness_marker_missing
    - 异常段：行800940 鱼 FG200503 seg=930 标记=`NA` completeness_marker_missing
    - 异常段：行803139 鱼 FC200502 seg=902 标记=`9` completeness_marker_contradictory
    - 异常段：行803294 鱼 FT200504 seg=904 标记=`2` completeness_marker_contradictory
    - 异常段：行803370 鱼 FT200507 seg=925 标记=`2` completeness_marker_contradictory
    - 异常段：行804533 鱼 FT200504 seg=922 标记=`2` completeness_marker_contradictory
    - 异常段：行806227 鱼 FG200500 seg=909 标记=`NA` completeness_marker_missing
    - 异常段：行808129 鱼 FG200503 seg=903 标记=`NA` completeness_marker_missing
    - 异常段：行809444 鱼 FT200507 seg=907 标记=`2` completeness_marker_contradictory
    - 异常段：行810600 鱼 FC200508 seg=926 标记=`9` completeness_marker_contradictory
- `P22` / `T02` [INADMISSIBLE] 参与比较比例 72.56%（活动 484/667）；需复核轨迹段序号范围 [1, 937]
    - 依据：完整性标记缺失/矛盾轨迹段 38 条（池 P22 时段 T02），相关段不进入分子或分母
    - 异常段：行478707 鱼 FT220207 seg=916 标记=`2` completeness_marker_contradictory
    - 异常段：行479233 鱼 FT220201 seg=901 标记=`2` completeness_marker_contradictory
    - 异常段：行480587 鱼 FG220200 seg=927 标记=`NA` completeness_marker_missing
    - 异常段：行480832 鱼 FT220204 seg=913 标记=`2` completeness_marker_contradictory
    - 异常段：行480844 鱼 FC220208 seg=935 标记=`9` completeness_marker_contradictory
    - 异常段：行484406 鱼 FG220200 seg=900 标记=`NA` completeness_marker_missing
    - 异常段：行484686 鱼 FC220208 seg=926 标记=`9` completeness_marker_contradictory
    - 异常段：行486048 鱼 FC220205 seg=914 标记=`9` completeness_marker_contradictory
    - 异常段：行487443 鱼 FG220206 seg=915 标记=`NA` completeness_marker_missing
    - 异常段：行487907 鱼 FC220205 seg=932 标记=`9` completeness_marker_contradictory
    - 异常段：行489674 鱼 FG220203 seg=903 标记=`NA` completeness_marker_missing
    - 异常段：行489705 鱼 FG220203 seg=912 标记=`NA` completeness_marker_missing
    - 异常段：行490618 鱼 FT220204 seg=931 标记=`2` completeness_marker_contradictory
    - 异常段：行491078 鱼 FT220204 seg=922 标记=`2` completeness_marker_contradictory
    - 异常段：行491407 鱼 FT220201 seg=919 标记=`2` completeness_marker_contradictory
    - 异常段：行491660 鱼 FG220206 seg=924 标记=`NA` completeness_marker_missing
    - 异常段：行493503 鱼 FC220202 seg=902 标记=`9` completeness_marker_contradictory
    - 异常段：行493921 鱼 FG220200 seg=936 标记=`NA` completeness_marker_missing
    - 异常段：行494584 鱼 FG220200 seg=918 标记=`NA` completeness_marker_missing
    - 异常段：行495528 鱼 FG220203 seg=930 标记=`NA` completeness_marker_missing
    - 异常段：行496940 鱼 FC220202 seg=929 标记=`9` completeness_marker_contradictory
    - 异常段：行498350 鱼 FC220208 seg=917 标记=`9` completeness_marker_contradictory
    - 异常段：行498400 鱼 FC220208 seg=908 标记=`9` completeness_marker_contradictory
    - 异常段：行499155 鱼 FT220207 seg=934 标记=`2` completeness_marker_contradictory
    - 异常段：行499860 鱼 FC220205 seg=923 标记=`9` completeness_marker_contradictory
    - 异常段：行500499 鱼 FT220201 seg=928 标记=`2` completeness_marker_contradictory
    - 异常段：行500877 鱼 FG220200 seg=909 标记=`NA` completeness_marker_missing
    - 异常段：行501800 鱼 FC220205 seg=905 标记=`9` completeness_marker_contradictory
    - 异常段：行501973 鱼 FT220201 seg=910 标记=`2` completeness_marker_contradictory
    - 异常段：行503683 鱼 FT220207 seg=925 标记=`2` completeness_marker_contradictory
    - 异常段：行505471 鱼 FC220202 seg=911 标记=`9` completeness_marker_contradictory
    - 异常段：行506496 鱼 FG220206 seg=906 标记=`NA` completeness_marker_missing
    - 异常段：行506627 鱼 FG220203 seg=921 标记=`NA` completeness_marker_missing
    - 异常段：行509605 鱼 FC220202 seg=920 标记=`9` completeness_marker_contradictory
    - 异常段：行510886 鱼 FT220207 seg=907 标记=`2` completeness_marker_contradictory
    - 异常段：行510902 鱼 FT220204 seg=904 标记=`2` completeness_marker_contradictory
    - 异常段：行512270 鱼 FT220201 seg=937 标记=`2` completeness_marker_contradictory
    - 异常段：行514238 鱼 FG220206 seg=933 标记=`NA` completeness_marker_missing

可入档池：P01 P04 P05 P06 P10 P15 P16 P18 P21 P23 P24 

需重采/复核池：P02 P03 P07 P08 P09 P11 P12 P13 P14 P17 P19 P20 P22 
