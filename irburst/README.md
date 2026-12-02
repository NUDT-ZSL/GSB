# 红外夜间连拍处理台（irburst）

本机可反复运行的红外触发相机连拍整理工具。仅依赖 NumPy 与 Pillow，
全部输出确定性可复现：同一固定种子重放，帧数据、关键帧与核验报告逐字节相同。

## 处理流程

1. **确定性生成**（`generator.py`）：固定种子产出多事件夜间灰度连拍，
   写入偏心暗角增益场、增益/噪声水平、解析兽类轮廓、逐帧整数位移真值、
   相机微抖真值，并把真值单独落盘为 `truth_manifest.json` 与掩码 PNG。
2. **平场校正**（`flatfield.py`）：事件内时间中位数背景 + 大尺度低通 +
   二次多项式拟合偏心径向增益，增益裁剪到真值峰值的 1.2 倍以内，逐帧平场
   除法；残余超阈值返回 `E_FLAT`（含帧号与残余量）。
3. **相位相关配准**（`registration.py`）：以无兽类静态背景板为参考，
   动物掩码羽化抑制后做相位相关，支持 `hann/hamming/rect` 窗与可配置
   上采样因子，零填充 FFT 给出 1/upsample 像素亚像素位移；越界返回 `E_REG`。
4. **残差分割与去拖影**（`composite.py`）：配准帧局部残差阈值化得到兽类
   掩码，背景多帧均值降噪，兽类只取最清晰单帧并锐化 + 残余暗角补偿，
   羽化合成关键帧；掩码与真值轮廓计算 IoU。
5. **片段归并**（`sequence.py`）：按相机编号与触发时刻归并，检测重复、
   回退与非单调跳变并按片段内单调递增修复，不可归并帧返回 `E_SEQ`。
6. **SQLite 持久化**（`storage.py`）：关键帧、掩码、片段索引版本化存储，
   按内容哈希复用未变化事件，新增/变化帧生成新版本且保留历史版本。
7. **诊断视图**（`diagnostics.py`）：每事件一张联系表，含逐帧对齐叠影、
   背景降噪图、掩码叠加与关键帧，并标注建议重拍/重新布点的帧。
8. **核验报告**（`verification.py`）：结构化 JSON 汇总配准精度、掩码 IoU、
   平场残余、片段一致性与关键帧可辨识度。

## 运行

```bash
python -m irburst --work-dir artifacts/demo
python -m irburst --work-dir artifacts/demo --strict   # 错误直接抛出
python -m pytest tests/ -q                              # 全部核验
```

## 输出目录

```
<work-dir>/
  dataset/frames/            # 连拍帧与静态背景板 PNG
  dataset/truth/             # 真值清单与逐帧轮廓掩码
  output/corrected/          # 平场校正后帧
  output/gain/               # 增益场 PNG 与拟合参数 JSON
  output/keyframes/          # 去拖影关键帧
  output/masks/              # 兽类目标掩码
  output/diagnostics/        # 诊断联系表
  output/verification_report.json
  irburst.db                 # 版本化 SQLite
```
