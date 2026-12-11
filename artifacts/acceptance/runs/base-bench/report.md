# 鱼苗短轨迹活动比例复核报告

- 台账：`/home/liang/feedback/uid42a8691e-default-1356/work/base/ledger.txt`
- 记录行数：1108180；处理耗时：1913.67 ms；吞吐：17951692 行/秒；峰值 RSS：92.6 MiB

## 一致性底线

- 与逐池活动个体计数事实的活动数差合计：0；鱼只总数差合计：0；不一致池次：0
- 两口径最大逐池差值：0.000 个百分点（界限 1.5）
- 四种口径/处置组合的次序反转：池时段 0、池级 0（均须为 0）
- 保留的全程零活动池-鱼个体：1721；单轨迹池-鱼个体：426；分母鱼只-池次合计：91234
- 去重重复行：4344；不可采信完整性异常段：278；整段缺测时段：2；不可采信池时段占比：6.94%（上限 20%）

## 漂移归属

- 首现池：`P07`；起始轨迹段序号：37
- 检出池：P07(seg≥37,Δ=0.244) P08(seg≥49,Δ=0.105) 

## 逐池逐时段裁定

| 池 | 时段 | 鱼总数 | 活动数 | 规范比例 | fish/mask | fish/strict | pool/mask | pool/strict | 最大口径差pp | 裁定 | 处置 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| P01 | T01 | 616 | 95 | 15.42% | 15.42% | 15.42% | 15.42% | 15.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T02 | 669 | 97 | 14.50% | 14.50% | 14.50% | 14.50% | 14.50% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T03 | 596 | 90 | 15.10% | 15.10% | 15.10% | 15.10% | 15.10% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T04 | 649 | 100 | 15.41% | 15.41% | 15.41% | 15.41% | 15.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T05 | 702 | 90 | 12.82% | 12.82% | 12.82% | 12.82% | 12.82% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P01 | T06 | 629 | 93 | 14.79% | 14.79% | 14.79% | 14.79% | 14.79% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T01 | 587 | 110 | 18.74% | 18.74% | 18.74% | 18.74% | 18.74% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T02 | 640 | 107 | 16.72% | 16.72% | 16.72% | 16.72% | 16.72% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T03 | 693 | 106 | 15.30% | 15.30% | 15.30% | 15.30% | 15.30% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T04 | 620 | 106 | 17.10% | 17.10% | 17.10% | 17.10% | 17.10% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T05 | 673 | 117 | 17.38% | 17.38% | 17.38% | 17.38% | 17.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P02 | T06 | 600 | 106 | 17.67% | 17.67% | 17.67% | 17.67% | 17.67% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T01 | 684 | 125 | 18.27% | 18.27% | 18.27% | 18.27% | 18.27% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T02 | 611 | 128 | 20.95% | 20.95% | 20.95% | 20.95% | 20.95% | 0.00 | INADMISSIBLE | RECOLLECT |
| P03 | T03 | 664 | 127 | 19.13% | 19.13% | 19.13% | 19.13% | 19.13% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T04 | 591 | 118 | 19.97% | 19.97% | 19.97% | 19.97% | 19.97% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T05 | 644 | 127 | 19.72% | 19.72% | 19.72% | 19.72% | 19.72% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P03 | T06 | 697 | 134 | 19.23% | 19.23% | 19.23% | 19.23% | 19.23% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T01 | 655 | 142 | 21.68% | 21.68% | 21.68% | 21.68% | 21.68% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T02 | 582 | 127 | 21.82% | 21.82% | 21.82% | 21.82% | 21.82% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T03 | 635 | 136 | 21.42% | 21.42% | 21.42% | 21.42% | 21.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T04 | 688 | 152 | 22.09% | 22.09% | 22.09% | 22.09% | 22.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T05 | 615 | 136 | 22.11% | 22.11% | 22.11% | 22.11% | 22.11% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P04 | T06 | 668 | 152 | 22.75% | 22.75% | 22.75% | 22.75% | 22.75% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T01 | 626 | 149 | 23.80% | 23.80% | 23.80% | 23.80% | 23.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T02 | 679 | 169 | 24.89% | 24.89% | 24.89% | 24.89% | 24.89% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T03 | 606 | 153 | 25.25% | 25.25% | 25.25% | 25.25% | 25.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T04 | 659 | 159 | 24.13% | 24.13% | 24.13% | 24.13% | 24.13% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T05 | 586 | 152 | 25.94% | 25.94% | 25.94% | 25.94% | 25.94% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P05 | T06 | 639 | 156 | 24.41% | 24.41% | 24.41% | 24.41% | 24.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T01 | 597 | 161 | 26.97% | 26.97% | 26.97% | 26.97% | 26.97% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T02 | 650 | 186 | 28.62% | 28.62% | 28.62% | 28.62% | 28.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T03 | 703 | 183 | 26.03% | 26.03% | 26.03% | 26.03% | 26.03% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T04 | 630 | 174 | 27.62% | 27.62% | 27.62% | 27.62% | 27.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T05 | 683 | 190 | 27.82% | 27.82% | 27.82% | 27.82% | 27.82% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P06 | T06 | 610 | 173 | 28.36% | 28.36% | 28.36% | 28.36% | 28.36% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P07 | T01 | 694 | 194 | 27.95% | 27.95% | 27.95% | 27.95% | 27.95% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P07 | T02 | 621 | 193 | 31.08% | 31.08% | 31.08% | 31.08% | 31.08% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P07 | T03 | 674 | 204 | 30.27% | 30.27% | 30.27% | 30.27% | 30.27% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P07 | T04 | 601 | 356 | 59.23% | 59.23% | 59.23% | 59.23% | 59.23% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P07 | T05 | 654 | 385 | 58.87% | 58.87% | 58.87% | 58.87% | 58.87% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P07 | T06 | 581 | 342 | 58.86% | 58.86% | 58.86% | 58.86% | 58.86% | 0.00 | DRIFT_REVIEW | REVIEW_SEGMENTS |
| P08 | T01 | 665 | 213 | 32.03% | 32.03% | 32.03% | 32.03% | 32.03% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T02 | 592 | 190 | 32.09% | 32.09% | 32.09% | 32.09% | 32.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T03 | 645 | 211 | 32.71% | 32.71% | 32.71% | 32.71% | 32.71% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T04 | 698 | 211 | 30.23% | 30.23% | 30.23% | 30.23% | 30.23% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P08 | T05 | 625 | 278 | 44.48% | 44.48% | 44.48% | 44.48% | 44.48% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P08 | T06 | 678 | 299 | 44.10% | 44.10% | 44.10% | 44.10% | 44.10% | 0.00 | INADMISSIBLE | RECOLLECT |
| P09 | T01 | 636 | 220 | 34.59% | 34.59% | 34.59% | 34.59% | 34.59% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T02 | 689 | 225 | 32.66% | 32.66% | 32.66% | 32.66% | 32.66% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T03 | 616 | 216 | 35.06% | 35.06% | 35.06% | 35.06% | 35.06% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T04 | 669 | 226 | 33.78% | 33.78% | 33.78% | 33.78% | 33.78% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T05 | 596 | 204 | 34.23% | 34.23% | 34.23% | 34.23% | 34.23% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P09 | T06 | 649 | 224 | 34.51% | 34.51% | 34.51% | 34.51% | 34.51% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T01 | 607 | 222 | 36.57% | 36.57% | 36.57% | 36.57% | 36.57% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T02 | 660 | 243 | 36.82% | 36.82% | 36.82% | 36.82% | 36.82% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T03 | 587 | 227 | 38.67% | 38.67% | 38.67% | 38.67% | 38.67% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T04 | 640 | 244 | 38.12% | 38.12% | 38.12% | 38.12% | 38.12% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T05 | 693 | 262 | 37.81% | 37.81% | 37.81% | 37.81% | 37.81% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P10 | T06 | 620 | 229 | 36.94% | 36.94% | 36.94% | 36.94% | 36.94% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T01 | 704 | 261 | 37.07% | 37.07% | 37.07% | 37.07% | 37.07% | 0.00 | INADMISSIBLE | RECOLLECT |
| P11 | T02 | 631 | 257 | 40.73% | 40.73% | 40.73% | 40.73% | 40.73% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T03 | 684 | 269 | 39.33% | 39.33% | 39.33% | 39.33% | 39.33% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T04 | 611 | 245 | 40.10% | 40.10% | 40.10% | 40.10% | 40.10% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T05 | 664 | 265 | 39.91% | 39.91% | 39.91% | 39.91% | 39.91% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P11 | T06 | 591 | 233 | 39.42% | 39.42% | 39.42% | 39.42% | 39.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T01 | 675 | 283 | 41.93% | 41.93% | 41.93% | 41.93% | 41.93% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T02 | 602 | 256 | 42.52% | 42.52% | 42.52% | 42.52% | 42.52% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P12 | T03 | 655 | 276 | 42.14% | 42.14% | 42.14% | 42.14% | 42.14% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P12 | T04 | 582 | 251 | 43.13% | 43.13% | 43.13% | 43.13% | 43.13% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P12 | T05 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P12 | T06 | 688 | 298 | 43.31% | 43.31% | 43.31% | 43.31% | 43.31% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P13 | T01 | 646 | 286 | 44.27% | 44.27% | 44.27% | 44.27% | 44.27% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P13 | T02 | 699 | 310 | 44.35% | 44.35% | 44.35% | 44.35% | 44.35% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P13 | T03 | 626 | 280 | 44.73% | 44.73% | 44.73% | 44.73% | 44.73% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P13 | T04 | 679 | 305 | 44.92% | 44.92% | 44.92% | 44.92% | 44.92% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P13 | T05 | 606 | 270 | 44.55% | 44.55% | 44.55% | 44.55% | 44.55% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P13 | T06 | 659 | 299 | 45.37% | 45.37% | 45.37% | 45.37% | 45.37% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P14 | T01 | 617 | 294 | 47.65% | 47.65% | 47.65% | 47.65% | 47.65% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T02 | 670 | 314 | 46.87% | 46.87% | 46.87% | 46.87% | 46.87% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P14 | T03 | 597 | 285 | 47.74% | 47.74% | 47.74% | 47.74% | 47.74% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P14 | T04 | 650 | 307 | 47.23% | 47.23% | 47.23% | 47.23% | 47.23% | 0.00 | INADMISSIBLE | RECOLLECT |
| P14 | T05 | 703 | 332 | 47.23% | 47.23% | 47.23% | 47.23% | 47.23% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P14 | T06 | 630 | 292 | 46.35% | 46.35% | 46.35% | 46.35% | 46.35% | 0.00 | DISPUTED_BOUNDARY | REVIEW_SEGMENTS |
| P15 | T01 | 588 | 290 | 49.32% | 49.32% | 49.32% | 49.32% | 49.32% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T02 | 641 | 316 | 49.30% | 49.30% | 49.30% | 49.30% | 49.30% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T03 | 694 | 346 | 49.86% | 49.86% | 49.86% | 49.86% | 49.86% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T04 | 621 | 309 | 49.76% | 49.76% | 49.76% | 49.76% | 49.76% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T05 | 674 | 333 | 49.41% | 49.41% | 49.41% | 49.41% | 49.41% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P15 | T06 | 601 | 299 | 49.75% | 49.75% | 49.75% | 49.75% | 49.75% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T01 | 685 | 352 | 51.39% | 51.39% | 51.39% | 51.39% | 51.39% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T02 | 612 | 328 | 53.59% | 53.59% | 53.59% | 53.59% | 53.59% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T03 | 665 | 352 | 52.93% | 52.93% | 52.93% | 52.93% | 52.93% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T04 | 592 | 308 | 52.03% | 52.03% | 52.03% | 52.03% | 52.03% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T05 | 645 | 337 | 52.25% | 52.25% | 52.25% | 52.25% | 52.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P16 | T06 | 698 | 364 | 52.15% | 52.15% | 52.15% | 52.15% | 52.15% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T01 | 656 | 361 | 55.03% | 55.03% | 55.03% | 55.03% | 55.03% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T02 | 583 | 317 | 54.37% | 54.37% | 54.37% | 54.37% | 54.37% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T03 | 636 | 350 | 55.03% | 55.03% | 55.03% | 55.03% | 55.03% | 0.00 | INADMISSIBLE | RECOLLECT |
| P17 | T04 | 689 | 378 | 54.86% | 54.86% | 54.86% | 54.86% | 54.86% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T05 | 616 | 344 | 55.84% | 55.84% | 55.84% | 55.84% | 55.84% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P17 | T06 | 669 | 366 | 54.71% | 54.71% | 54.71% | 54.71% | 54.71% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T01 | 627 | 359 | 57.26% | 57.26% | 57.26% | 57.26% | 57.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T02 | 680 | 385 | 56.62% | 56.62% | 56.62% | 56.62% | 56.62% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T03 | 607 | 338 | 55.68% | 55.68% | 55.68% | 55.68% | 55.68% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T04 | 660 | 373 | 56.52% | 56.52% | 56.52% | 56.52% | 56.52% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T05 | 587 | 322 | 54.86% | 54.86% | 54.86% | 54.86% | 54.86% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P18 | T06 | 640 | 363 | 56.72% | 56.72% | 56.72% | 56.72% | 56.72% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T01 | 598 | 344 | 57.53% | 57.53% | 57.53% | 57.53% | 57.53% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T02 | 0 | 0 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00 | INADMISSIBLE | RECOLLECT |
| P19 | T03 | 704 | 428 | 60.80% | 60.80% | 60.80% | 60.80% | 60.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T04 | 631 | 376 | 59.59% | 59.59% | 59.59% | 59.59% | 59.59% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T05 | 684 | 413 | 60.38% | 60.38% | 60.38% | 60.38% | 60.38% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P19 | T06 | 611 | 360 | 58.92% | 58.92% | 58.92% | 58.92% | 58.92% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T01 | 695 | 441 | 63.45% | 63.45% | 63.45% | 63.45% | 63.45% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T02 | 622 | 393 | 63.18% | 63.18% | 63.18% | 63.18% | 63.18% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T03 | 675 | 427 | 63.26% | 63.26% | 63.26% | 63.26% | 63.26% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T04 | 602 | 366 | 60.80% | 60.80% | 60.80% | 60.80% | 60.80% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P20 | T05 | 655 | 413 | 63.05% | 63.05% | 63.05% | 63.05% | 63.05% | 0.00 | INADMISSIBLE | RECOLLECT |
| P20 | T06 | 582 | 350 | 60.14% | 60.14% | 60.14% | 60.14% | 60.14% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T01 | 666 | 426 | 63.96% | 63.96% | 63.96% | 63.96% | 63.96% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T02 | 593 | 370 | 62.39% | 62.39% | 62.39% | 62.39% | 62.39% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T03 | 646 | 425 | 65.79% | 65.79% | 65.79% | 65.79% | 65.79% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T04 | 699 | 461 | 65.95% | 65.95% | 65.95% | 65.95% | 65.95% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T05 | 626 | 400 | 63.90% | 63.90% | 63.90% | 63.90% | 63.90% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P21 | T06 | 679 | 441 | 64.95% | 64.95% | 64.95% | 64.95% | 64.95% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T01 | 637 | 422 | 66.25% | 66.25% | 66.25% | 66.25% | 66.25% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T02 | 690 | 469 | 67.97% | 67.97% | 67.97% | 67.97% | 67.97% | 0.00 | INADMISSIBLE | RECOLLECT |
| P22 | T03 | 617 | 405 | 65.64% | 65.64% | 65.64% | 65.64% | 65.64% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T04 | 670 | 445 | 66.42% | 66.42% | 66.42% | 66.42% | 66.42% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T05 | 597 | 395 | 66.16% | 66.16% | 66.16% | 66.16% | 66.16% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P22 | T06 | 650 | 429 | 66.00% | 66.00% | 66.00% | 66.00% | 66.00% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T01 | 608 | 406 | 66.78% | 66.78% | 66.78% | 66.78% | 66.78% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T02 | 661 | 456 | 68.99% | 68.99% | 68.99% | 68.99% | 68.99% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T03 | 588 | 405 | 68.88% | 68.88% | 68.88% | 68.88% | 68.88% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T04 | 641 | 435 | 67.86% | 67.86% | 67.86% | 67.86% | 67.86% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T05 | 694 | 490 | 70.61% | 70.61% | 70.61% | 70.61% | 70.61% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P23 | T06 | 621 | 429 | 69.08% | 69.08% | 69.08% | 69.08% | 69.08% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T01 | 705 | 509 | 72.20% | 72.20% | 72.20% | 72.20% | 72.20% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T02 | 632 | 443 | 70.09% | 70.09% | 70.09% | 70.09% | 70.09% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T03 | 685 | 490 | 71.53% | 71.53% | 71.53% | 71.53% | 71.53% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T04 | 612 | 432 | 70.59% | 70.59% | 70.59% | 70.59% | 70.59% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T05 | 665 | 480 | 72.18% | 72.18% | 72.18% | 72.18% | 72.18% | 0.00 | ARCHIVE_OK | ARCHIVE |
| P24 | T06 | 592 | 412 | 69.59% | 69.59% | 69.59% | 69.59% | 69.59% | 0.00 | ARCHIVE_OK | ARCHIVE |

## 重采/复核范围清单

- `P02` / `T06` [INADMISSIBLE] 参与比较比例 17.67%（活动 106/600）；需复核轨迹段序号范围 [61, 929]
    - 依据：完整性标记缺失/矛盾轨迹段 30 条（池 P02 时段 T06），相关段不进入分子或分母
    - 异常段：行86212 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行86327 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行86358 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行86486 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行86579 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行86596 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行86676 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行87308 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行87650 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行87998 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行88143 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行88316 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行88545 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行88591 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行89048 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行89297 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行89468 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行89936 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行90269 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行90349 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行90422 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行90832 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行91063 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行91414 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行91580 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行91747 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行92471 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行92628 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行92748 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行93119 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；
- `P03` / `T02` [INADMISSIBLE] 参与比较比例 20.95%（活动 128/611）；需复核轨迹段序号范围 [13, 932]
    - 依据：完整性标记缺失/矛盾轨迹段 33 条（池 P03 时段 T02），相关段不进入分子或分母
    - 异常段：行102026 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行102031 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行102145 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行102157 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行102257 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行102722 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行103294 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行103444 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行103657 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行103802 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行103872 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行103874 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行104069 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行104194 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行104248 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行104450 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行104559 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行104566 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行104688 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行104887 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行105051 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行105069 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行105337 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行105669 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行106351 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行107205 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行107778 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行107814 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行108387 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行108529 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行108542 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行108754 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行108909 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；
- `P07` / `T01` [DRIFT_REVIEW] 参与比较比例 27.95%（活动 194/694）；需复核轨迹段序号范围 [37, 12]
    - 依据：活动比例随观测时长漂移：首现池 P07，起始轨迹段序号 37，效应 24.37 个百分点
- `P07` / `T02` [DRIFT_REVIEW] 参与比较比例 31.08%（活动 193/621）；需复核轨迹段序号范围 [37, 24]
    - 依据：活动比例随观测时长漂移：首现池 P07，起始轨迹段序号 37，效应 24.37 个百分点
- `P07` / `T03` [DRIFT_REVIEW] 参与比较比例 30.27%（活动 204/674）；需复核轨迹段序号范围 [37, 36]
    - 依据：活动比例随观测时长漂移：首现池 P07，起始轨迹段序号 37，效应 24.37 个百分点
- `P07` / `T04` [DRIFT_REVIEW] 参与比较比例 59.23%（活动 356/601）；需复核轨迹段序号范围 [37, 48]
    - 依据：活动比例随观测时长漂移：首现池 P07，起始轨迹段序号 37，效应 24.37 个百分点
- `P07` / `T05` [DRIFT_REVIEW] 参与比较比例 58.87%（活动 385/654）；需复核轨迹段序号范围 [37, 60]
    - 依据：活动比例随观测时长漂移：首现池 P07，起始轨迹段序号 37，效应 24.37 个百分点
- `P07` / `T06` [DRIFT_REVIEW] 参与比较比例 58.86%（活动 342/581）；需复核轨迹段序号范围 [37, 72]
    - 依据：活动比例随观测时长漂移：首现池 P07，起始轨迹段序号 37，效应 24.37 个百分点
- `P08` / `T05` [DISPUTED_BOUNDARY] 参与比较比例 44.48%（活动 278/625）；需复核轨迹段序号范围 [1, 60]
    - 依据：canonical 比例 44.48% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P08` / `T06` [INADMISSIBLE] 参与比较比例 44.10%（活动 299/678）；需复核轨迹段序号范围 [61, 935]
    - 依据：完整性标记缺失/矛盾轨迹段 36 条（池 P08 时段 T06），相关段不进入分子或分母
    - 异常段：行366377 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行366593 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行366646 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行367421 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行367859 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行367980 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行368131 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行368889 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行368960 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行369420 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行369526 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行369622 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行369628 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行369637 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行369727 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行369849 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行370308 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行370541 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行370610 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行370769 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行371016 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行371203 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行371346 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行371394 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行371474 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行371917 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行372453 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行372850 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行372900 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行373064 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行373151 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行373302 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行373878 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行374012 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行374096 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行374146 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；
- `P11` / `T01` [INADMISSIBLE] 参与比较比例 37.07%（活动 261/704）；需复核轨迹段序号范围 [1, 937]
    - 依据：完整性标记缺失/矛盾轨迹段 38 条（池 P11 时段 T01），相关段不进入分子或分母
    - 异常段：行467237 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行467519 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行467768 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行467824 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行467940 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行467985 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行468751 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行468830 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行468852 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行468873 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行468953 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行469077 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行469243 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行469350 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行469806 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行470316 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行470538 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行470914 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行470968 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行471038 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行471070 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行471085 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行471384 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行471417 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行472011 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行472098 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行472110 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行472211 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行472387 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行472522 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行472627 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行472659 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行473487 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行473897 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行474222 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行474918 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行475063 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行475364 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；
- `P12` / `T02` [DISPUTED_BOUNDARY] 参与比较比例 42.52%（活动 256/602）；需复核轨迹段序号范围 [1, 24]
    - 依据：canonical 比例 42.52% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P12` / `T04` [DISPUTED_BOUNDARY] 参与比较比例 43.13%（活动 251/582）；需复核轨迹段序号范围 [1, 48]
    - 依据：canonical 比例 43.13% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P12` / `T05` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P12 时段 T05），无可用轨迹记录
- `P12` / `T06` [DISPUTED_BOUNDARY] 参与比较比例 43.31%（活动 298/688）；需复核轨迹段序号范围 [1, 72]
    - 依据：canonical 比例 43.31% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P13` / `T01` [DISPUTED_BOUNDARY] 参与比较比例 44.27%（活动 286/646）；需复核轨迹段序号范围 [1, 12]
    - 依据：canonical 比例 44.27% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P13` / `T02` [DISPUTED_BOUNDARY] 参与比较比例 44.35%（活动 310/699）；需复核轨迹段序号范围 [1, 24]
    - 依据：canonical 比例 44.35% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P13` / `T03` [DISPUTED_BOUNDARY] 参与比较比例 44.73%（活动 280/626）；需复核轨迹段序号范围 [1, 36]
    - 依据：canonical 比例 44.73% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P13` / `T04` [DISPUTED_BOUNDARY] 参与比较比例 44.92%（活动 305/679）；需复核轨迹段序号范围 [1, 48]
    - 依据：canonical 比例 44.92% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P13` / `T05` [DISPUTED_BOUNDARY] 参与比较比例 44.55%（活动 270/606）；需复核轨迹段序号范围 [1, 60]
    - 依据：canonical 比例 44.55% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P13` / `T06` [DISPUTED_BOUNDARY] 参与比较比例 45.37%（活动 299/659）；需复核轨迹段序号范围 [1, 72]
    - 依据：canonical 比例 45.37% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P14` / `T02` [DISPUTED_BOUNDARY] 参与比较比例 46.87%（活动 314/670）；需复核轨迹段序号范围 [1, 24]
    - 依据：canonical 比例 46.87% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P14` / `T04` [INADMISSIBLE] 参与比较比例 47.23%（活动 307/650）；需复核轨迹段序号范围 [37, 935]
    - 依据：完整性标记缺失/矛盾轨迹段 36 条（池 P14 时段 T04），相关段不进入分子或分母
    - 异常段：行623888 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行624049 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行624391 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行624421 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行624629 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行625097 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行625102 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行625135 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行625230 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行625301 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行625434 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行625564 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行626224 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行626310 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行626563 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行627591 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行627840 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行627843 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行627965 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行628348 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行628502 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行628745 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行629235 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行629311 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行629416 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行629418 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行629750 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行629825 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行629971 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行630326 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行630687 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行631194 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行631227 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行631529 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行631537 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行631649 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；
- `P14` / `T05` [DISPUTED_BOUNDARY] 参与比较比例 47.23%（活动 332/703）；需复核轨迹段序号范围 [1, 60]
    - 依据：canonical 比例 47.23% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P14` / `T06` [DISPUTED_BOUNDARY] 参与比较比例 46.35%（活动 292/630）；需复核轨迹段序号范围 [1, 72]
    - 依据：canonical 比例 46.35% 贴近入档基线 45.00%（带宽 ±2.500pp）
- `P17` / `T03` [INADMISSIBLE] 参与比较比例 55.03%（活动 350/636）；需复核轨迹段序号范围 [25, 935]
    - 依据：完整性标记缺失/矛盾轨迹段 36 条（池 P17 时段 T03），相关段不进入分子或分母
    - 异常段：行756701 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行756706 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行756792 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行756973 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行756982 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行757017 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行757082 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行757352 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行757435 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行757532 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行757573 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行757639 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行757849 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行758560 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行758756 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行758846 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行758959 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行759552 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行759672 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行759712 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行760331 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行760425 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行760692 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行761202 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行761610 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行761691 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行761850 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行762128 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行762417 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行762439 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行762639 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行762938 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行762942 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行763026 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行764136 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行764169 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；
- `P19` / `T02` [INADMISSIBLE] 参与比较比例 0.00%（活动 0/0）；需复核轨迹段序号范围 [0, 0]
    - 依据：整段缺测观测时段（池 P19 时段 T02），无可用轨迹记录
- `P20` / `T05` [INADMISSIBLE] 参与比较比例 63.05%（活动 413/655）；需复核轨迹段序号范围 [49, 930]
    - 依据：完整性标记缺失/矛盾轨迹段 31 条（池 P20 时段 T05），相关段不进入分子或分母
    - 异常段：行905680 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行905811 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行905836 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行905982 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行906557 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行906637 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行906947 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行907384 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；行907606 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行907786 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行908514 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行908516 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行908629 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行908747 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行908862 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行909248 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行909554 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行909958 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行909993 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行910022 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行910151 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行910326 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行910365 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行911729 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行911991 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行912413 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行912606 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行912695 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行912700 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行912823 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行913171 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；
- `P22` / `T02` [INADMISSIBLE] 参与比较比例 67.97%（活动 469/690）；需复核轨迹段序号范围 [13, 937]
    - 依据：完整性标记缺失/矛盾轨迹段 38 条（池 P22 时段 T02），相关段不进入分子或分母
    - 异常段：行975522 鱼 F0034 seg=934 标记=`9` completeness_marker_contradictory；行975765 鱼 F0029 seg=929 标记=`2` completeness_marker_contradictory；行975875 鱼 F0025 seg=925 标记=`9` completeness_marker_contradictory；行975915 鱼 F0002 seg=902 标记=`2` completeness_marker_contradictory；行976458 鱼 F0008 seg=908 标记=`2` completeness_marker_contradictory；行976630 鱼 F0018 seg=918 标记=`NA` completeness_marker_missing；行976694 鱼 F0007 seg=907 标记=`9` completeness_marker_contradictory；行977447 鱼 F0036 seg=936 标记=`NA` completeness_marker_missing；行977548 鱼 F0017 seg=917 标记=`2` completeness_marker_contradictory；行977668 鱼 F0028 seg=928 标记=`9` completeness_marker_contradictory；行977673 鱼 F0022 seg=922 标记=`9` completeness_marker_contradictory；行977686 鱼 F0005 seg=905 标记=`2` completeness_marker_contradictory；行978557 鱼 F0014 seg=914 标记=`2` completeness_marker_contradictory；行979166 鱼 F0021 seg=921 标记=`NA` completeness_marker_missing；行979307 鱼 F0013 seg=913 标记=`9` completeness_marker_contradictory；行979360 鱼 F0012 seg=912 标记=`NA` completeness_marker_missing；行979727 鱼 F0003 seg=903 标记=`NA` completeness_marker_missing；行980020 鱼 F0004 seg=904 标记=`9` completeness_marker_contradictory；行980117 鱼 F0032 seg=932 标记=`2` completeness_marker_contradictory；行980130 鱼 F0009 seg=909 标记=`NA` completeness_marker_missing；行980477 鱼 F0031 seg=931 标记=`9` completeness_marker_contradictory；行980624 鱼 F0023 seg=923 标记=`2` completeness_marker_contradictory；行980710 鱼 F0001 seg=901 标记=`9` completeness_marker_contradictory；行980834 鱼 F0000 seg=900 标记=`NA` completeness_marker_missing；行980934 鱼 F0015 seg=915 标记=`NA` completeness_marker_missing；行981885 鱼 F0035 seg=935 标记=`2` completeness_marker_contradictory；行981974 鱼 F0024 seg=924 标记=`NA` completeness_marker_missing；行982279 鱼 F0026 seg=926 标记=`2` completeness_marker_contradictory；行982327 鱼 F0010 seg=910 标记=`9` completeness_marker_contradictory；行982341 鱼 F0019 seg=919 标记=`9` completeness_marker_contradictory；行982416 鱼 F0006 seg=906 标记=`NA` completeness_marker_missing；行982685 鱼 F0016 seg=916 标记=`9` completeness_marker_contradictory；行982722 鱼 F0037 seg=937 标记=`9` completeness_marker_contradictory；行982853 鱼 F0033 seg=933 标记=`NA` completeness_marker_missing；行983110 鱼 F0030 seg=930 标记=`NA` completeness_marker_missing；行983246 鱼 F0020 seg=920 标记=`2` completeness_marker_contradictory；行983708 鱼 F0011 seg=911 标记=`2` completeness_marker_contradictory；行983738 鱼 F0027 seg=927 标记=`NA` completeness_marker_missing；

可入档池：P01 P04 P05 P06 P09 P10 P15 P16 P18 P21 P23 P24 

需重采/复核池：P02 P03 P07 P08 P11 P12 P13 P14 P17 P19 P20 P22 
