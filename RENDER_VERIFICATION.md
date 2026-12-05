# 街区变迁叠加展示线：渲染核验程序

本目录实现了一套仅依赖 Python 3 与 NumPy 的本地、确定性渲染核验链路，用于判断玻璃展柜高光、天井水面焦散、小光源边缘亮度和多版本光照配置是否可用于展陈。

## 环境准备

```bash
bash scripts/setup_env.sh
# 或使用已有 Python：
python3 -m pip install -r requirements.txt
```

已验证环境：Python 3.14、NumPy 2.5.5；程序不依赖 GPU、PIL、Matplotlib 或外部渲染服务。

## 一键复核

```bash
bash scripts/run_pipeline.sh
```

该脚本会生成固定种子场景、运行平衡 MIS 主版本和 BSDF 偏重反例版本、重放主版本、比较版本并运行测试。

也可以分步运行：

```bash
python3 generate_scene.py --output generated
python3 run_render_check.py run --scene generated/street_scene.json --config generated/config_v001_balanced_mis_depth4.json --version v001_balanced_mis_depth4 --force
python3 run_render_check.py replay --version v001_balanced_mis_depth4
python3 run_render_check.py compare --a v001_balanced_mis_depth4 --b v002_bsdf_heavy_depth2
python3 -m unittest discover -s tests -v
```

## 代码结构

- `generate_scene.py`：固定种子生成玻璃三角网格、水面高度场、面/球面光源、相机弧和解析锚点。
- `gsb_render/validation.py`：配置占比、深度范围、光源/材质引用与首个越界字段校验。
- `gsb_render/scene.py`：场景编译、基元清单、水面法线场和表面注册表。
- `gsb_render/geometry.py`：相机射线、三角网格、高度场和球面矢量化求交。
- `gsb_render/bsdf.py`：折射率、粗糙度、Fresnel、漫反射与粗糙介质 lobe BSDF/PDF/能量。
- `gsb_render/sampling.py`：BSDF、光源、余弦半球三类采样、PDF 与平衡启发式 MIS 权重。
- `gsb_render/tracer.py`：有限深度矢量批次路径追踪、多轮累积和每像素方差。
- `gsb_render/analytic.py`：球面光源解析辐照度、矩形光源求积、平面镜虚像参考和解析参考图。
- `gsb_render/caustics.py`：玻璃折射/水面反射焦散的分层积分、高斯沉积、连通域和峰值误差。
- `gsb_render/controlled.py`：纯镜面、纯漫反射、小立体角焦散三类对照场景和方差表。
- `gsb_render/metrics.py`：MAE/NMAE/RMSE、方差偏差、分区域统计和收敛判定。
- `gsb_render/pipeline.py`：记录目录、全部产物、独立参考器调用、结论与版本清单。
- `reference_tracer.py`：同目录独立编写的参考路径追踪器，不导入 `gsb_render`。

## 版本记录产物

每个版本位于 `records/versions/<version>/`，包含场景基元清单、解析参考表、逐路径 MIS 权重、策略贡献、逐视角辐照度/方差图、不可信像素清单、焦散区域、独立参考结果、区域误差、收敛曲线、对照方差、结论和带哈希的 `render_record.json`。

重放结果写入 `records/replay/<version>/replay_check.json`，并在原版本目录写入 `replay_verification.json`；同一版本重放的辐照度图和方差图使用 `np.array_equal` 逐像素核对。

## 失败约定

配置或场景错误不会进入渲染落盘阶段。CLI 捕获 `VerificationError` 后写入 `artifacts/last_diagnostic.json`，并向 stderr 输出 JSON 业务码：

- `2 WEIGHT_SUM_INVALID`：采样占比和不为 1 或字段越界。
- `3 DEPTH_OUT_OF_RANGE`：追踪深度不在 `[1,8]`。
- `4 MISSING_LIGHT`：场景或焦散族引用不存在光源。
- `5 MISSING_MATERIAL`：基元引用不存在材质。
- `6 SCENE_SCHEMA_INVALID`：JSON/字段/schema 错误。
- `7 RECORD_ALREADY_EXISTS`：版本记录已存在且未指定 `--force`。
- `8 REPLAY_MISMATCH`：重放数组不一致。
- `9 REFERENCE_TRACER_FAILED`：独立参考器运行失败。
- `10 OUTPUT_WRITE_FAILED`：输出写入失败。

校验在暂存目录中完成；只有全部产物和清单成功后才原子改名为正式版本目录，因此失败不会用半成品覆盖既有辐照度图。
