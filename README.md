# 远程课堂无障碍合成与核验工作台

本项目从零生成一套固定种子的课堂样本，完成手语讲解员抠像、分段时间窗口合成、板书关键词高亮、字幕叠加、修订依赖闭包局部重渲和独立真值核验。运行只依赖 Python 与 NumPy，不需要外部服务或素材。

## 快速运行

```bash
python3 -m pip install -r requirements.txt
python3 run_workbench.py --fresh --out artifacts/workbench
python3 -m unittest discover -s tests -v
```

默认输出目录为 `artifacts/workbench`。命令会生成样本、抠像结果、三版逐帧段快照、两版全量参考重渲、冲突/字幕报告以及最终核验摘要。

## 默认样本

- 固定种子：`20261130`
- 120 帧、10 fps、320x180 的整数 RGB 主讲帧
- 96x96 单色绿幕手语素材、21 点逐帧手部关键点
- 4 个讲解段落，每段包含窗口位置、缩放、段内启用时段和字幕
- 4 个板书关键词矩形及出现时段
- 独立人工真值：`hand_contour_truth.npy` 与 `hand_alpha_truth.npy`

样本配置位于 `sample/config.json`；两次教师修订为 `sample/revisions/v2_config.json` 与 `v3_config.json`。

## 输出结构

```text
artifacts/workbench/
├── sample/                  # 主讲帧、时间戳、区域掩码、手语素材、真值、配置
├── keying/                  # 逐帧 alpha、抠像前景、逐帧抠像参数报告
├── render/
│   ├── highlights/          # 每个版本的 RGBA 板书高亮叠加层
│   ├── snapshots/           # v1/v2/v3 逐段帧、窗口裁片、几何与版本元数据
│   └── references/          # v2/v3 全量重渲参考
├── reports/
│   ├── validation_*.json    # 字幕、关键词、窗口与段落时段校验
│   ├── conflicts_*.json     # 关键词矩形与讲解窗的逐项遮蔽比例
│   ├── comparison_*.json    # 局部重渲与全量重渲逐像素比对
│   └── versions.json        # 配置哈希、变更段、重渲帧和复用段
├── verification/
│   ├── report.json          # 可复算总报告
│   ├── recompute.json       # 核验卡与文件哈希
│   └── summary.md           # 中文摘要
├── previews/                # P6 PPM 视检图，不依赖 Pillow
└── run_summary.json
```

每个 `snapshots/<version>/segments/segment_<id>.npz` 内含：

- `frames`：该段最终合成帧
- `frame_indices`：对应的全局帧号
- `window_crops`：讲解窗内最终合成裁片
- `window_frame_indices`、`window_bounds`：窗口出现帧与实际像素矩形

全部窗口几何在 `snapshots/<version>/geometry.json` 中逐帧记录，包括请求矩形、裁切后矩形、位置偏差、尺寸偏差和边界裁切标志。

## 抠像方法

1. 用所有帧边框像素的中位数估计单色背景。
2. 以 RGB 背景距离和 `RGB+位置` 双聚类得到前景候选，并保留空间连通候选。
3. 对前景内部做空间腐蚀，使用高置信前景色向边缘扩散局部干净前景色。
4. 以局部前景色方向做颜色反混合，得到软 alpha；对半透明边缘继续以局部干净色去污染，抑制绿幕色度溢出。
5. 连通域去除散点，在 21 个关键点周围 5 px 的保护域内恢复去噪前的 alpha 上包络，避免手指关节被削薄。

抠像估计只读取手语素材和关键点；`hand_contour_truth.npy` 与 `hand_alpha_truth.npy` 仅在最后独立核验时读取。

## 合成与修订闭包

- 帧时间统一按半开区间 `[start, end)` 归属段落。
- 高亮层先生成，手语窗覆盖高亮层，字幕条最后叠加。
- 讲解窗按请求位置与缩放计算，再裁切到画面边界；逐帧记录实际边界和位置偏差。
- 仅修改窗口参数的段落，只把旧/新窗口实际生效帧纳入闭包。
- 修改段落起止时间时，把旧/新整段帧纳入闭包。
- 修改字幕或关键词时，只把对应的旧/新时间区间纳入闭包。
- 全局渲染参数变化时，整段视频进入闭包。

局部重渲从上一版本快照复制未受影响帧，只调用渲染函数处理闭包内帧。随后再用当前配置完整重渲一份参考帧序列，逐像素比较。

## 核验指标

- 手部边缘 alpha MAE：人工轮廓向外、向内各 2 px 的轮廓带内，`mean(|alpha_hat-alpha_truth|)`。
- alpha IoU：`alpha_hat >= 0.5` 与人工轮廓的交并比。
- 色度溢出比例：轮廓带内 `alpha_hat > 0.08` 且抠像前景 `G-max(R,B) > 18` 的像素数，占同带有效 alpha 像素数。
- 位置偏差：请求窗口左上角与实际裁切窗口左上角的欧氏像素距离。
- 关键词冲突比例：`area(keyword_rect ∩ actual_window_bounds) / area(keyword_rect)`。
- 局部/全量一致性：逐帧、逐通道 uint8 精确比较；闭包外必须零差异。

当前默认样本的核验结果：

| 指标 | 结果 |
| --- | ---: |
| 手部边缘 alpha MAE | `0.019567` |
| 手部区域 alpha MAE | `0.005309` |
| alpha IoU | `0.991061` |
| 色度溢出比例 | `0.009716` |
| v2 局部重渲 | 27 帧重渲、93 帧复用、零像素差异 |
| v3 局部重渲 | 60 帧重渲、60 帧复用、零像素差异 |
| 字幕/段落校验 | v1/v2/v3 均无错误 |

关键词冲突是手语窗口遮挡板书高亮的预期覆盖结果，不等同于流水线失败；v1 有 2 项，v2/v3 各有 3 项，详单在 `reports/conflicts_<version>.json`。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖固定种子复现、真值抠像阈值、窗口越界裁切、依赖闭包局部/全量一致、段落重叠定位、字幕越界定位和关键词交叉面积比例。
