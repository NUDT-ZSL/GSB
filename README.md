# 本地虚拟演播室包装渲染内核

一个只依赖 **NumPy + Python 标准库（含 `sqlite3`）** 的本地、可反复运行的多语种
演播室大屏与图文包装渲染内核。它从确定性样本生成器读入包装工程，产出逐帧程序化
背景纹理、图文合成画面、可读性对比度清单、局部重算一致性报告以及 SQLite 检查点。

## 运行环境

- Linux / WSL Ubuntu，Python 3.10+
- 依赖：`numpy`（纹理分形叠加、覆盖率缓冲）；其余仅标准库

```bash
python3 -m pip install numpy
```

## 快速开始

```bash
# 端到端示例：全量生成、两类修订重算、拒绝回滚、预算拒绝、检查点恢复
python3 run_demo.py

# 真实 SIGKILL 强制终止后的恢复演示
python3 crash_recovery_demo.py

# 测试套件
python3 -m pytest tests/ -q
```

运行后在 `out/` 下得到 PNG 画面与 JSON 报告：

| 文件 | 内容 |
| --- | --- |
| `f0_background.png` / `f0_composed.png` | 背景纹理与图文合成画面 |
| `f0_path_revised.png` | 路径修订后的合成画面 |
| `readability_report.json` | 各语种对比度等级、阈值、不达标位置 |
| `annotation_report.json` | 自交、孔洞方向、越界等路径规则标注 |
| `skin_revision_report.json` | 受影响纹理块清单与逐像素一致性 |
| `path_revision_report.json` | 受影响语种等级转移与可读性翻转 |
| `rejection_report.json` | 被拒修订的整数业务码与原因 |
| `budget_report.json` | 超出每线程内存预算的纹理块 |
| `recovery_report.json` / `crash_recovery_report.json` | 重启恢复一致性 |
| `checkpoint.sqlite` / `crash_checkpoint.sqlite` | 已提交包装状态检查点 |

## 模块结构

- `studio_render/rand.py`：基于 SplitMix64 的计数器式随机内核，随机量只由
  `(纹样种子, 层级索引, 帧号, x, y)` 哈希得到，无共享可变 PRNG 流。
- `studio_render/texture.py`：色板 + 渐变 + 分形噪声（value/gradient、多层 fBm、
  区域遮罩），按纹理块纯函数生成，并给出每块内存预算估算与分层影响块集合。
- `studio_render/raster.py`：二次/三次贝塞尔展平、缠绕数与奇偶填充、4×4 子像素
  覆盖率、孔洞与自交规则标注、安全区裁切。
- `studio_render/text.py`：不依赖系统字体的确定性矢量字形（拉丁 5×7 位图字体 +
  按码点哈希的其它语种字形），多语种单语字幕布局与越界尾部坐标。
- `studio_render/contrast.py`：sRGB 线性化、WCAG 相对亮度与对比度比、按字号阈值
  （大字 3:1、小字 4.5:1）判定 AAA/AA/AA_large/fail，安全区外尾部同样参与。
- `studio_render/composite.py`：覆盖率 alpha 合成与确定性半进位取整。
- `studio_render/revisions.py`：修订字段校验、业务码、皮肤/分层依赖分析、路径平移。
- `studio_render/checkpoint.py`：SQLite 事务式提交，未提交修订不落盘。
- `studio_render/engine.py`：线程池并行、按块坐标定序组装、全量/局部重算、
  对比度转移与恢复核验。
- `studio_render/sample_gen.py`：固定主种子的样本工程（皮肤、贝塞尔路径、多语种
  文案、含合法与非法修订条目）。

## 业务要求落点

1. **确定性纹理**：计数器哈希 + 纯函数块渲染，同种子同帧逐像素一致，与块次序、
   线程调度无关（见 `tests/test_determinism.py`）。
2. **矢量光栅化**：Q/C 贝塞尔、孔洞、nonzero/evenodd、自交与孔洞方向标注，
   完全越界元素零墨色并标注（`tests/test_raster.py`）。
3. **可读性清单**：输出语种、文案、字号、越界位置与对比度数值，长文案尾部纳入
   判定（`tests/test_contrast.py`）。
4. **皮肤/种子修订**：按分层区域圈定受影响块，仅重算这些块，再与全量重算逐像素
   比对，报告受影响块与不一致像素数（`tests/test_revisions.py`、
   `tests/test_skin_seed_recompute.py`）。
5. **路径修订**：仅重绘受影响图文元素，输出每语种等级转移与可读性翻转条目。
6. **拒绝与回滚**：未知字段/越界层级/未知元素/越界帧/错序基线返回整数业务码
   1001–1005，原因写入 stderr，工程对象不被半更新污染。
7. **SQLite 检查点**：仅显式提交落盘；`crash_recovery_demo.py` 用真实 `SIGKILL`
   证明重启后恢复到最近提交且像素一致。
8. **并行与预算**：固定并发度下线程池并行、按坐标定序合成；超预算块以业务码 1007
   拒绝并记录；不同并发度输出逐像素一致。

## 整数业务码

| 码 | 含义 |
| --- | --- |
| 0 | 成功 |
| 1001 | 引用未知皮肤字段 |
| 1002 | 纹样层级越界 |
| 1003 | 路径元素 ID 不存在 |
| 1004 | 帧号越界 |
| 1005 | 修订基线版本错序 |
| 1006 | 修订条目结构非法 |
| 1007 | 纹理块超出每线程内存预算 |
