# 鱼苗短轨迹活动比例复核报告

- 台账：`/home/liang/feedback/uid42a8691e-default-1356/work/nodrift/ledger.txt`
- 记录行数：1108180；处理耗时：50.41 ms；吞吐：21982001 行/秒；峰值 RSS：70.1 MiB

## 一致性底线

- 与逐池活动个体计数事实的活动数差合计：0；鱼只总数差合计：0；不一致池次：0
- 两口径最大逐池差值：0.000 个百分点（界限 1.5）
- 四种口径/处置组合的次序反转：池时段 0、池级 0（均须为 0）
- 保留的全程零活动池-鱼个体：1731；单轨迹池-鱼个体：426；分母鱼只-池次合计：91234
- 去重重复行：4344；不可采信完整性异常段：278；整段缺测时段：2；不可采信池时段占比：6.94%（上限 20%）

## 漂移归属

- 未检出显著漂移（误报池次为 0）。

## 逐池逐时段裁定

| 池 | 时段 | 鱼总数 | 活动数 | 规范比例 | fish/mask | fish/strict | pool/mask | pool/strict | 最大口径差pp | 裁定 | 处置 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| P01 | T01 | 616 | 96 | 15.58% | 15.58% | 15.58% | 15.58% | 15.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T02 | 669 | 87 | 13.00% | 13.00% | 13.00% | 13.00% | 13.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T03 | 596 | 85 | 14.26% | 14.26% | 14.26% | 14.26% | 14.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T04 | 649 | 95 | 14.64% | 14.64% | 14.64% | 14.64% | 14.64% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T05 | 702 | 92 | 13.11% | 13.11% | 13.11% | 13.11% | 13.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T06 | 629 | 89 | 14.15% | 14.15% | 14.15% | 14.15% | 14.15% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T01 | 587 | 102 | 17.38% | 17.38% | 17.38% | 17.38% | 17.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T02 | 640 | 118 | 18.44% | 18.44% | 18.44% | 18.44% | 18.44% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T03 | 693 | 111 | 16.02% | 16.02% | 16.02% | 16.02% | 16.02% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T04 | 620 | 105 | 16.94% | 16.94% | 16.94% | 16.94% | 16.94% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T05 | 673 | 111 | 16.49% | 16.49% | 16.49% | 16.49% | 16.49% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T06 | 600 | 106 | 17.67% | 17.67% | 17.67% | 17.67% | 17.67% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T01 | 684 | 124 | 18.13% | 18.13% | 18.13% | 18.13% | 18.13% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T02 | 611 | 121 | 19.80% | 19.80% | 19.80% | 19.80% | 19.80% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T03 | 664 | 127 | 19.13% | 19.13% | 19.13% | 19.13% | 19.13% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T04 | 591 | 114 | 19.29% | 19.29% | 19.29% | 19.29% | 19.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T05 | 644 | 126 | 19.57% | 19.57% | 19.57% | 19.57% | 19.57% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T06 | 697 | 130 | 18.65% | 18.65% | 18.65% | 18.65% | 18.65% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T01 | 655 | 153 | 23.36% | 23.36% | 23.36% | 23.36% | 23.36% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T02 | 582 | 130 | 22.34% | 22.34% | 22.34% | 22.34% | 22.34% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T03 | 635 | 136 | 21.42% | 21.42% | 21.42% | 21.42% | 21.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T04 | 688 | 149 | 21.66% | 21.66% | 21.66% | 21.66% | 21.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T05 | 615 | 146 | 23.74% | 23.74% | 23.74% | 23.74% | 23.74% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T06 | 668 | 157 | 23.50% | 23.50% | 23.50% | 23.50% | 23.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T01 | 626 | 163 | 26.04% | 26.04% | 26.04% | 26.04% | 26.04% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T02 | 679 | 163 | 24.01% | 24.01% | 24.01% | 24.01% | 24.01% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T03 | 606 | 153 | 25.25% | 25.25% | 25.25% | 25.25% | 25.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T04 | 659 | 166 | 25.19% | 25.19% | 25.19% | 25.19% | 25.19% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T05 | 586 | 149 | 25.43% | 25.43% | 25.43% | 25.43% | 25.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T06 | 639 | 153 | 23.94% | 23.94% | 23.94% | 23.94% | 23.94% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T01 | 597 | 161 | 26.97% | 26.97% | 26.97% | 26.97% | 26.97% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T02 | 650 | 186 | 28.62% | 28.62% | 28.62% | 28.62% | 28.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T03 | 703 | 184 | 26.17% | 26.17% | 26.17% | 26.17% | 26.17% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T04 | 630 | 178 | 28.25% | 28.25% | 28.25% | 28.25% | 28.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T05 | 683 | 182 | 26.65% | 26.65% | 26.65% | 26.65% | 26.65% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T06 | 610 | 161 | 26.39% | 26.39% | 26.39% | 26.39% | 26.39% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T01 | 694 | 194 | 27.95% | 27.95% | 27.95% | 27.95% | 27.95% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T02 | 621 | 185 | 29.79% | 29.79% | 29.79% | 29.79% | 29.79% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T03 | 674 | 205 | 30.42% | 30.42% | 30.42% | 30.42% | 30.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T04 | 601 | 182 | 30.28% | 30.28% | 30.28% | 30.28% | 30.28% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T05 | 654 | 194 | 29.66% | 29.66% | 29.66% | 29.66% | 29.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T06 | 581 | 168 | 28.92% | 28.92% | 28.92% | 28.92% | 28.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T01 | 665 | 209 | 31.43% | 31.43% | 31.43% | 31.43% | 31.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T02 | 592 | 186 | 31.42% | 31.42% | 31.42% | 31.42% | 31.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T03 | 645 | 211 | 32.71% | 32.71% | 32.71% | 32.71% | 32.71% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T04 | 698 | 213 | 30.52% | 30.52% | 30.52% | 30.52% | 30.52% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T05 | 625 | 199 | 31.84% | 31.84% | 31.84% | 31.84% | 31.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T06 | 678 | 215 | 31.71% | 31.71% | 31.71% | 31.71% | 31.71% | 0.00 | INADMISSIBLE | RECOLLECT |
| P09 | T01 | 636 | 225 | 35.38% | 35.38% | 35.38% | 35.38% | 35.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T02 | 689 | 229 | 33.24% | 33.24% | 33.24% | 33.24% | 33.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T03 | 616 | 223 | 36.20% | 36.20% | 36.20% | 36.20% | 36.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T04 | 669 | 233 | 34.83% | 34.83% | 34.83% | 34.83% | 34.83% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T05 | 596 | 213 | 35.74% | 35.74% | 35.74% | 35.74% | 35.74% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T06 | 649 | 226 | 34.82% | 34.82% | 34.82% | 34.82% | 34.82% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T01 | 607 | 221 | 36.41% | 36.41% | 36.41% | 36.41% | 36.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T02 | 660 | 241 | 36.52% | 36.52% | 36.52% | 36.52% | 36.52% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T03 | 587 | 221 | 37.65% | 37.65% | 37.65% | 37.65% | 37.65% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T04 | 640 | 232 | 36.25% | 36.25% | 36.25% | 36.25% | 36.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T05 | 693 | 261 | 37.66% | 37.66% | 37.66% | 37.66% | 37.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T06 | 620 | 230 | 37.10% | 37.10% | 37.10% | 37.10% | 37.10% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T01 | 704 | 263 | 37.36% | 37.36% | 37.36% | 37.36% | 37.36% | 0.00 | INADMISSIBLE | RECOLLECT |
| P11 | T02 | 631 | 254 | 40.25% | 40.25% | 40.25% | 40.25% | 40.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T03 | 684 | 278 | 40.64% | 40.64% | 40.64% | 40.64% | 40.64% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T04 | 611 | 252 | 41.24% | 41.24% | 41.24% | 41.24% | 41.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T05 | 664 | 268 | 40.36% | 40.36% | 40.36% | 40.36% | 40.36% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T06 | 591 | 243 | 41.12% | 41.12% | 41.12% | 41.12% | 41.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T01 | 675 | 284 | 42.07% | 42.07% | 42.07% | 42.07% | 42.07% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T02 | 602 | 252 | 41.86% | 41.86% | 41.86% | 41.86% | 41.86% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T03 | 655 | 282 | 43.05% | 43.05% | 43.05% | 43.05% | 43.05% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P12 | T04 | 582 | 252 | 43.30% | 43.30% | 43.30% | 43.30% | 43.30% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P12 | T05 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P12 | T06 | 688 | 298 | 43.31% | 43.31% | 43.31% | 43.31% | 43.31% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P13 | T01 | 646 | 292 | 45.20% | 45.20% | 45.20% | 45.20% | 45.20% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P13 | T02 | 699 | 302 | 43.20% | 43.20% | 43.20% | 43.20% | 43.20% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P13 | T03 | 626 | 283 | 45.21% | 45.21% | 45.21% | 45.21% | 45.21% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P13 | T04 | 679 | 310 | 45.66% | 45.66% | 45.66% | 45.66% | 45.66% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P13 | T05 | 606 | 271 | 44.72% | 44.72% | 44.72% | 44.72% | 44.72% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P13 | T06 | 659 | 300 | 45.52% | 45.52% | 45.52% | 45.52% | 45.52% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P14 | T01 | 617 | 299 | 48.46% | 48.46% | 48.46% | 48.46% | 48.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T02 | 670 | 317 | 47.31% | 47.31% | 47.31% | 47.31% | 47.31% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P14 | T03 | 597 | 283 | 47.40% | 47.40% | 47.40% | 47.40% | 47.40% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P14 | T04 | 650 | 302 | 46.46% | 46.46% | 46.46% | 46.46% | 46.46% | 0.00 | INADMISSIBLE | RECOLLECT |
| P14 | T05 | 703 | 326 | 46.37% | 46.37% | 46.37% | 46.37% | 46.37% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P14 | T06 | 630 | 293 | 46.51% | 46.51% | 46.51% | 46.51% | 46.51% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P15 | T01 | 588 | 297 | 50.51% | 50.51% | 50.51% | 50.51% | 50.51% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T02 | 641 | 316 | 49.30% | 49.30% | 49.30% | 49.30% | 49.30% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T03 | 694 | 348 | 50.14% | 50.14% | 50.14% | 50.14% | 50.14% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T04 | 621 | 312 | 50.24% | 50.24% | 50.24% | 50.24% | 50.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T05 | 674 | 344 | 51.04% | 51.04% | 51.04% | 51.04% | 51.04% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T06 | 601 | 301 | 50.08% | 50.08% | 50.08% | 50.08% | 50.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T01 | 685 | 364 | 53.14% | 53.14% | 53.14% | 53.14% | 53.14% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T02 | 612 | 316 | 51.63% | 51.63% | 51.63% | 51.63% | 51.63% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T03 | 665 | 344 | 51.73% | 51.73% | 51.73% | 51.73% | 51.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T04 | 592 | 308 | 52.03% | 52.03% | 52.03% | 52.03% | 52.03% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T05 | 645 | 336 | 52.09% | 52.09% | 52.09% | 52.09% | 52.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T06 | 698 | 363 | 52.01% | 52.01% | 52.01% | 52.01% | 52.01% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T01 | 656 | 358 | 54.57% | 54.57% | 54.57% | 54.57% | 54.57% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T02 | 583 | 316 | 54.20% | 54.20% | 54.20% | 54.20% | 54.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T03 | 636 | 344 | 54.09% | 54.09% | 54.09% | 54.09% | 54.09% | 0.00 | INADMISSIBLE | RECOLLECT |
| P17 | T04 | 689 | 376 | 54.57% | 54.57% | 54.57% | 54.57% | 54.57% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T05 | 616 | 346 | 56.17% | 56.17% | 56.17% | 56.17% | 56.17% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T06 | 669 | 364 | 54.41% | 54.41% | 54.41% | 54.41% | 54.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T01 | 627 | 366 | 58.37% | 58.37% | 58.37% | 58.37% | 58.37% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T02 | 680 | 394 | 57.94% | 57.94% | 57.94% | 57.94% | 57.94% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T03 | 607 | 342 | 56.34% | 56.34% | 56.34% | 56.34% | 56.34% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T04 | 660 | 385 | 58.33% | 58.33% | 58.33% | 58.33% | 58.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T05 | 587 | 333 | 56.73% | 56.73% | 56.73% | 56.73% | 56.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T06 | 640 | 367 | 57.34% | 57.34% | 57.34% | 57.34% | 57.34% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T01 | 598 | 356 | 59.53% | 59.53% | 59.53% | 59.53% | 59.53% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T02 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P19 | T03 | 704 | 420 | 59.66% | 59.66% | 59.66% | 59.66% | 59.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T04 | 631 | 378 | 59.90% | 59.90% | 59.90% | 59.90% | 59.90% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T05 | 684 | 410 | 59.94% | 59.94% | 59.94% | 59.94% | 59.94% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T06 | 611 | 360 | 58.92% | 58.92% | 58.92% | 58.92% | 58.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T01 | 695 | 442 | 63.60% | 63.60% | 63.60% | 63.60% | 63.60% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T02 | 622 | 393 | 63.18% | 63.18% | 63.18% | 63.18% | 63.18% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T03 | 675 | 430 | 63.70% | 63.70% | 63.70% | 63.70% | 63.70% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T04 | 602 | 356 | 59.14% | 59.14% | 59.14% | 59.14% | 59.14% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T05 | 655 | 408 | 62.29% | 62.29% | 62.29% | 62.29% | 62.29% | 0.00 | INADMISSIBLE | RECOLLECT |
| P20 | T06 | 582 | 355 | 61.00% | 61.00% | 61.00% | 61.00% | 61.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T01 | 666 | 435 | 65.32% | 65.32% | 65.32% | 65.32% | 65.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T02 | 593 | 383 | 64.59% | 64.59% | 64.59% | 64.59% | 64.59% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T03 | 646 | 415 | 64.24% | 64.24% | 64.24% | 64.24% | 64.24% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T04 | 699 | 453 | 64.81% | 64.81% | 64.81% | 64.81% | 64.81% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T05 | 626 | 390 | 62.30% | 62.30% | 62.30% | 62.30% | 62.30% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T06 | 679 | 442 | 65.10% | 65.10% | 65.10% | 65.10% | 65.10% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T01 | 637 | 436 | 68.45% | 68.45% | 68.45% | 68.45% | 68.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T02 | 690 | 472 | 68.41% | 68.41% | 68.41% | 68.41% | 68.41% | 0.00 | INADMISSIBLE | RECOLLECT |
| P22 | T03 | 617 | 410 | 66.45% | 66.45% | 66.45% | 66.45% | 66.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T04 | 670 | 455 | 67.91% | 67.91% | 67.91% | 67.91% | 67.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T05 | 597 | 389 | 65.16% | 65.16% | 65.16% | 65.16% | 65.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T06 | 650 | 432 | 66.46% | 66.46% | 66.46% | 66.46% | 66.46% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T01 | 608 | 407 | 66.94% | 66.94% | 66.94% | 66.94% | 66.94% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T02 | 661 | 462 | 69.89% | 69.89% | 69.89% | 69.89% | 69.89% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T03 | 588 | 401 | 68.20% | 68.20% | 68.20% | 68.20% | 68.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T04 | 641 | 434 | 67.71% | 67.71% | 67.71% | 67.71% | 67.71% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T05 | 694 | 493 | 71.04% | 71.04% | 71.04% | 71.04% | 71.04% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T06 | 621 | 423 | 68.12% | 68.12% | 68.12% | 68.12% | 68.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T01 | 705 | 511 | 72.48% | 72.48% | 72.48% | 72.48% | 72.48% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T02 | 632 | 445 | 70.41% | 70.41% | 70.41% | 70.41% | 70.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T03 | 685 | 489 | 71.39% | 71.39% | 71.39% | 71.39% | 71.39% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T04 | 612 | 430 | 70.26% | 70.26% | 70.26% | 70.26% | 70.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T05 | 665 | 479 | 72.03% | 72.03% | 72.03% | 72.03% | 72.03% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T06 | 592 | 411 | 69.43% | 69.43% | 69.43% | 69.43% | 69.43% | 0.00 | ARCHIVE_OK | ARCHIVE |

## 重采/复核范围清单

- `P02` / `T06` [INADMISSIBLE] 参与比较比例 17.67%（活动 106/600）；需复核轨迹段序号范围 [61, 929]
    - 依据：完整性标记缺失/矛盾轨迹段 30 条（池 P02 时段 T06），相关段不进入分子或分母
    - 异常段：行85950 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行86403 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行86755 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行87014 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行87089 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行87095 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行87504 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行87591 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行87626 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行88249 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行89137 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行89167 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行89382 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行89404 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行89948 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行90131 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行90600 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行90683 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行90995 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行91104 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行91157 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行91384 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行91403 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行91459 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行91982 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行92122 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行92359 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行92508 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行92560 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行93181 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；
- `P03` / `T02` [INADMISSIBLE] 参与比较比例 19.80%（活动 121/611）；需复核轨迹段序号范围 [13, 932]
    - 依据：完整性标记缺失/矛盾轨迹段 33 条（池 P03 时段 T02），相关段不进入分子或分母
    - 异常段：行102016 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行102139 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行102212 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行102270 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行103434 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行103664 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行103681 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行103818 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行103846 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行104343 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行104533 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行104541 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行104672 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行105040 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行105229 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行105248 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行105358 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行105455 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行105827 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行106152 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行106335 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行106407 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行106627 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行107380 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行107571 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行107666 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行107724 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行107937 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行108029 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行108224 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行108413 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行108534 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行108859 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；
- `P08` / `T06` [INADMISSIBLE] 参与比较比例 31.71%（活动 215/678）；需复核轨迹段序号范围 [61, 935]
    - 依据：完整性标记缺失/矛盾轨迹段 36 条（池 P08 时段 T06），相关段不进入分子或分母
    - 异常段：行365997 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行366155 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行366479 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行366875 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行367004 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行367506 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行367817 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行368313 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行368414 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行368710 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行368863 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行369230 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行369280 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行369509 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行369638 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行369779 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行369878 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行370619 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行370718 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行370747 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行370904 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行371001 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行371029 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行371467 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行371548 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行371795 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行371812 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行371842 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行371991 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行372173 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行373040 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行373310 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行373453 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行373595 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行373768 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行373936 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；
- `P11` / `T01` [INADMISSIBLE] 参与比较比例 37.36%（活动 263/704）；需复核轨迹段序号范围 [1, 937]
    - 依据：完整性标记缺失/矛盾轨迹段 38 条（池 P11 时段 T01），相关段不进入分子或分母
    - 异常段：行467343 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行468037 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行468157 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行468385 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行468694 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行469241 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行469259 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行469300 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行469522 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行469542 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行469741 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行470246 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行470337 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行470383 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行470548 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行470785 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行470966 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行471097 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行471224 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行471455 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行471701 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行471925 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行472357 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行472377 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行472751 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行472752 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行472865 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行473177 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行473539 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行473565 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行473709 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行473752 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行473947 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行474252 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行474980 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行475221 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行475399 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行475464 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；
- `P12` / `T03` [DISPUTED_BOUNDARY] 参与比较比例 43.05%（活动 282/655）；需复核轨迹段序号范围 [1, 36]
    - 依据：canonical 比例 43.05% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P12` / `T04` [DISPUTED_BOUNDARY] 参与比较比例 43.30%（活动 252/582）；需复核轨迹段序号范围 [1, 48]
    - 依据：canonical 比例 43.30% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P12` / `T05` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P12 时段 T05），无可用轨迹记录
- `P12` / `T06` [DISPUTED_BOUNDARY] 参与比较比例 43.31%（活动 298/688）；需复核轨迹段序号范围 [1, 72]
    - 依据：canonical 比例 43.31% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P13` / `T01` [DISPUTED_BOUNDARY] 参与比较比例 45.20%（活动 292/646）；需复核轨迹段序号范围 [1, 12]
    - 依据：canonical 比例 45.20% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P13` / `T02` [DISPUTED_BOUNDARY] 参与比较比例 43.20%（活动 302/699）；需复核轨迹段序号范围 [1, 24]
    - 依据：canonical 比例 43.20% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P13` / `T03` [DISPUTED_BOUNDARY] 参与比较比例 45.21%（活动 283/626）；需复核轨迹段序号范围 [1, 36]
    - 依据：canonical 比例 45.21% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P13` / `T04` [DISPUTED_BOUNDARY] 参与比较比例 45.66%（活动 310/679）；需复核轨迹段序号范围 [1, 48]
    - 依据：canonical 比例 45.66% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P13` / `T05` [DISPUTED_BOUNDARY] 参与比较比例 44.72%（活动 271/606）；需复核轨迹段序号范围 [1, 60]
    - 依据：canonical 比例 44.72% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P13` / `T06` [DISPUTED_BOUNDARY] 参与比较比例 45.52%（活动 300/659）；需复核轨迹段序号范围 [1, 72]
    - 依据：canonical 比例 45.52% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P14` / `T02` [DISPUTED_BOUNDARY] 参与比较比例 47.31%（活动 317/670）；需复核轨迹段序号范围 [1, 24]
    - 依据：canonical 比例 47.31% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P14` / `T03` [DISPUTED_BOUNDARY] 参与比较比例 47.40%（活动 283/597）；需复核轨迹段序号范围 [1, 36]
    - 依据：canonical 比例 47.40% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P14` / `T04` [INADMISSIBLE] 参与比较比例 46.46%（活动 302/650）；需复核轨迹段序号范围 [37, 935]
    - 依据：完整性标记缺失/矛盾轨迹段 36 条（池 P14 时段 T04），相关段不进入分子或分母
    - 异常段：行623986 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行624163 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行624267 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行624467 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行624585 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行624882 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行625414 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行625791 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行625956 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行626040 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行626507 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行626520 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行626660 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行626894 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行627049 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行627139 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行627246 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行627334 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行627468 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行627555 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行627578 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行627817 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行627843 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行628068 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行628095 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行629243 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行629353 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行629433 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行630178 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行630290 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行630504 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行630542 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行630880 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行630939 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行631357 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行631396 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；
- `P14` / `T05` [DISPUTED_BOUNDARY] 参与比较比例 46.37%（活动 326/703）；需复核轨迹段序号范围 [1, 60]
    - 依据：canonical 比例 46.37% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P14` / `T06` [DISPUTED_BOUNDARY] 参与比较比例 46.51%（活动 293/630）；需复核轨迹段序号范围 [1, 72]
    - 依据：canonical 比例 46.51% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P17` / `T03` [INADMISSIBLE] 参与比较比例 54.09%（活动 344/636）；需复核轨迹段序号范围 [25, 935]
    - 依据：完整性标记缺失/矛盾轨迹段 36 条（池 P17 时段 T03），相关段不进入分子或分母
    - 异常段：行756890 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行756978 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行757010 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行757110 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行757679 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行758299 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行758563 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行758626 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行758678 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行758821 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行758995 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行759124 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行759198 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行759493 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行759962 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行760114 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行760282 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行760322 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行760416 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行760418 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行760673 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行760734 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行760766 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行760849 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行761651 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行761804 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行762081 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行762493 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行763043 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行763296 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行763698 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行763754 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行763830 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行763880 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行763970 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行764136 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；
- `P19` / `T02` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P19 时段 T02），无可用轨迹记录
- `P20` / `T05` [INADMISSIBLE] 参与比较比例 62.29%（活动 408/655）；需复核轨迹段序号范围 [49, 930]
    - 依据：完整性标记缺失/矛盾轨迹段 31 条（池 P20 时段 T05），相关段不进入分子或分母
    - 异常段：行905343 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行906284 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行907764 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行907814 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行908071 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行908082 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行908265 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行908284 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行908617 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行909015 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行909539 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行909573 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行909626 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行909743 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行909877 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行909948 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行909960 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行910117 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行910280 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行910467 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行910475 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行910632 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行910654 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行910937 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行910978 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行911006 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行911598 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行911785 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行912217 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行912436 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行912907 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；
- `P22` / `T02` [INADMISSIBLE] 参与比较比例 68.41%（活动 472/690）；需复核轨迹段序号范围 [13, 937]
    - 依据：完整性标记缺失/矛盾轨迹段 38 条（池 P22 时段 T02），相关段不进入分子或分母
    - 异常段：行975834 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行976128 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行976256 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行976738 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行976912 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行976979 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行977027 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行977043 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行977079 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行977158 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行977510 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行978018 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行978628 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行978750 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行978915 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行979438 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行979459 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行979640 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行980460 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行980881 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行981210 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行981407 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行981438 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行981460 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行981614 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行981714 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行981820 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行981944 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行982029 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行982105 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行982423 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行982515 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行982825 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行982881 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行983212 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行983598 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行983639 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行983847 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；

可入档池：P01 P04 P05 P06 P07 P09 P10 P15 P16 P18 P21 P23 P24 

需重采/复核池：P02 P03 P08 P11 P12 P13 P14 P17 P19 P20 P22 
