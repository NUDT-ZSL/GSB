# 手语数学课字幕核验程序（signmath）

本机运行的核验工具：用固定整数种子生成手语教学样本，定位逐帧手部关键区域，
枚举候选字幕矩形并评估遮挡与视线跳变，给出逐片段适配结论、不达标帧清单、
证据图与持久化快照，并核对修订后局部重排与全量重排逐帧一致。

仅依赖 NumPy，不访问网络、不读取外部数据集或真实视频。

## 环境准备

```bash
# Linux / WSL Ubuntu，Python 3.10+
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## 运行入口

模块本身可执行，无需额外脚本：

```bash
# 固定种子字节级确定性核对（帧阵列、背景、真值矩形）
python3 -m signmath check

# 基线核验：固定底部中央字幕条，复现家长复看成片
python3 -m signmath run --out output

# 修订视角档（局部重排中心为片段 1，自动带上相邻片段 0、2）
python3 -m signmath run --out output --revise 1:中号:远景机位

# 修订字号档
python3 -m signmath run --out output --revise 4:小号:近景机位

# 放宽到全部 9 个安全位置重排
python3 -m signmath run --out output --mode all --revise 0:小号:标准机位
```

`--revise` 可重复给出，格式为 `片段序号:字号档:视角档`；
`--local-index` 可显式指定局部重排中心，缺省取第一个修订片段。

## 输出结构

```
output/
  reports/
    verification_report.json   # 完整报告：检测核对、候选评分、逐帧遮挡表、局部/全量比对
    summary.json               # 教师复核摘要：逐片段结论、不达标帧、版本变化项
  evidence/
    seg_<i>_<标签>.ppm          # 代表帧证据图（绿=关键区域，红=最优字幕，黄=次优，青=视线方向）
  snapshot/
    manifest.json              # 种子、参数版本哈希、逐片段参数版本
    frames.npy                 # 帧阵列快照（字节复现核对）
    segments/seg_<i>.json      # 逐片段结论与全部候选评分明细
    evidence/                  # 证据图快照副本
```

快照整体替换写入：先写临时目录再原子替换，读回时校验参数版本哈希，
版本变化会在 `summary.json` 的 `version_changes` 中逐片段列出，不会拼接新旧片段。

## 核验逻辑要点

- **样本生成**：`signmath/datasynth.py`，`np.random.default_rng(seed)` 驱动，
  同种子两次生成逐字节一致；手部真值仅用于交并比核对与遮挡部位标注，
  不参与候选字幕矩形计算。
- **关键区域定位**：`signmath/detection.py`，背景差 + 相邻帧差阈值分割，
  连通域剔除散粒噪声，取外接矩形；以真值交并比（容差 0.80）核对，输出逐帧位移。
- **片段聚合**：`signmath/segments.py`，严格按标签起止帧切片，
  输出并集外接框、最大/均值位移与跨画面高度比例。
- **候选与评分**：`signmath/subtitles.py`，覆盖全部允许位置 × 字号档，
  输出重叠面积/比例与基于观看距离、像素点距、字幕行高的等效跳动角。
- **达标判定**：`signmath/assessment.py`，最优候选零重叠且跳变角不超过
  1.2° 才达标；不达标时输出全部不达标帧、遮挡部位（指尖/掌根）、超阈值项与整改建议，
  并对片段级结论与逐帧遮挡表做自洽断言。
- **局部/全量重排**：`signmath/layout.py`，局部只重算修订片段及相邻片段，
  其余沿用已有排布；随后与全量重排逐帧比对最优候选与遮挡判定，
  任何不一致都带帧号与两侧差异项上报，禁止静默采用某一侧。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

覆盖：矩形交并比、固定种子字节确定性、定位交并比与位移、人工构造的
压指尖/手势外遮挡样本、候选枚举完整性、局部与全量重排逐帧一致、
人为分叉的负向比对、快照整体替换与版本变化识别。
