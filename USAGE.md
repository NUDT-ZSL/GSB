# 底片扫描修复与编码评估管线

离线、确定性、无外部服务的本地管线。固定整数种子生成合成底片扫描图与解析真值，
完成色温/暗角校正、JPEG/PNG/WebP 编码对比、块效应/振铃/色带定位、
分区阈值分级与回退，并把结论原子写入本地 SQLite。

## 环境

```bash
python3 -m pip install -r requirements.txt   # numpy + Pillow；sqlite3 为标准库
```

## 目录

- `samples/`：固定种子生成的底片 PNG（`*_neg.png`）、解析真值（`*_truth.npz`）与 `manifest.json`。
- `out/`：校正图、三类残差图、对比表、失真清单、分级表、`film_archive.db` 与运行摘要。
- `filmarchive/`：管线源码；`tests/`：测试套件。

## 命令

```bash
# 仅生成确定性样本
python3 -m filmarchive.cli generate --repo . --count 3 --seed 20260101

# 执行完整管线（生成 -> 校正 -> 编解码 -> 定位 -> 分级回退 -> 落盘）
python3 -m filmarchive.cli run --repo . --count 3

# 按底片/用途回查；阈值版本与当前不一致时 stale_threshold=true
python3 -m filmarchive.cli review --repo . --sample sample_000 --purpose publish

# 非法输入防护自检（输出 E_ 业务码，退出码 2）
python3 -m filmarchive.cli validate candidate|threshold|truth

# 测试
python3 -m pytest tests/ -q
```

## 模块与业务要求对应

1. 确定性样本：`filmarchive/generator.py`。固定种子产出通道增益、径向暗角
   `V(r)=1-k r^2`、高斯颗粒、中性灰块与五分区掩码，manifest 声明尺寸 240x320、位深 8、块 8。
2. 校正与残差：`filmarchive/correction.py`。中性灰块联合拟合通道增益（G 归一）与暗角系数，
   残差分解为色温偏色残留、暗角补偿不足、不可建模颗粒项，三项之和严格等于总残差。
3. 编解码对比：`filmarchive/codec.py` + `metrics.py`。记录体积、逐像素误差、分块 PSNR/SSIM，
   PNG/WebP 无损为参照基准（PSNR=inf、SSIM=1）。SSIM 另附朴素独立实现交叉验证。
4. 失真定位：`filmarchive/artifacts.py`。块效应只取 8px 周期网格线段；振铃只在高对比边缘
   过冲；色带只在暗部渐变等值化。三类坐标集合强制互斥，绝不混类。
5. 分级：`filmarchive/grading.py`。归档/发布两套分区阈值，输出 preferred/second/qualified/rejected
   与触发分区；同一组合允许跨用途结论不同。
6. 回退：同格式更高质量档位，在触发分区验证 PSNR/SSIM 回到阈值内，否则标 `no_fallback_available`。
7. 持久化：`filmarchive/storage.py`。整事务写入，回查按底片/用途过滤，旧阈值版本结论显式标 stale。
8. 边界防护：`filmarchive/validation.py` + `errors.py`。尺寸不匹配 `E_SHAPE_MISMATCH`、
   参数越界 `E_PARAM_OUT_OF_RANGE`、缺分区 `E_THRESHOLD_MISSING_ZONE`、增益真值缺失
   `E_MISSING_GAIN_TRUTH`，均非零退出且不产生部分写入。

## 关键输出文件

- `out/comparison_table.csv`：格式/参数/体积/全局与分区分块 PSNR、SSIM 一一对应。
- `out/artifacts.csv`、`out/sample_*_artifacts.json`：带图像坐标、分区、失真类型的清单。
- `out/verdicts.csv` 与 SQLite `verdicts` 表：两种用途分级、拒绝原因、回退验证。
- `out/sample_*_residual_{color,vignette,unmodeled,total}.png`：四类残差可视化。
