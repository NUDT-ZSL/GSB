# 土壤剖面聚类嵌套验证报告

## 1. 运行配置

- 种子: 20240617
- 采样点数: 60；已知分组数: 4；层位数: 3
- 数据刻度: permille
- 外层折数: 5；内层折数: 3
- 候选簇数: [2, 3, 4, 5, 6]；特征选择上限: 4
- 退化惩罚分: -1.0；离散度阈值: 0.2；并列容差: 0.005

## 2. 外层采样点折归属

| 采样点 | 索引 | 留出折 | 训练折 |
| --- | --- | --- | --- |
| P0001 | 0 | 0 | 1,2,3,4 |
| P0002 | 1 | 2 | 0,1,3,4 |
| P0003 | 2 | 1 | 0,2,3,4 |
| P0004 | 3 | 4 | 0,1,2,3 |
| P0005 | 4 | 4 | 0,1,2,3 |
| P0006 | 5 | 0 | 1,2,3,4 |
| P0007 | 6 | 1 | 0,2,3,4 |
| P0008 | 7 | 4 | 0,1,2,3 |
| P0009 | 8 | 3 | 0,1,2,4 |
| P0010 | 9 | 0 | 1,2,3,4 |
| P0011 | 10 | 1 | 0,2,3,4 |
| P0012 | 11 | 3 | 0,1,2,4 |
| P0013 | 12 | 2 | 0,1,3,4 |
| P0014 | 13 | 1 | 0,2,3,4 |
| P0015 | 14 | 0 | 1,2,3,4 |
| P0016 | 15 | 1 | 0,2,3,4 |
| P0017 | 16 | 0 | 1,2,3,4 |
| P0018 | 17 | 3 | 0,1,2,4 |
| P0019 | 18 | 4 | 0,1,2,3 |
| P0020 | 19 | 2 | 0,1,3,4 |
| P0021 | 20 | 3 | 0,1,2,4 |
| P0022 | 21 | 0 | 1,2,3,4 |
| P0023 | 22 | 2 | 0,1,3,4 |
| P0024 | 23 | 4 | 0,1,2,3 |
| P0025 | 24 | 2 | 0,1,3,4 |
| P0026 | 25 | 2 | 0,1,3,4 |
| P0027 | 26 | 4 | 0,1,2,3 |
| P0028 | 27 | 0 | 1,2,3,4 |
| P0029 | 28 | 2 | 0,1,3,4 |
| P0030 | 29 | 3 | 0,1,2,4 |
| P0031 | 30 | 4 | 0,1,2,3 |
| P0032 | 31 | 1 | 0,2,3,4 |
| P0033 | 32 | 4 | 0,1,2,3 |
| P0034 | 33 | 4 | 0,1,2,3 |
| P0035 | 34 | 4 | 0,1,2,3 |
| P0036 | 35 | 1 | 0,2,3,4 |
| P0037 | 36 | 0 | 1,2,3,4 |
| P0038 | 37 | 3 | 0,1,2,4 |
| P0039 | 38 | 2 | 0,1,3,4 |
| P0040 | 39 | 4 | 0,1,2,3 |
| P0041 | 40 | 2 | 0,1,3,4 |
| P0042 | 41 | 0 | 1,2,3,4 |
| P0043 | 42 | 3 | 0,1,2,4 |
| P0044 | 43 | 3 | 0,1,2,4 |
| P0045 | 44 | 1 | 0,2,3,4 |
| P0046 | 45 | 0 | 1,2,3,4 |
| P0047 | 46 | 3 | 0,1,2,4 |
| P0048 | 47 | 1 | 0,2,3,4 |
| P0049 | 48 | 3 | 0,1,2,4 |
| P0050 | 49 | 1 | 0,2,3,4 |
| P0051 | 50 | 1 | 0,2,3,4 |
| P0052 | 51 | 2 | 0,1,3,4 |
| P0053 | 52 | 1 | 0,2,3,4 |
| P0054 | 53 | 3 | 0,1,2,4 |
| P0055 | 54 | 2 | 0,1,3,4 |
| P0056 | 55 | 0 | 1,2,3,4 |
| P0057 | 56 | 4 | 0,1,2,3 |
| P0058 | 57 | 2 | 0,1,3,4 |
| P0059 | 58 | 0 | 1,2,3,4 |
| P0060 | 59 | 3 | 0,1,2,4 |

## 3. 各外层折内层选优

| 外层折 | 训练样本数 | 留出样本数 | 内层选中组合 | 内层均值 | 内层标准差 | 划分指纹 |
| --- | --- | --- | --- | --- | --- | --- |
| 0 | 48 | 12 | k=3|features=sand,clay,organic_matter | 0.676698 | 0.023878 | a0c2be9bf18e4623 |
| 1 | 48 | 12 | k=3|features=sand,clay,organic_matter | 0.695424 | 0.076086 | 0fcb2c22751fb6d3 |
| 2 | 48 | 12 | k=4|features=sand,clay,organic_matter,ph | 0.650376 | 0.014886 | 9b7bc9d8ffd54269 |
| 3 | 48 | 12 | k=4|features=sand,clay,organic_matter,ph | 0.659549 | 0.009910 | bd8e059cfda36c2b |
| 4 | 48 | 12 | k=4|features=sand,clay,organic_matter,ph | 0.671331 | 0.030163 | dc7e5aa6aa0cac49 |

## 4. 组合外层成绩与排名

| 排名 | 组合 | 外层均值 | 外层标准差 | 最小 | 最大 | 折内胜出次数 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | k=3|features=sand,clay,organic_matter | 0.667534 | 0.080864 | 0.525097 | 0.758850 | 2 |
| 2 | k=2|features=sand,clay | 0.612431 | 0.063650 | 0.520169 | 0.678986 | 0 |
| 3 | k=3|features=sand,clay,organic_matter,ph,moisture | 0.594380 | 0.070214 | 0.484031 | 0.692827 | 0 |
| 4 | k=3|features=sand,clay | 0.518669 | 0.156915 | 0.242482 | 0.658619 | 0 |
| 5 | k=2|features=sand,clay,organic_matter | 0.494534 | 0.103493 | 0.315538 | 0.596919 | 0 |
| 6 | k=2|features=sand,clay,organic_matter,ph,moisture | 0.411314 | 0.170935 | 0.096444 | 0.604788 | 0 |
| 7 | k=3|features=sand,clay,organic_matter,ph | 0.224106 | 0.614518 | -1.000000 | 0.598133 | 0 |
| 8 | k=2|features=sand,clay,organic_matter,ph | 0.170328 | 0.586134 | -1.000000 | 0.507056 | 0 |
| 9 | k=4|features=sand,clay,organic_matter,ph | -0.002677 | 0.815514 | -1.000000 | 0.741428 | 3 |
| 10 | k=4|features=sand,clay,organic_matter,ph,moisture | -0.016755 | 0.804859 | -1.000000 | 0.732334 | 0 |
| 11 | k=4|features=sand,clay,organic_matter | -0.055728 | 0.774895 | -1.000000 | 0.688710 | 0 |
| 12 | k=4|features=sand,clay | -0.066852 | 0.763089 | -1.000000 | 0.630653 | 0 |
| 13 | k=5|features=sand,clay,organic_matter,ph,moisture | -1.000000 | 0.000000 | -1.000000 | -1.000000 | 0 |
| 14 | k=6|features=sand,clay,organic_matter,ph,moisture | -1.000000 | 0.000000 | -1.000000 | -1.000000 | 0 |
| 15 | k=5|features=sand,clay,organic_matter,ph | -1.000000 | 0.000000 | -1.000000 | -1.000000 | 0 |
| 16 | k=6|features=sand,clay,organic_matter,ph | -1.000000 | 0.000000 | -1.000000 | -1.000000 | 0 |
| 17 | k=5|features=sand,clay,organic_matter | -1.000000 | 0.000000 | -1.000000 | -1.000000 | 0 |
| 18 | k=6|features=sand,clay,organic_matter | -1.000000 | 0.000000 | -1.000000 | -1.000000 | 0 |
| 19 | k=5|features=sand,clay | -1.000000 | 0.000000 | -1.000000 | -1.000000 | 0 |
| 20 | k=6|features=sand,clay | -1.000000 | 0.000000 | -1.000000 | -1.000000 | 0 |

## 5. 最终裁决

- 裁决规则: Select the highest outer mean with the smallest outer std; when means fall inside tie_tolerance or dispersion exceeds the threshold, keep the combination provisional and request manual review rather than force-picking.
- 暂定选择: k=3|features=sand,clay,organic_matter (均值 0.667534, 标准差 0.080864)
- 需要人工复核: True
- 复核原因: all_outer_folds_penalized; dispersion_exceeds_threshold:0.586134; dispersion_exceeds_threshold:0.614518; dispersion_exceeds_threshold:0.763089; dispersion_exceeds_threshold:0.774895; dispersion_exceeds_threshold:0.804859; dispersion_exceeds_threshold:0.815514; mean_within_tie_tolerance
- 并列组合: k=3|features=sand,clay,organic_matter

## 6. 直接全量选优与选择偏差

- 直接选优组合: k=4|features=sand,clay,organic_matter,ph；全量内部成绩: 0.674663；其嵌套外层均值: -0.002677
- 直接选优的乐观偏差: 0.677340 (方向: in_sample_optimism)
- 嵌套裁决组合: k=3|features=sand,clay,organic_matter；全量内部成绩: 0.663117；嵌套外层均值: 0.667534；乐观偏差: -0.004418
- 两种流程选中同一组合: False

> The direct workflow fits preprocessing and clustering on all points and then scores those same points, so its silhouette is an in-sample metric optimized by the selection itself. The nested score averages held-out folds whose points never entered standardization, feature selection or k comparisons. The two numbers use different sample sets and selection exposures, so their raw scores are not directly comparable; the gap measures in-sample optimism (selection bias), not a performance delta on identical data.

## 7. 泄漏审计

- 检查事件数: 300；外层留出点进入内层训练: False；进入内层验证: False
