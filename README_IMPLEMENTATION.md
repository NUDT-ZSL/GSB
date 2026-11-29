# 机械部件图像纹理补全系统

纯 NumPy + Pillow 实现（HTTP 服务仅用标准库 `http.server`），从确定性生成的
机械部件图像出发，完成方向性纹理补全、结构边缘延续、连续性评估、精度核对与
增量重算，并提供仅监听 `127.0.0.1` 的本地演示页面。

## 运行

```bash
pip install -r requirements.txt
python run_demo.py              # 生成样本 + 补全 + 增量校验 + 启动演示
python run_demo.py --no-serve   # 只写出产物与报告
python run_demo.py --port 9000  # 指定本地端口（被占用时自动向后探测）
```

启动后访问终端打印的 `http://127.0.0.1:<端口>`。服务只绑定回环地址，不对外暴露。

## 部件与确定性

固定种子 `20261129` 生成三类部件，均带解析真值：

- `brushed_metal` 金属拉丝：强方向性条纹 + 加工直线边缘
- `casting` 铸件：随机麻点、各向同性（无主方向，标记低置信度）
- `rubber_seal` 橡胶密封圈：同心环纹理 + 内外圆边缘

每个部件产出无缺损图 `clean.png`、缺损图 `damaged.png`、缺损掩码 `mask.png`、
解析纹理方向场、几何边缘标注与缺损描述。随机数全部经 `util.rng_for` 做种子派生，
不使用 Python 内建 `hash`，因此跨进程逐位可复现。

## 模块与业务要求对应

| 要求 | 模块 | 关键产物 |
| --- | --- | --- |
| 1 结构张量方向/尺度、环带样本库、低置信度排除 | `structure.py`, `samples.py` | `orientation.png`, `confidence.png`, `band.png`, 报告 `orientation_field`/`sample_library`/`sample_patches` |
| 2 同向优先块匹配、尺度回退、来源与代价记录 | `synthesis.py` | 报告 `synthesis.fill_order`（目标/来源坐标、代价、角度差、回退层级） |
| 3 多尺度羽化融合、边界梯度跳变与接缝定位 | `blending.py` | `boundary.png`, `seams.png`, `gradient_jump.png`, 报告 `blending`/`seams` |
| 4 边缘延续 + 各向异性扩散、逐像素边缘偏移 | `structural.py` | `edge_continuation.png`, `edge_offset.npy/.png`, 报告 `structural` |
| 5 LBP/HOG 卡方距离、连续性评分、超限区域 | `metrics.py` | 报告 `continuity`（评分、χ²、`excess_regions`） |
| 6 解析真值精度核对 | `accuracy.py` | 报告 `accuracy`（方向偏差、边缘偏移、梯度跳变、RMSE/PSNR、容差判定） |
| 7 局部变更增量重算并与全量逐像素比对 | `incremental.py` | `incremental/`（受影响区域、全量/增量图、差值图、`recompute_record.json`） |
| 8 本地 http.server 演示、切换与版本校验 | `server.py`, `web/` | `/api/components`、`/api/component`（ETag 304 与版本比对） |

## 增量重算一致性

`incremental.affected_blocks` 在填充顺序上模拟每块的真实写入集合，结合源窗口、
目标未知像素与 Sobel 梯度邻域求依赖闭包（迭代到不动点）。`synthesis.replay_synthesis`
冻结未受影响块、只重算受影响块；去重惩罚采用空间局部规则而非全局计数，保证依赖
可被闭包精确捕获。每条变更都同时跑“全量重放”和“增量重放”，在合成域逐像素比对，
记录 `pixel_identical`、`mismatch_pixels` 与受影响块数。

## 验收容差

见 `accuracy.py`：方向 P95 ≤ 25°、边缘偏移 P95 ≤ 2 px、边界梯度跳变相对真值
Δ ≤ 18 且 P95 不超过真值 +25、连续性评分 ≥ 60。最终结论写入
`output/summary.json` 与各部件 `report.json` 的 `accuracy.all_passed`。
