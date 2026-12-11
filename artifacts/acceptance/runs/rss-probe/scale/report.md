# 鱼苗短轨迹活动比例复核报告

- 台账：`/home/liang/feedback/uid42a8691e-default-1356/work/scale/ledger.txt`
- 记录行数：3296287；处理耗时：1401.18 ms；吞吐：25877597 行/秒；峰值 RSS：160.3 MiB

## 一致性底线

- 与逐池活动个体计数事实的活动数差合计：0；鱼只总数差合计：0；不一致池次：0
- 两口径最大逐池差值：0.000 个百分点（界限 1.5）
- 四种口径/处置组合的次序反转：池时段 0、池级 0（均须为 0）
- 保留的全程零活动池-鱼个体：1718；单轨迹池-鱼个体：426；分母鱼只-池次合计：91234
- 去重重复行：13059；不可采信完整性异常段：278；整段缺测时段：2；不可采信池时段占比：6.94%（上限 20%）

## 漂移归属

- 首现池：`P07`；起始轨迹段序号：109
- 检出池：P07(seg≥109,Δ=0.241) P08(seg≥145,Δ=0.107) 

## 逐池逐时段裁定

| 池 | 时段 | 鱼总数 | 活动数 | 规范比例 | fish/mask | fish/strict | pool/mask | pool/strict | 最大口径差pp | 裁定 | 处置 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| P01 | T01 | 616 | 97 | 15.75% | 15.75% | 15.75% | 15.75% | 15.75% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T02 | 669 | 88 | 13.15% | 13.15% | 13.15% | 13.15% | 13.15% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T03 | 596 | 91 | 15.27% | 15.27% | 15.27% | 15.27% | 15.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T04 | 649 | 96 | 14.79% | 14.79% | 14.79% | 14.79% | 14.79% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T05 | 702 | 92 | 13.11% | 13.11% | 13.11% | 13.11% | 13.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T06 | 629 | 88 | 13.99% | 13.99% | 13.99% | 13.99% | 13.99% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T01 | 587 | 108 | 18.40% | 18.40% | 18.40% | 18.40% | 18.40% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T02 | 640 | 116 | 18.12% | 18.12% | 18.12% | 18.12% | 18.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T03 | 693 | 113 | 16.31% | 16.31% | 16.31% | 16.31% | 16.31% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T04 | 620 | 113 | 18.23% | 18.23% | 18.23% | 18.23% | 18.23% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T05 | 673 | 121 | 17.98% | 17.98% | 17.98% | 17.98% | 17.98% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T06 | 600 | 107 | 17.83% | 17.83% | 17.83% | 17.83% | 17.83% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T01 | 684 | 124 | 18.13% | 18.13% | 18.13% | 18.13% | 18.13% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T02 | 611 | 120 | 19.64% | 19.64% | 19.64% | 19.64% | 19.64% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T03 | 664 | 135 | 20.33% | 20.33% | 20.33% | 20.33% | 20.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T04 | 591 | 124 | 20.98% | 20.98% | 20.98% | 20.98% | 20.98% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T05 | 644 | 131 | 20.34% | 20.34% | 20.34% | 20.34% | 20.34% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T06 | 697 | 132 | 18.94% | 18.94% | 18.94% | 18.94% | 18.94% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T01 | 655 | 140 | 21.37% | 21.37% | 21.37% | 21.37% | 21.37% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T02 | 582 | 130 | 22.34% | 22.34% | 22.34% | 22.34% | 22.34% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T03 | 635 | 144 | 22.68% | 22.68% | 22.68% | 22.68% | 22.68% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T04 | 688 | 145 | 21.08% | 21.08% | 21.08% | 21.08% | 21.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T05 | 615 | 143 | 23.25% | 23.25% | 23.25% | 23.25% | 23.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T06 | 668 | 151 | 22.60% | 22.60% | 22.60% | 22.60% | 22.60% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T01 | 626 | 163 | 26.04% | 26.04% | 26.04% | 26.04% | 26.04% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T02 | 679 | 166 | 24.45% | 24.45% | 24.45% | 24.45% | 24.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T03 | 606 | 157 | 25.91% | 25.91% | 25.91% | 25.91% | 25.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T04 | 659 | 167 | 25.34% | 25.34% | 25.34% | 25.34% | 25.34% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T05 | 586 | 150 | 25.60% | 25.60% | 25.60% | 25.60% | 25.60% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T06 | 639 | 160 | 25.04% | 25.04% | 25.04% | 25.04% | 25.04% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T01 | 597 | 167 | 27.97% | 27.97% | 27.97% | 27.97% | 27.97% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T02 | 650 | 184 | 28.31% | 28.31% | 28.31% | 28.31% | 28.31% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T03 | 703 | 182 | 25.89% | 25.89% | 25.89% | 25.89% | 25.89% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T04 | 630 | 179 | 28.41% | 28.41% | 28.41% | 28.41% | 28.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T05 | 683 | 195 | 28.55% | 28.55% | 28.55% | 28.55% | 28.55% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T06 | 610 | 162 | 26.56% | 26.56% | 26.56% | 26.56% | 26.56% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T01 | 694 | 192 | 27.67% | 27.67% | 27.67% | 27.67% | 27.67% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P07 | T02 | 621 | 192 | 30.92% | 30.92% | 30.92% | 30.92% | 30.92% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P07 | T03 | 674 | 197 | 29.23% | 29.23% | 29.23% | 29.23% | 29.23% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P07 | T04 | 601 | 361 | 60.07% | 60.07% | 60.07% | 60.07% | 60.07% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P07 | T05 | 654 | 377 | 57.65% | 57.65% | 57.65% | 57.65% | 57.65% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P07 | T06 | 581 | 349 | 60.07% | 60.07% | 60.07% | 60.07% | 60.07% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P08 | T01 | 665 | 220 | 33.08% | 33.08% | 33.08% | 33.08% | 33.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T02 | 592 | 197 | 33.28% | 33.28% | 33.28% | 33.28% | 33.28% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T03 | 645 | 214 | 33.18% | 33.18% | 33.18% | 33.18% | 33.18% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T04 | 698 | 213 | 30.52% | 30.52% | 30.52% | 30.52% | 30.52% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T05 | 625 | 287 | 45.92% | 45.92% | 45.92% | 45.92% | 45.92% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P08 | T06 | 678 | 302 | 44.54% | 44.54% | 44.54% | 44.54% | 44.54% | 0.00 | INADMISSIBLE | RECOLLECT |
| P09 | T01 | 636 | 227 | 35.69% | 35.69% | 35.69% | 35.69% | 35.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T02 | 689 | 223 | 32.37% | 32.37% | 32.37% | 32.37% | 32.37% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T03 | 616 | 217 | 35.23% | 35.23% | 35.23% | 35.23% | 35.23% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T04 | 669 | 235 | 35.13% | 35.13% | 35.13% | 35.13% | 35.13% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T05 | 596 | 212 | 35.57% | 35.57% | 35.57% | 35.57% | 35.57% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T06 | 649 | 227 | 34.98% | 34.98% | 34.98% | 34.98% | 34.98% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T01 | 607 | 227 | 37.40% | 37.40% | 37.40% | 37.40% | 37.40% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T02 | 660 | 247 | 37.42% | 37.42% | 37.42% | 37.42% | 37.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T03 | 587 | 227 | 38.67% | 38.67% | 38.67% | 38.67% | 38.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T04 | 640 | 238 | 37.19% | 37.19% | 37.19% | 37.19% | 37.19% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T05 | 693 | 256 | 36.94% | 36.94% | 36.94% | 36.94% | 36.94% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T06 | 620 | 229 | 36.94% | 36.94% | 36.94% | 36.94% | 36.94% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T01 | 704 | 275 | 39.06% | 39.06% | 39.06% | 39.06% | 39.06% | 0.00 | INADMISSIBLE | RECOLLECT |
| P11 | T02 | 631 | 257 | 40.73% | 40.73% | 40.73% | 40.73% | 40.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T03 | 684 | 281 | 41.08% | 41.08% | 41.08% | 41.08% | 41.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T04 | 611 | 247 | 40.43% | 40.43% | 40.43% | 40.43% | 40.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T05 | 664 | 263 | 39.61% | 39.61% | 39.61% | 39.61% | 39.61% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T06 | 591 | 241 | 40.78% | 40.78% | 40.78% | 40.78% | 40.78% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T01 | 675 | 290 | 42.96% | 42.96% | 42.96% | 42.96% | 42.96% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P12 | T02 | 602 | 254 | 42.19% | 42.19% | 42.19% | 42.19% | 42.19% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T03 | 655 | 280 | 42.75% | 42.75% | 42.75% | 42.75% | 42.75% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P12 | T04 | 582 | 248 | 42.61% | 42.61% | 42.61% | 42.61% | 42.61% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P12 | T05 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P12 | T06 | 688 | 291 | 42.30% | 42.30% | 42.30% | 42.30% | 42.30% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P13 | T01 | 646 | 289 | 44.74% | 44.74% | 44.74% | 44.74% | 44.74% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P13 | T02 | 699 | 301 | 43.06% | 43.06% | 43.06% | 43.06% | 43.06% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P13 | T03 | 626 | 275 | 43.93% | 43.93% | 43.93% | 43.93% | 43.93% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P13 | T04 | 679 | 298 | 43.89% | 43.89% | 43.89% | 43.89% | 43.89% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P13 | T05 | 606 | 280 | 46.20% | 46.20% | 46.20% | 46.20% | 46.20% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P13 | T06 | 659 | 294 | 44.61% | 44.61% | 44.61% | 44.61% | 44.61% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P14 | T01 | 617 | 288 | 46.68% | 46.68% | 46.68% | 46.68% | 46.68% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P14 | T02 | 670 | 326 | 48.66% | 48.66% | 48.66% | 48.66% | 48.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T03 | 597 | 286 | 47.91% | 47.91% | 47.91% | 47.91% | 47.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T04 | 650 | 306 | 47.08% | 47.08% | 47.08% | 47.08% | 47.08% | 0.00 | INADMISSIBLE | RECOLLECT |
| P14 | T05 | 703 | 334 | 47.51% | 47.51% | 47.51% | 47.51% | 47.51% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T06 | 630 | 303 | 48.10% | 48.10% | 48.10% | 48.10% | 48.10% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T01 | 588 | 298 | 50.68% | 50.68% | 50.68% | 50.68% | 50.68% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T02 | 641 | 318 | 49.61% | 49.61% | 49.61% | 49.61% | 49.61% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T03 | 694 | 347 | 50.00% | 50.00% | 50.00% | 50.00% | 50.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T04 | 621 | 317 | 51.05% | 51.05% | 51.05% | 51.05% | 51.05% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T05 | 674 | 333 | 49.41% | 49.41% | 49.41% | 49.41% | 49.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T06 | 601 | 304 | 50.58% | 50.58% | 50.58% | 50.58% | 50.58% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T01 | 685 | 363 | 52.99% | 52.99% | 52.99% | 52.99% | 52.99% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T02 | 612 | 322 | 52.61% | 52.61% | 52.61% | 52.61% | 52.61% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T03 | 665 | 355 | 53.38% | 53.38% | 53.38% | 53.38% | 53.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T04 | 592 | 297 | 50.17% | 50.17% | 50.17% | 50.17% | 50.17% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T05 | 645 | 342 | 53.02% | 53.02% | 53.02% | 53.02% | 53.02% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T06 | 698 | 368 | 52.72% | 52.72% | 52.72% | 52.72% | 52.72% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T01 | 656 | 363 | 55.34% | 55.34% | 55.34% | 55.34% | 55.34% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T02 | 583 | 313 | 53.69% | 53.69% | 53.69% | 53.69% | 53.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T03 | 636 | 349 | 54.87% | 54.87% | 54.87% | 54.87% | 54.87% | 0.00 | INADMISSIBLE | RECOLLECT |
| P17 | T04 | 689 | 377 | 54.72% | 54.72% | 54.72% | 54.72% | 54.72% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T05 | 616 | 335 | 54.38% | 54.38% | 54.38% | 54.38% | 54.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T06 | 669 | 367 | 54.86% | 54.86% | 54.86% | 54.86% | 54.86% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T01 | 627 | 368 | 58.69% | 58.69% | 58.69% | 58.69% | 58.69% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T02 | 680 | 384 | 56.47% | 56.47% | 56.47% | 56.47% | 56.47% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T03 | 607 | 341 | 56.18% | 56.18% | 56.18% | 56.18% | 56.18% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T04 | 660 | 382 | 57.88% | 57.88% | 57.88% | 57.88% | 57.88% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T05 | 587 | 335 | 57.07% | 57.07% | 57.07% | 57.07% | 57.07% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T06 | 640 | 373 | 58.28% | 58.28% | 58.28% | 58.28% | 58.28% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T01 | 598 | 356 | 59.53% | 59.53% | 59.53% | 59.53% | 59.53% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T02 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P19 | T03 | 704 | 417 | 59.23% | 59.23% | 59.23% | 59.23% | 59.23% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T04 | 631 | 385 | 61.01% | 61.01% | 61.01% | 61.01% | 61.01% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T05 | 684 | 411 | 60.09% | 60.09% | 60.09% | 60.09% | 60.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T06 | 611 | 352 | 57.61% | 57.61% | 57.61% | 57.61% | 57.61% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T01 | 695 | 434 | 62.45% | 62.45% | 62.45% | 62.45% | 62.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T02 | 622 | 395 | 63.50% | 63.50% | 63.50% | 63.50% | 63.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T03 | 675 | 423 | 62.67% | 62.67% | 62.67% | 62.67% | 62.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T04 | 602 | 365 | 60.63% | 60.63% | 60.63% | 60.63% | 60.63% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T05 | 655 | 412 | 62.90% | 62.90% | 62.90% | 62.90% | 62.90% | 0.00 | INADMISSIBLE | RECOLLECT |
| P20 | T06 | 582 | 360 | 61.86% | 61.86% | 61.86% | 61.86% | 61.86% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T01 | 666 | 429 | 64.41% | 64.41% | 64.41% | 64.41% | 64.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T02 | 593 | 376 | 63.41% | 63.41% | 63.41% | 63.41% | 63.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T03 | 646 | 423 | 65.48% | 65.48% | 65.48% | 65.48% | 65.48% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T04 | 699 | 454 | 64.95% | 64.95% | 64.95% | 64.95% | 64.95% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T05 | 626 | 394 | 62.94% | 62.94% | 62.94% | 62.94% | 62.94% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T06 | 679 | 437 | 64.36% | 64.36% | 64.36% | 64.36% | 64.36% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T01 | 637 | 434 | 68.13% | 68.13% | 68.13% | 68.13% | 68.13% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T02 | 690 | 473 | 68.55% | 68.55% | 68.55% | 68.55% | 68.55% | 0.00 | INADMISSIBLE | RECOLLECT |
| P22 | T03 | 617 | 400 | 64.83% | 64.83% | 64.83% | 64.83% | 64.83% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T04 | 670 | 448 | 66.87% | 66.87% | 66.87% | 66.87% | 66.87% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T05 | 597 | 395 | 66.16% | 66.16% | 66.16% | 66.16% | 66.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T06 | 650 | 435 | 66.92% | 66.92% | 66.92% | 66.92% | 66.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T01 | 608 | 409 | 67.27% | 67.27% | 67.27% | 67.27% | 67.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T02 | 661 | 458 | 69.29% | 69.29% | 69.29% | 69.29% | 69.29% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T03 | 588 | 397 | 67.52% | 67.52% | 67.52% | 67.52% | 67.52% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T04 | 641 | 435 | 67.86% | 67.86% | 67.86% | 67.86% | 67.86% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T05 | 694 | 483 | 69.60% | 69.60% | 69.60% | 69.60% | 69.60% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T06 | 621 | 418 | 67.31% | 67.31% | 67.31% | 67.31% | 67.31% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T01 | 705 | 518 | 73.48% | 73.48% | 73.48% | 73.48% | 73.48% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T02 | 632 | 451 | 71.36% | 71.36% | 71.36% | 71.36% | 71.36% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T03 | 685 | 503 | 73.43% | 73.43% | 73.43% | 73.43% | 73.43% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T04 | 612 | 439 | 71.73% | 71.73% | 71.73% | 71.73% | 71.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T05 | 665 | 479 | 72.03% | 72.03% | 72.03% | 72.03% | 72.03% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T06 | 592 | 410 | 69.26% | 69.26% | 69.26% | 69.26% | 69.26% | 0.00 | ARCHIVE_OK | ARCHIVE |

## 重采/复核范围清单

- `P02` / `T06` [INADMISSIBLE] 参与比较比例 17.83%（活动 107/600）；需复核轨迹段序号范围 [181, 929]
    - 依据：完整性标记缺失/矛盾轨迹段 30 条（池 P02 时段 T06），相关段不进入分子或分母
    - 异常段：行255961 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行256021 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行257844 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行259063 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行259961 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行260396 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行261606 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行262272 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行262620 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行263233 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行263404 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行264203 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行264745 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行264775 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行265268 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行266566 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行266744 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行267987 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行270686 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行271507 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行272097 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行272325 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行272347 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行272655 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行275148 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行275211 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行275829 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行276329 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行276517 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行277055 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；
- `P03` / `T02` [INADMISSIBLE] 参与比较比例 19.64%（活动 120/611）；需复核轨迹段序号范围 [37, 932]
    - 依据：完整性标记缺失/矛盾轨迹段 33 条（池 P03 时段 T02），相关段不进入分子或分母
    - 异常段：行302422 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行303957 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行304351 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行306097 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行306183 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行306266 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行306427 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行307064 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行307079 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行308273 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行308353 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行308870 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行310243 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行310890 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行311732 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行312396 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行312674 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行314084 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行314618 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行315375 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行315553 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行318121 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行318410 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行319093 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行319312 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行319404 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行320495 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行320566 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行321775 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行322206 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行322328 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行322384 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行323125 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；
- `P07` / `T01` [DRIFT_REVIEW] 参与比较比例 27.67%（活动 192/694）；需复核轨迹段序号范围 [109, 12]
    - 依据：活动比例随观测时长漂移：首现池 P07，起始轨迹段序号 109，效应 24.13 个百分点
- `P07` / `T02` [DRIFT_REVIEW] 参与比较比例 30.92%（活动 192/621）；需复核轨迹段序号范围 [109, 24]
    - 依据：活动比例随观测时长漂移：首现池 P07，起始轨迹段序号 109，效应 24.13 个百分点
- `P07` / `T03` [DRIFT_REVIEW] 参与比较比例 29.23%（活动 197/674）；需复核轨迹段序号范围 [109, 36]
    - 依据：活动比例随观测时长漂移：首现池 P07，起始轨迹段序号 109，效应 24.13 个百分点
- `P07` / `T04` [DRIFT_REVIEW] 参与比较比例 60.07%（活动 361/601）；需复核轨迹段序号范围 [109, 48]
    - 依据：活动比例随观测时长漂移：首现池 P07，起始轨迹段序号 109，效应 24.13 个百分点
- `P07` / `T05` [DRIFT_REVIEW] 参与比较比例 57.65%（活动 377/654）；需复核轨迹段序号范围 [109, 60]
    - 依据：活动比例随观测时长漂移：首现池 P07，起始轨迹段序号 109，效应 24.13 个百分点
- `P07` / `T06` [DRIFT_REVIEW] 参与比较比例 60.07%（活动 349/581）；需复核轨迹段序号范围 [109, 72]
    - 依据：活动比例随观测时长漂移：首现池 P07，起始轨迹段序号 109，效应 24.13 个百分点
- `P08` / `T05` [DISPUTED_BOUNDARY] 参与比较比例 45.92%（活动 287/625）；需复核轨迹段序号范围 [1, 180]
    - 依据：canonical 比例 45.92% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P08` / `T06` [INADMISSIBLE] 参与比较比例 44.54%（活动 302/678）；需复核轨迹段序号范围 [181, 935]
    - 依据：完整性标记缺失/矛盾轨迹段 36 条（池 P08 时段 T06），相关段不进入分子或分母
    - 异常段：行1089016 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行1090405 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行1090444 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行1090611 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行1091946 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行1092169 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行1092884 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行1092925 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行1094046 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行1094366 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行1094960 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行1095338 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行1095867 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行1096539 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行1097139 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行1097237 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行1097821 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行1098336 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行1098993 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行1102321 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行1102597 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行1103243 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行1104155 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行1104203 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行1105414 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行1106606 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行1106884 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行1108025 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行1108850 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行1109179 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行1109924 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行1110490 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行1110578 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行1110659 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行1110957 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行1112927 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；
- `P11` / `T01` [INADMISSIBLE] 参与比较比例 39.06%（活动 275/704）；需复核轨迹段序号范围 [1, 937]
    - 依据：完整性标记缺失/矛盾轨迹段 38 条（池 P11 时段 T01），相关段不进入分子或分母
    - 异常段：行1390216 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行1390344 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行1392397 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行1393100 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行1393255 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行1393837 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行1394380 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行1394546 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行1395159 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行1395203 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行1395260 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行1395603 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行1397167 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行1397308 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行1397659 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行1398999 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行1400248 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行1400503 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行1400620 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行1401511 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行1401547 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行1402434 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行1404682 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行1405866 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行1407275 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行1407888 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行1407924 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行1408714 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行1409189 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行1409863 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行1410624 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行1411119 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行1411293 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行1411725 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行1411801 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行1411907 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行1413772 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行1415052 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；
- `P12` / `T01` [DISPUTED_BOUNDARY] 参与比较比例 42.96%（活动 290/675）；需复核轨迹段序号范围 [1, 36]
    - 依据：canonical 比例 42.96% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P12` / `T03` [DISPUTED_BOUNDARY] 参与比较比例 42.75%（活动 280/655）；需复核轨迹段序号范围 [1, 108]
    - 依据：canonical 比例 42.75% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P12` / `T04` [DISPUTED_BOUNDARY] 参与比较比例 42.61%（活动 248/582）；需复核轨迹段序号范围 [1, 144]
    - 依据：canonical 比例 42.61% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P12` / `T05` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P12 时段 T05），无可用轨迹记录
- `P13` / `T01` [DISPUTED_BOUNDARY] 参与比较比例 44.74%（活动 289/646）；需复核轨迹段序号范围 [1, 36]
    - 依据：canonical 比例 44.74% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P13` / `T02` [DISPUTED_BOUNDARY] 参与比较比例 43.06%（活动 301/699）；需复核轨迹段序号范围 [1, 72]
    - 依据：canonical 比例 43.06% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P13` / `T03` [DISPUTED_BOUNDARY] 参与比较比例 43.93%（活动 275/626）；需复核轨迹段序号范围 [1, 108]
    - 依据：canonical 比例 43.93% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P13` / `T04` [DISPUTED_BOUNDARY] 参与比较比例 43.89%（活动 298/679）；需复核轨迹段序号范围 [1, 144]
    - 依据：canonical 比例 43.89% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P13` / `T05` [DISPUTED_BOUNDARY] 参与比较比例 46.20%（活动 280/606）；需复核轨迹段序号范围 [1, 180]
    - 依据：canonical 比例 46.20% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P13` / `T06` [DISPUTED_BOUNDARY] 参与比较比例 44.61%（活动 294/659）；需复核轨迹段序号范围 [1, 216]
    - 依据：canonical 比例 44.61% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P14` / `T01` [DISPUTED_BOUNDARY] 参与比较比例 46.68%（活动 288/617）；需复核轨迹段序号范围 [1, 36]
    - 依据：canonical 比例 46.68% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P14` / `T04` [INADMISSIBLE] 参与比较比例 47.08%（活动 306/650）；需复核轨迹段序号范围 [109, 935]
    - 依据：完整性标记缺失/矛盾轨迹段 36 条（池 P14 时段 T04），相关段不进入分子或分母
    - 异常段：行1855760 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行1856633 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行1858738 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行1858850 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行1860648 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行1860916 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行1861110 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行1861420 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行1861820 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行1862261 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行1862509 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行1863706 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行1865199 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行1865592 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行1865826 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行1865971 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行1866648 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行1866888 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行1867013 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行1867360 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行1868414 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行1869177 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行1869302 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行1869631 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行1869874 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行1870671 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行1872407 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行1875148 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行1875455 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行1876911 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行1877130 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行1877791 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行1878090 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行1878294 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行1878329 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行1878546 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；
- `P17` / `T03` [INADMISSIBLE] 参与比较比例 54.87%（活动 349/636）；需复核轨迹段序号范围 [73, 935]
    - 依据：完整性标记缺失/矛盾轨迹段 36 条（池 P17 时段 T03），相关段不进入分子或分母
    - 异常段：行2251101 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行2251515 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行2251691 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行2251949 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行2252140 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行2252238 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行2252412 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行2252566 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行2253744 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行2256000 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行2256069 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行2256177 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行2257532 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行2259035 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行2259594 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行2259995 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行2261071 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行2261919 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行2262022 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行2262259 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行2264255 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行2264975 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行2266138 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行2267259 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行2267970 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行2268783 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行2268906 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行2269072 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行2269174 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行2269377 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行2269746 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行2269751 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行2270103 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行2270709 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行2271001 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行2272524 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；
- `P19` / `T02` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P19 时段 T02），无可用轨迹记录
- `P20` / `T05` [INADMISSIBLE] 参与比较比例 62.90%（活动 412/655）；需复核轨迹段序号范围 [145, 930]
    - 依据：完整性标记缺失/矛盾轨迹段 31 条（池 P20 时段 T05），相关段不进入分子或分母
    - 异常段：行2693339 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行2693661 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行2694087 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行2695768 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行2697330 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行2697616 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行2698729 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行2699105 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行2699807 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行2700923 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行2702135 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行2702321 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行2702370 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行2703364 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行2703916 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行2703967 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行2704693 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行2705260 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行2706707 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行2706810 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行2707419 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行2707847 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行2708008 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行2708292 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行2708940 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行2711861 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行2713902 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行2714336 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行2714553 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行2715228 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行2715511 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；
- `P22` / `T02` [INADMISSIBLE] 参与比较比例 68.55%（活动 473/690）；需复核轨迹段序号范围 [37, 937]
    - 依据：完整性标记缺失/矛盾轨迹段 38 条（池 P22 时段 T02），相关段不进入分子或分母
    - 异常段：行2901571 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行2903052 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行2903343 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行2903394 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行2907390 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行2907572 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行2907611 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行2907908 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行2908049 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行2908418 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行2908519 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行2909130 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行2910072 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行2910823 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行2911129 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行2911846 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行2913127 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行2913184 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行2913465 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行2914584 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行2915249 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行2916628 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行2917506 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行2918581 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行2919524 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行2919567 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行2919640 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行2920145 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行2921175 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行2921799 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行2921936 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行2922281 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行2922404 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行2922460 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行2922562 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行2923417 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行2925180 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行2926131 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；

可入档池：P01 P04 P05 P06 P09 P10 P15 P16 P18 P21 P23 P24 

需重采/复核池：P02 P03 P07 P08 P11 P12 P13 P14 P17 P19 P20 P22 
