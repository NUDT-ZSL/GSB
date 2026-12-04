# 法律援助匿名咨询录音复核报告（批次 legal_aid_batch_v1）

工具版本 `1.0.0`；全部计算在本机离线完成，仅依赖 NumPy。

## 1. 运行参数与判定规则

- 采样率 `16000` Hz；帧长 `400` 样本 (25.0 ms)；帧移 `160` 样本 (10.0 ms)。
- 特征：40 个 Mel 滤波器 → 13 阶 MFCC（预加重 0.97）＋频谱质心/谱滚降/过零率；声纹嵌入维度 13（语音帧均值＋批内维标准化＋L2）。
- 三档阈值（余弦相似度）：`score ≥ 0.7` → **接受（同一咨询人）**；`score ≤ 0.4` → **拒绝（非同一人）**；介于两者之间 → **需人工复核**。每条判定均记录分值与阈值，可逐条复核。
- 信道分组 CMN 组均值范数：`desktop_mic`=23.0949, `phone_narrowband`=22.5278, `network_compressed`=15.7065。

## 2. 汇总结论

- 录音 16 段、录音对 120 个、候选咨询人 4 位。
- 录音级身份裁决：接受 11、人工复核 5、拒绝 0。
- 录音对三档判定：接受 22、人工复核 46、拒绝 52。
- 偏误音素 37 个（替换 8、遗漏 2、含混 27）；信道爆破音保护记录 9 条，其中下调权重后抑制误报 9 条。
- 对齐错误 0 段；与参考打分判定不一致录音对 83 对。

## 3. 录音级身份裁决（按录音标识稳定排序）

| 录音 | 角色 | 登记咨询人 | 信道 | 最佳候选 | 最佳分 | 登记人分 | 裁决 | 裕度 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Q-C01-desk | query | C01 | desktop_mic | C01 | 0.714 | 0.714 | manual_review | 0.023 |
| Q-C01-net | query | C01 | network_compressed | C01 | 0.832 | 0.832 | accept | 0.163 |
| Q-C01-phone | query | C01 | phone_narrowband | C01 | 0.803 | 0.803 | accept | 0.094 |
| Q-C02-desk | query | C02 | desktop_mic | C02 | 0.688 | 0.688 | accept | 0.128 |
| Q-C02-net | query | C02 | network_compressed | C01 | 0.718 | 0.717 | manual_review | 0.002 |
| Q-C02-phone | query | C02 | phone_narrowband | C02 | 0.609 | 0.609 | accept | 0.094 |
| Q-C03-desk | query | C03 | desktop_mic | C03 | 0.284 | 0.284 | manual_review | 0.163 |
| Q-C03-net | query | C03 | network_compressed | C04 | 0.662 | 0.627 | manual_review | 0.035 |
| Q-C03-phone | query | C03 | phone_narrowband | C03 | 0.456 | 0.456 | manual_review | 0.014 |
| Q-C04-desk | query | C04 | desktop_mic | C04 | 0.758 | 0.758 | accept | 0.231 |
| Q-C04-net | query | C04 | network_compressed | C04 | 0.682 | 0.682 | accept | 0.223 |
| Q-C04-phone | query | C04 | phone_narrowband | C04 | 0.802 | 0.802 | accept | 0.171 |
| REF-C01 | reference | C01 | desktop_mic | C01 | 1.000 | 1.000 | accept | 0.173 |
| REF-C02 | reference | C02 | desktop_mic | C02 | 1.000 | 1.000 | accept | 0.173 |
| REF-C03 | reference | C03 | desktop_mic | C03 | 1.000 | 1.000 | accept | 0.473 |
| REF-C04 | reference | C04 | desktop_mic | C04 | 1.000 | 1.000 | accept | 0.230 |

## 4. 需人工复核条目（5 条，可用 CLI 按咨询人/信道筛选）

| 录音 | 咨询人 | 信道 | 裁决 | 登记人分 | 最佳候选 | 最佳分 | 文本 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Q-C01-desk | C01 | desktop_mic | manual_review | 0.714 | C01 | 0.714 | 借条上没有约定还款日期 |
| Q-C02-net | C02 | network_compressed | manual_review | 0.717 | C01 | 0.718 | 物业维修基金应当由业主共同决定 |
| Q-C03-desk | C03 | desktop_mic | manual_review | 0.284 | C03 | 0.284 | 房东不退押金我们准备起诉他 |
| Q-C03-net | C03 | network_compressed | manual_review | 0.627 | C04 | 0.662 | 员工被拖欠工资可以申请劳动仲裁 |
| Q-C03-phone | C03 | phone_narrowband | manual_review | 0.456 | C03 | 0.456 | 交通事故受伤可以要求医疗费赔偿 |

## 5. 信道补偿前后：同一咨询人跨信道录音对得分变化

| 录音对 | 咨询人 | 信道A | 信道B | 补偿前(原始MFCC池化) | 补偿后(分组CMN) | 变化 |
| --- | --- | --- | --- | --- | --- | --- |
| Q-C01-desk__Q-C01-net | C01 | desktop_mic | network_compressed | 0.644 | 0.434 | -0.210 |
| Q-C01-phone__Q-C01-desk | C01 | phone_narrowband | desktop_mic | 0.792 | 0.587 | -0.205 |
| Q-C01-phone__Q-C01-net | C01 | phone_narrowband | network_compressed | 0.689 | 0.749 | +0.060 |
| Q-C02-desk__Q-C02-net | C02 | desktop_mic | network_compressed | 0.769 | 0.511 | -0.258 |
| Q-C02-phone__Q-C02-desk | C02 | phone_narrowband | desktop_mic | 0.884 | 0.495 | -0.389 |
| Q-C02-phone__Q-C02-net | C02 | phone_narrowband | network_compressed | 0.787 | 0.823 | +0.037 |
| Q-C03-desk__Q-C03-net | C03 | desktop_mic | network_compressed | 0.861 | 0.555 | -0.306 |
| Q-C03-phone__Q-C03-desk | C03 | phone_narrowband | desktop_mic | 0.870 | 0.749 | -0.122 |
| Q-C03-phone__Q-C03-net | C03 | phone_narrowband | network_compressed | 0.820 | 0.814 | -0.005 |
| Q-C04-desk__Q-C04-net | C04 | desktop_mic | network_compressed | 0.856 | 0.913 | +0.056 |
| Q-C04-phone__Q-C04-desk | C04 | phone_narrowband | desktop_mic | 0.850 | 0.639 | -0.211 |
| Q-C04-phone__Q-C04-net | C04 | phone_narrowband | network_compressed | 0.727 | 0.447 | -0.280 |
| REF-C01__Q-C01-net | C01 | desktop_mic | network_compressed | 0.759 | 0.832 | +0.074 |
| REF-C01__Q-C01-phone | C01 | desktop_mic | phone_narrowband | 0.821 | 0.803 | -0.018 |
| REF-C02__Q-C02-net | C02 | desktop_mic | network_compressed | 0.807 | 0.717 | -0.091 |
| REF-C02__Q-C02-phone | C02 | desktop_mic | phone_narrowband | 0.890 | 0.609 | -0.281 |
| REF-C03__Q-C03-net | C03 | desktop_mic | network_compressed | 0.881 | 0.627 | -0.254 |
| REF-C03__Q-C03-phone | C03 | desktop_mic | phone_narrowband | 0.839 | 0.456 | -0.383 |
| REF-C04__Q-C04-net | C04 | desktop_mic | network_compressed | 0.802 | 0.682 | -0.120 |
| REF-C04__Q-C04-phone | C04 | desktop_mic | phone_narrowband | 0.846 | 0.802 | -0.044 |

排序质量对照（目标集合＝同一咨询人跨信道对）：

| 打分器 | 同人跨信道均分 | 其他对均分 | 目标对平均百分位 | 得分与跨信道同人标签 Spearman |
| --- | --- | --- | --- | --- |
| 主流程：分组CMN+白化 | 0.6621 | 0.3212 | 0.7788 | 0.4254 |
| 消融：不做CMN | 0.8097 | 0.8105 | 0.4479 | -0.0871 |
| 独立参考：简化原始余弦 | 0.6003 | 0.7043 | 0.4 | -0.1614 |

全部录音对上主流程与独立参考打分的 Spearman 排序相关：**ρ = 0.0785**；主流程与无CMN消融的 Spearman：ρ = 0.3802。

> 说明：分组 CMN 逐维减去信道组均值后，余弦绝对分值会因向量中心化而整体移动，因此补偿效果应以**相对排序/分离度**为准：主流程把同一咨询人跨信道对的平均百分位从 0.4479 提升到 0.7788，得分与“同人跨信道”标签的 Spearman 从 -0.0871 变为 0.4254，说明窄带/压缩信道造成的高频色偏已被信道补偿抑制。

## 6. 与独立参考打分的判定不一致清单（83 对）

| 录音对 | 登记同人 | 主流程分/裁决 | 参考分/裁决 |
| --- | --- | --- | --- |
| Q-C01-desk__Q-C01-net | True | 0.434/manual_review | -0.117/reject |
| Q-C01-desk__Q-C02-desk | False | 0.526/manual_review | 0.975/accept |
| Q-C01-desk__Q-C02-net | False | 0.853/accept | 0.513/manual_review |
| Q-C01-desk__Q-C03-desk | False | -0.068/reject | 0.933/accept |
| Q-C01-desk__Q-C03-phone | False | -0.077/reject | 0.793/accept |
| Q-C01-desk__Q-C04-desk | False | 0.420/manual_review | 0.946/accept |
| Q-C01-desk__Q-C04-phone | False | 0.358/reject | 0.809/accept |
| Q-C01-net__Q-C02-desk | False | 0.428/manual_review | -0.078/reject |
| Q-C01-net__Q-C02-net | False | 0.616/manual_review | 0.754/accept |
| Q-C01-net__Q-C03-net | False | -0.273/reject | 0.536/manual_review |
| Q-C01-net__Q-C04-net | False | 0.358/reject | 0.605/manual_review |
| Q-C01-phone__Q-C01-desk | True | 0.587/manual_review | 0.885/accept |
| Q-C01-phone__Q-C01-net | True | 0.749/accept | 0.099/reject |
| Q-C01-phone__Q-C02-desk | False | 0.418/manual_review | 0.929/accept |
| Q-C01-phone__Q-C02-net | False | 0.771/accept | 0.635/manual_review |
| Q-C01-phone__Q-C02-phone | False | 0.554/manual_review | 0.976/accept |
| Q-C01-phone__Q-C03-desk | False | -0.162/reject | 0.894/accept |
| Q-C01-phone__Q-C03-net | False | -0.106/reject | 0.537/manual_review |
| Q-C01-phone__Q-C03-phone | False | -0.377/reject | 0.956/accept |
| Q-C01-phone__Q-C04-desk | False | 0.141/reject | 0.912/accept |
| Q-C01-phone__Q-C04-net | False | 0.204/reject | 0.564/manual_review |
| Q-C01-phone__Q-C04-phone | False | 0.235/reject | 0.981/accept |
| Q-C02-desk__Q-C03-desk | False | 0.386/reject | 0.957/accept |
| Q-C02-desk__Q-C03-phone | False | 0.352/reject | 0.879/accept |
| Q-C02-desk__Q-C04-net | False | 0.768/accept | 0.527/manual_review |
| Q-C02-desk__Q-C04-phone | False | 0.460/manual_review | 0.882/accept |
| Q-C02-net__Q-C03-desk | False | 0.088/reject | 0.474/manual_review |
| Q-C02-net__Q-C03-net | False | 0.131/reject | 0.710/accept |
| Q-C02-net__Q-C03-phone | False | -0.124/reject | 0.575/manual_review |
| Q-C02-net__Q-C04-desk | False | 0.374/reject | 0.542/manual_review |
| Q-C02-net__Q-C04-net | False | 0.479/manual_review | 0.812/accept |
| Q-C02-net__Q-C04-phone | False | 0.179/reject | 0.595/manual_review |
| Q-C02-phone__Q-C02-desk | True | 0.495/manual_review | 0.951/accept |
| Q-C02-phone__Q-C02-net | True | 0.823/accept | 0.646/manual_review |
| Q-C02-phone__Q-C03-desk | False | 0.304/reject | 0.925/accept |
| Q-C02-phone__Q-C03-phone | False | 0.077/reject | 0.931/accept |
| Q-C02-phone__Q-C04-desk | False | 0.444/manual_review | 0.942/accept |
| Q-C02-phone__Q-C04-phone | False | 0.307/reject | 0.951/accept |
| Q-C03-desk__Q-C04-desk | False | 0.589/manual_review | 0.934/accept |
| Q-C03-desk__Q-C04-phone | False | -0.010/reject | 0.853/accept |
| Q-C03-net__Q-C04-desk | False | 0.710/accept | 0.311/reject |
| Q-C03-phone__Q-C03-net | True | 0.814/accept | 0.640/manual_review |
| Q-C03-phone__Q-C04-phone | False | 0.451/manual_review | 0.972/accept |
| Q-C04-desk__Q-C04-net | True | 0.913/accept | 0.611/manual_review |
| Q-C04-phone__Q-C04-desk | True | 0.639/manual_review | 0.879/accept |
| REF-C01__Q-C01-net | True | 0.832/accept | -0.101/reject |
| REF-C01__Q-C02-desk | False | 0.415/manual_review | 0.957/accept |
| REF-C01__Q-C02-net | False | 0.718/accept | 0.519/manual_review |
| REF-C01__Q-C02-phone | False | 0.492/manual_review | 0.921/accept |
| REF-C01__Q-C03-desk | False | -0.465/reject | 0.922/accept |
| REF-C01__Q-C03-phone | False | -0.498/reject | 0.802/accept |
| REF-C01__Q-C04-desk | False | 0.118/reject | 0.912/accept |
| REF-C01__Q-C04-phone | False | 0.284/reject | 0.827/accept |
| REF-C01__REF-C03 | False | -0.173/reject | 0.968/accept |
| REF-C01__REF-C04 | False | 0.404/manual_review | 0.984/accept |
| REF-C02__Q-C01-desk | False | 0.691/manual_review | 0.974/accept |
| REF-C02__Q-C01-net | False | 0.670/manual_review | -0.041/reject |
| REF-C02__Q-C02-desk | True | 0.688/manual_review | 0.966/accept |
| REF-C02__Q-C02-net | True | 0.717/accept | 0.577/manual_review |
| REF-C02__Q-C02-phone | True | 0.609/manual_review | 0.951/accept |

（仅展示前 60 对，完整清单见 `report.json` 的 `reference_disagreements`）

## 7. 偏误音素清单（37 个，按录音标识与音素序号排序）

| 录音 | 信道 | # | 目标音素 | 类型 | 实际/替代 | 起止样本 | 目标后验 | 置信度 | 信道权重 | 调整后置信 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Q-C01-desk | desktop_mic | 16 | k | 遗漏 | - | 53600-55040 | 0.000 | 0.922 | 1.00 | 0.922 |
| Q-C01-net | network_compressed | 0 | n | 替换 | v | 3360-5120 | 0.018 | 0.995 | 1.00 | 0.995 |
| Q-C01-net | network_compressed | 12 | ch | 替换 | c | 38240-40480 | 0.072 | 0.997 | 1.00 | 0.997 |
| Q-C01-phone | phone_narrowband | 2 | x | 含混 | - | 10080-12000 | 0.073 | 0.994 | 1.00 | 0.994 |
| Q-C01-phone | phone_narrowband | 4 | z | 含混 | - | 17760-20000 | 0.070 | 0.994 | 1.00 | 0.994 |
| Q-C01-phone | phone_narrowband | 6 | x | 含混 | - | 22720-24800 | 0.074 | 0.994 | 1.00 | 0.994 |
| Q-C01-phone | phone_narrowband | 10 | x | 含混 | - | 33600-35680 | 0.073 | 0.994 | 1.00 | 0.994 |
| Q-C01-phone | phone_narrowband | 19 | ong | 替换 | in | 58400-61760 | 0.002 | 1.000 | 1.00 | 1.000 |
| Q-C01-phone | phone_narrowband | 22 | f | 含混 | - | 69120-71040 | 0.071 | 0.994 | 1.00 | 0.994 |
| Q-C02-desk | desktop_mic | 14 | f | 替换 | h | 43200-45120 | 0.059 | 0.880 | 1.00 | 0.880 |
| Q-C02-net | network_compressed | 11 | in | 含混 | - | 32000-34880 | 0.297 | 0.868 | 1.00 | 0.868 |
| Q-C02-net | network_compressed | 29 | ing | 遗漏 | - | 82880-84960 | 0.003 | 0.883 | 1.00 | 0.883 |
| Q-C02-phone | phone_narrowband | 4 | z | 含混 | - | 14240-16640 | 0.056 | 0.996 | 1.00 | 0.996 |
| Q-C02-phone | phone_narrowband | 5 | ao | 含混 | - | 16640-19040 | 0.216 | 0.863 | 1.00 | 0.863 |
| Q-C02-phone | phone_narrowband | 7 | in | 含混 | - | 20800-23680 | 0.395 | 0.852 | 1.00 | 0.852 |
| Q-C02-phone | phone_narrowband | 11 | in | 含混 | - | 31360-34400 | 0.405 | 0.853 | 1.00 | 0.853 |
| Q-C02-phone | phone_narrowband | 19 | ing | 含混 | - | 53120-56320 | 0.213 | 0.864 | 1.00 | 0.864 |
| Q-C02-phone | phone_narrowband | 21 | u | 替换 | w | 60320-62880 | 0.107 | 0.880 | 1.00 | 0.880 |
| Q-C03-desk | desktop_mic | 11 | in | 含混 | - | 35520-38080 | 0.357 | 0.861 | 1.00 | 0.861 |
| Q-C03-desk | desktop_mic | 22 | s | 含混 | - | 65120-66720 | 0.003 | 1.000 | 1.00 | 1.000 |
| Q-C03-net | network_compressed | 9 | ian | 含混 | - | 28160-31680 | 0.246 | 0.896 | 1.00 | 0.896 |
| Q-C03-net | network_compressed | 21 | ing | 含混 | - | 62560-65920 | 0.258 | 0.979 | 1.00 | 0.979 |
| Q-C03-net | network_compressed | 26 | zh | 替换 | c | 79840-82240 | 0.056 | 0.998 | 1.00 | 0.998 |
| Q-C03-phone | phone_narrowband | 5 | i | 含混 | - | 17440-20160 | 0.239 | 0.880 | 1.00 | 0.880 |
| Q-C03-phone | phone_narrowband | 14 | y | 含混 | - | 43200-44800 | 0.203 | 0.906 | 1.00 | 0.906 |
| Q-C03-phone | phone_narrowband | 15 | i | 含混 | - | 44800-47520 | 0.212 | 0.875 | 1.00 | 0.875 |
| Q-C03-phone | phone_narrowband | 16 | y | 含混 | - | 48800-50400 | 0.215 | 0.913 | 1.00 | 0.913 |
| Q-C03-phone | phone_narrowband | 20 | y | 含混 | - | 60480-62560 | 0.207 | 0.910 | 1.00 | 0.910 |
| Q-C03-phone | phone_narrowband | 22 | l | 替换 | in | 65920-66880 | 0.000 | 1.000 | 1.00 | 1.000 |
| Q-C03-phone | phone_narrowband | 24 | f | 含混 | - | 71040-73120 | 0.073 | 0.994 | 1.00 | 0.994 |
| Q-C04-desk | desktop_mic | 25 | an | 含混 | - | 74240-76640 | 0.056 | 0.888 | 1.00 | 0.888 |
| Q-C04-net | network_compressed | 22 | l | 替换 | in | 64640-65600 | 0.000 | 1.000 | 1.00 | 1.000 |
| Q-C04-phone | phone_narrowband | 10 | f | 含混 | - | 30080-32000 | 0.067 | 0.995 | 1.00 | 0.995 |
| Q-C04-phone | phone_narrowband | 12 | x | 含混 | - | 36800-39040 | 0.074 | 0.994 | 1.00 | 0.994 |
| Q-C04-phone | phone_narrowband | 29 | ui | 含混 | - | 83040-85920 | 0.143 | 0.881 | 1.00 | 0.881 |
| REF-C03 | desktop_mic | 7 | ing | 含混 | - | 21120-24640 | 0.319 | 0.856 | 1.00 | 0.856 |
| REF-C03 | desktop_mic | 17 | in | 含混 | - | 51840-54720 | 0.304 | 0.882 | 1.00 | 0.882 |

## 8. 电话信道爆破音衰减保护记录

| 录音 | # | 爆破音 | 目标后验 | 原始置信 | 权重 | 调整后 | 已抑制 | 说明 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Q-C01-phone | 14 | d | 0.006 | 0.859 | 0.35 | 0.301 | 是 | 电话窄带高频衰减削弱爆破音 burst，按信道权重下调偏误判定，不记为发音错误 |
| Q-C01-phone | 18 | t | 0.018 | 0.892 | 0.35 | 0.312 | 是 | 电话窄带高频衰减削弱爆破音 burst，按信道权重下调偏误判定，不记为发音错误 |
| Q-C02-phone | 12 | k | 0.031 | 0.878 | 0.35 | 0.307 | 是 | 电话窄带高频衰减削弱爆破音 burst，按信道权重下调偏误判定，不记为发音错误 |
| Q-C02-phone | 16 | b | 0.696 | 0.925 | 0.35 | 0.324 | 是 | 电话窄带高频衰减削弱爆破音 burst，按信道权重下调偏误判定，不记为发音错误 |
| Q-C03-phone | 2 | t | 0.042 | 0.804 | 0.35 | 0.281 | 是 | 电话窄带高频衰减削弱爆破音 burst，按信道权重下调偏误判定，不记为发音错误 |
| Q-C03-phone | 6 | g | 0.001 | 1.000 | 0.35 | 0.350 | 是 | 电话窄带高频衰减削弱爆破音 burst，按信道权重下调偏误判定，不记为发音错误 |
| Q-C03-phone | 12 | k | 0.052 | 0.844 | 0.35 | 0.295 | 是 | 电话窄带高频衰减削弱爆破音 burst，按信道权重下调偏误判定，不记为发音错误 |
| Q-C03-phone | 26 | p | 0.010 | 0.949 | 0.35 | 0.332 | 是 | 电话窄带高频衰减削弱爆破音 burst，按信道权重下调偏误判定，不记为发音错误 |
| Q-C04-phone | 20 | t | 0.025 | 0.832 | 0.35 | 0.291 | 是 | 电话窄带高频衰减削弱爆破音 burst，按信道权重下调偏误判定，不记为发音错误 |

## 10. 产物文件

- `report.json`：完整机器可读报告（矩阵、全部对判定、音素逐帧打分、对照结果）。
- `similarity_matrix_main_cmn.csv` / `similarity_matrix_pre_cmn.csv` / `similarity_matrix_reference_raw.csv`：三套相似度矩阵。
- `pair_decisions.csv`：全部录音对三档判定与分值阈值。
- `recording_identity.csv`：录音级候选匹配与裁决。
- `phoneme_findings.csv` / `phone_scores.csv`：偏误清单与逐音素后验。
- `channel_guards.csv`：信道爆破音权重与抑制记录。
- `review_items.csv`：可按咨询人/信道筛选的人工复核条目。

筛选示例：`python -m legal_aid_review query --report output/report.json --review-only --speaker C02 --channel phone_narrowband`。
