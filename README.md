书法研究者在整理一批碑帖临本扫描件时，纸张纤维形成的周期条纹与墨迹洇散在同一笔画上相互混叠，笔画边缘因此模糊不清，运笔先后顺序和墨迹扩散范围都难以判断。研究者手上只有按固定种子合成的笔画扫描图，图内嵌有墨迹层、纸张纤维纹理层、洇散边界掩码、逐笔画掩码与笔顺标注，纸张纹理的方向与周期真值随样本一并给出。研究者需要一套本机可反复运行的程序，把墨迹与纸张纹理分层分离、抑制纤维响应、逐笔画核验墨色连续性与洇散边界，并据此产出可逐笔画复核的预览报告与贡献账本。

任务环境与准备：
准备 Python 运行环境，并安装运行所需的 NumPy。
使用仓库内固定的样本生成配置离线生成本地笔画样本，运行入口与结果目录在题面示例中声明，无需联网或外部数据。

业务要求：
1. 实现确定性笔画样本生成与加载：按固定种子生成底色纸张层、纸张纤维纹理层与墨迹层三张整数灰度图像，按已知周期与方向叠加纤维条纹，在笔画边界沿法向叠加给定宽度的高斯洇散并记录真值，同时产出洇散边界掩码、逐笔画掩码与笔顺标注；加载时校验三层图尺寸一致、掩码取值只允许墨迹与纸张两类标签，尺寸不一致或掩码越界返回 E_MASK 并指出图层与坐标。
2. 从笔画扫描图估计纸张纤维纹理的主周期与方向：在频域按径向与角向分箱统计能量，取主峰给出周期与方向估计，输出估计参数与能量谱摘要；当主峰能量低于背景均值的给定倍数时标记 E_LOWTEXTURE 并给出退化原因，不得再输出无依据的周期估计。
3. 按估计的方向与周期设计方向自适应陷波滤波器抑制纤维响应，输出纸纹抑制图与逐像素被抑制量；陷波带宽随周期估计误差自适应缩放，抑制图须保留笔画边缘的过渡带，避免把墨迹洇散一并抹平。
4. 按墨色浓度与纹理响应差异将图像软分割为墨迹层与纸张层，输出两层分离结果与逐像素混合比例；核对洇散边界掩码两侧混合比例的过渡方向单调且边界内比例高于边界外，不满足时输出 E_MONOTONE 并指出首个违反位置。
5. 逐笔画统计墨迹层内的墨色连续性，测量洇散边界沿法向的偏移量，输出逐笔画连续性评分与法向偏移表；偏移量按边界样本法向梯度投影计算，与注入的洇散边界真值比对，偏差超过给定像素阈值时在表中标注该笔画为异常笔画。
6. 将笔顺标注依次叠合到墨迹层，核验后写笔画的墨迹区域是否覆盖前写笔画的交界带且覆盖方向与笔顺一致，输出笔顺覆盖关系核验清单并标记逆序笔画；对无重叠区域的笔画对不得凭空判定覆盖关系，须在清单中标注不可判。
7. 记录每个笔画区域在分离过程中的墨迹贡献与纹理抑制量，形成逐笔画贡献账本，支持按笔画反查受影响像素集合与贡献占比；贡献占比按该笔画影响域内的归一化权重统计，账本须给出整幅图的各笔画平均贡献占比。
8. 支持修正单个笔画掩码后仅重算该笔画影响域，并与全量分离结果逐像素比对，允许误差不超过 1 个量化级，记录首个超出容差的位置作为增量一致性依据；未受修正影响的区域像素必须保持不变，对同一输入重放两次的贡献账本须完全一致。

验收：
以样本内嵌的纹理周期方向、洇散边界与笔顺真值为依据，核对估计参数偏差、法向偏移一致性与逆序笔画命中，并检验单笔画修正后局部重算与全量分离逐像素一致。

## 本机运行

仅依赖 NumPy（Python 3.10+，当前环境已验证 NumPy 2.5.5）：

```bash
python3 -m pip install -r requirements.txt
./run.sh
# 或显式执行：
PYTHONPATH=. python3 main.py all \
  --config config/sample_config.json \
  --output-dir results/latest
```

固定配置为 `config/sample_config.json`，种子 `20261206`。生成样本写入
`data/samples/seed_20261206_fixed/`，包含 `sample_bundle.npz`、三层整数灰度 PNG、
逐笔画掩码、洇散真值样本、`ground_truth.json` 和 `stroke_order.json`。

常用命令：

```bash
PYTHONPATH=. python3 main.py generate --config config/sample_config.json
PYTHONPATH=. python3 main.py analyze --config config/sample_config.json --output-dir results/latest
PYTHONPATH=. python3 main.py verify  --config config/sample_config.json --output-dir results/latest
PYTHONPATH=. python3 main.py ledger  --stroke-id 3 --results-dir results/latest
PYTHONPATH=. python3 -m pytest tests -q
```

`all` 会依次完成生成、频域纹理估计、自适应陷波、软分割、单调性核验、逐笔画连续性与偏移、
笔顺覆盖核验、贡献账本、单笔画掩码修正增量比对和账本重放，并写出
`results/latest/acceptance_report.json`；验收通过时退出码为 0。

## 结果目录

- `report.html`：可逐笔画复核的中文预览报告，汇总图像、表格、账本和验收结论。
- `texture_estimate.json` 与 `tables/texture_*_profile.csv`：周期/方向估计、径向/角向能量谱和主峰摘要。
- `outputs/fiber_suppressed.png`：纸纹抑制图；`outputs/suppression_magnitude.png` 与
  `outputs/suppression_maps.npz`：逐像素抑制量（PNG 为绝对值灰度，NPZ 同时保存有符号移除响应和陷波增益）。
- `outputs/separated_ink.png`、`outputs/separated_paper.png`、`outputs/mixing_ratio.png`：两层分离与混合比例。
- `tables/boundary_offsets.csv`、`tables/boundary_offset_samples.csv`：法向梯度投影偏移和异常笔画标记。
- `tables/continuity.csv`：逐笔画墨色连续性评分。
- `tables/order_checklist.csv` 与 `order_checklist.json`：覆盖关系、不可判笔画对和逆序笔画。
- `ledger/ledger.json`、`ledger/ledger_maps.npz`、`ledger/stroke_XX_affected_pixels.csv`：贡献账本和像素反查集合。
- `incremental/incremental_consistency.json`：掩码修正影响域局部重算与全量结果的逐像素容差比对。
- `replay_check.json`：同一输入两次完整账本的 canonical SHA-256 重放结果。

稳定错误码：掩码尺寸/标签问题返回 `E_MASK` 并附图层、行列坐标；纹理主峰显著性不足时返回
`E_LOWTEXTURE` 且不输出周期/方向；混合比例单调性失败时返回 `E_MONOTONE` 并记录首个违反位置。

当前固定样本的验收结果为 `PASS`：周期误差约 0.015 px、方向误差约 0.15°、最大法向偏移误差约
1.16 px（阈值 1.25 px），命中注入的逆序笔画 `3`，增量量化最大差为 0，两次账本哈希一致。
