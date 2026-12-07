# 离线罐体喷码质检组件

从产线相机保存的灰度喷码图像与文本行框出发，完成行内几何归一化、断笔/粘连字符切分、逐时间步
CTC 字符概率矩阵构造、束搜索解码（空白折叠 + 重复合并）、逐字符置信与备选、报工字段对齐比对，
以及连续多帧投票合并。样本图像与真值全部由本地确定性生成器产出，不依赖外部数据集或相机。

## 运行

```bash
python3 -m pip install -r requirements.txt
python3 demo.py
python3 -m unittest discover -s tests -v
```

## 模块结构

- `inkjet_qc/generator.py`：固定种子生成含曲面形变、倾斜、抖动、数字粘连与断笔的灰度图，内嵌
  批次号、生产时刻与逐字符真值；同一种子两次生成的 PNG 逐字节一致。
- `inkjet_qc/geometry.py`：按行框做倾斜校正与垂直居中归一化，输出归一化行图、变换来源参数与
  原图坐标映射；切分阶段合并断笔碎段、对粘连段给出至少一个候选切分点。
- `inkjet_qc/features.py`：把每个片段按水平切片提特征，与确定性点阵字模做平移匹配，构造
  逐时间步字符概率矩阵；空白列与重复字符合并在矩阵层面显式编码。
- `inkjet_qc/decoder.py`：前缀束搜索 CTC 解码，按空白折叠与重复合并输出候选字符串，保留多条
  备选路径，并在合并结果分叉处记录歧义位置与分数差。
- `inkjet_qc/alignment.py`：Needleman–Wunsch 逐字符对齐，区分位数缺失、字符错位与形近混淆。
- `inkjet_qc/voting.py`：连续多帧逐位置投票，平票按置信度加权裁定，输出分歧帧与分歧位置。
- `inkjet_qc/storage.py`：JSON 持久化与按批次号/字符序号的跨帧回看索引。
- `inkjet_qc/pipeline.py`：串联全链路并做输入校验，异常以业务错误码抛出。

## 业务错误码

| 错误码 | 触发场景 |
| --- | --- |
| `E_SEED_INVALID` | 随机种子非非负整数 |
| `E_IMAGE_INVALID` | 图像不是二维 uint8 灰度数组 |
| `E_LINEBOX_INVALID` | 行框坐标非法或越界 |
| `E_BEAM_INVALID` | 解码路径数非正整数 |
| `E_THRESHOLD_INVALID` | 置信度阈值不在 (0, 1] |
| `E_FRAME_INVALID` | 帧数或帧序号非法 |
| `E_BATCH_INVALID` | 缺少文本行框等批次输入 |
| `E_ALPHABET_UNSUPPORTED` | 字符不在内置点阵字模库 |
| `E_OUTPUT_INVALID` | 输出目录参数非法 |
| `E_RECORD_NOT_FOUND` | 回看索引中无对应批次/字符记录 |

## 输出产物

`outputs/qc_run/run_report.json` 保存逐帧解码、逐字符置信、比对结论与多帧投票；
`outputs/qc_run/character_index.json` 支持按批次号回看同一字符在不同帧的置信与比对依据。
