# 交通标志遮挡与夜间可视性评估工具

仅依赖 Python 标准库与 NumPy。样本由固定种子生成器本地生成，不依赖外部数据。

## 快速开始

```bash
pip install -r requirements.txt
python -m roadsign.cli run-all            # 生成样本 + 全量分析 + 验收核对
```

## 子命令

- `generate --seed 20261206 --out data`：生成固定种子路段样本（分层高度场
  base/cutwall/vegetation/total、标志、视线采样点、光照与夜间参数），
  并将坡度/遮挡/解析亮度真值写入 `data/manifest.json`。
- `analyze --data data --out out`：逐像素晕渲与自阴影掩膜、逐标志通视判定
  （首个遮挡物坐标与类型）、夜间可见等级与低于阈值清单、处置建议，
  输出 `out/results.json` 与诊断视图 `out/diagnostic_view.png`。
- `adjust --data data --sign 3 --height 3.5 [--ra 520]`：单标志调整后按依赖
  关系局部重算，并与全量重算逐像素/逐标志比对，输出受影响标志/地形块清单
  与首个分歧位置（`out_adjust/adjust_report.json`）。
- `view --data data --sign 3 --out out/view.png`：诊断视图，晕渲底图叠加标志
  （按夜间等级着色）、遮挡物（品红）与所选标志视线（蓝=通视，红=受阻），
  并在终端打印该标志的遮挡来源与所用阈值项。
- `verify --data data`：验收核对（固定坡向坡角晕渲方向、解析直线遮挡首个
  遮挡物位置、逆反射系数翻倍的亮度/可见距离量级、局部与全量重算一致性）。

## 测试

```bash
python -m unittest discover -s tests -v
```
