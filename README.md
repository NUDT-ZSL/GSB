# 公共艺术展厅失焦估计与分层重对焦工具

本项目在单机 Linux/Python 3 环境中完成固定种子巡检照片的生成、逐帧逐深度层失焦半径估计、可切换焦点合成、焦点扫描诊断、版本化缓存续算和验收审计。全部计算只依赖 NumPy，不调用外部服务，也不依赖真实照片。

## 快速开始

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt

# 生成 16 帧样例，跑完整流水线、逐像素全量对比和验收审计
python3 -m art_refocus demo --out work/demo

# 注入第 4、11 帧的半径参数错配，验证跃变/错配帧检出
python3 -m art_refocus demo --out work/demo_bad --inject-mismatch 4,11

# 追加中断续算和“单焦点 + 单帧掩码修改”的局部重算核验
python3 -m art_refocus audit \
  --sequence work/demo/inputs/sequence \
  --camera work/demo/inputs/camera.json \
  --focus work/demo/inputs/focus_candidates.json \
  --out work/demo/run \
  --deep-checks
```

`demo` 默认使用种子 `20261206`、16 帧、`240x180`，输出目录结构见下文。也可以用等价的分步命令：

```bash
python3 -m art_refocus generate --out work/data --seed 20261206 --frames 16
python3 -m art_refocus run \
  --sequence work/data/sequence \
  --camera work/data/camera.json \
  --focus work/data/focus_candidates.json \
  --out work/run --seed 20261206 --verify-full
python3 -m art_refocus audit \
  --sequence work/data/sequence \
  --camera work/data/camera.json \
  --focus work/data/focus_candidates.json \
  --out work/run
```

## 数据协议

### 序列清单

`sequence/manifest.json` 按帧号列出帧文件，并记录相机与焦点配置指纹：

```json
{
  "schema_version": 1,
  "seed": 20261206,
  "frame_count": 16,
  "camera_fingerprint": "...",
  "focus_signature": "...",
  "generation": {
    "width": 240,
    "height": 180,
    "layer_names": ["foreground", "glazed_subject", "background"],
    "layer_depths": [0.18, 0.52, 0.86],
    "truth_kernel": "gaussian",
    "refocus_kernel": "disk"
  },
  "frames": [{"frame_id": 0, "file": "frame_0000.npz"}],
  "injected_mismatch_frames": []
}
```

### 帧文件

每个 `frame_XXXX.npz` 至少包含：

| 字段 | 形状/类型 | 含义 |
|---|---|---|
| `frame_id` | 标量整数 | 帧号；必须与清单一致且唯一 |
| `image` | `H x W x 3 float32` | 已混合的巡检照片 |
| `depth_masks` | `H x W x L float32` | 前景/主体/背景深度掩码，逐像素和为 1 |
| `layer_depths` | `L float32` | 各深度层的归一化深度 |
| `layer_names` | `L unicode` | 层名，用于材质族标定选择 |
| `radius_truth` | `L float32` | 内嵌解析高斯失焦半径真值（像素） |
| `radius_applied` | `L float32` | 实际合成所用半径；可用于标注上游错配 |
| `focus_depth` | 标量 float | 该帧拍摄对焦深度 |
| `focus_candidates_json` | 字符串 | 内嵌焦点候选 JSON |
| `focus_signature` | 字符串 | 焦点候选稳定哈希 |
| `camera_fingerprint` | 字符串 | 相机内参稳定哈希 |
| `mask_version` | 字符串 | 掩码内容与层深度哈希 |
| `valid_mask` | `H x W bool` | 生成时的基础有效区 |

### 相机与焦点配置

`camera.json` 包含 `camera_id`、`width`、`height`、`fx`、`fy`、`cx`、`cy` 及可选畸变参数 `k1/k2/p1/p2`。`focus_candidates.json` 示例：

```json
{
  "layer_depths": [0.18, 0.52, 0.86],
  "layer_names": ["foreground", "glazed_subject", "background"],
  "candidates": [
    {"id": "focus_foreground", "depth": 0.18, "target_layer": 0},
    {"id": "focus_glazed_subject", "depth": 0.52, "target_layer": 1},
    {"id": "focus_background", "depth": 0.86, "target_layer": 2}
  ]
}
```

## 算法流程

1. **输入校验**：按帧号建索引，检查文件、尺寸、相机指纹、层深度/层名、焦点候选、掩码和半径真值。重复帧号、缺失文件、尺寸冲突等条目写入 `validation_report.json` 后跳过，不中断整批。
2. **清晰度响应与半径反演**：在每层掩码的纯层核心区计算多个尺度的高通局部对比度、边缘梯度能量及相邻尺度梯度比。前景/主体/背景按深度角色选用对应材质族回归模型，输出原始半径、可信标记和可供合成使用的钳制半径。
3. **高斯标定审计**：用多类人工纹理和已知高斯半径生成标定曲线，检查单调性、偏差方向、跨纹理离散度和斜率压缩；输出不可信尺度区间。落入区间的估计标为不可信，并在进入合成前钳制到最大连续可信区间。
4. **分层重对焦**：目标层用 Richardson-Lucy 反卷积恢复，其他层按“目标半径相对输入半径的增量”施加圆盘核扩散。按深度掩码和焦点亲和度归一化层间权重，输出权重、过渡掩码和逐焦点图像序列。目标层清晰度增益封顶为 3 倍，避免反卷积过冲。
5. **焦点扫描**：固定每一深度层，沿按深度排序的焦点候选计算清晰度曲线；同时统计相邻候选跃变、时序清晰度跃变、半径偏差和上游半径参数错配。只有“上游半径错配”或“时序跃变 + 估计超差”进入参数错配帧清单，普通诊断跃变列为质量警告。
6. **增量缓存**：估计键由图像哈希、掩码版本、层信息、估计器版本和标定指纹组成；合成键额外包含焦点候选、半径结果和合成版本。单焦点修改只重算该焦点在各帧的合成，单帧掩码修改只重算该帧的估计和全部焦点合成；旧版本记录保留。
7. **续算与全量核验**：每个缓存对象原子落盘并记录版本元数据。删除任意对象后重跑只计算缺失项；输出与强制全量重算逐像素比较，给出首个差异帧号、焦点、像素坐标、数值及一致性结论。

## 输出目录

```text
run/
├── validation_report.json          # 接收/拒收记录与拒收原因
├── valid_masks.npz                  # 接收帧有效区和逐层可用核心区
├── frame_index.json                 # 帧号→文件/掩码版本/层深度的估计索引
├── radius_estimates.npz            # 帧号×层号对齐的估计、真值、偏差、可信标记、特征
├── radius_estimates.txt
├── radius_bias_report.json/.csv    # 逐层偏差清单和上游错配提示
├── calibration.json
├── calibration_curves.npz          # 各材质族标定曲线、可信区间、模型系数
├── refocus/<focus_id>/
│   ├── frame_XXXX.png              # 可直接查看的展陈画面
│   ├── transition_XXXX.png         # 层间过渡掩码灰度图
│   ├── sequence.npz                # float32 图像、权重、过渡掩码、焦点参数
│   └── index.json
├── focus_scan_report.json/.txt     # 焦点曲线、跃变、超差帧和展陈一致性
├── frame_diagnostics.txt           # 按帧查看半径、目标清晰度、背景扩散量、标记
├── incremental_comparison.json/.txt
├── recompute_scope_report.json     # 局部重算范围与依赖关系核验
├── audit_report.json/.txt
├── run.json
├── cache/                          # 版本化估计/合成对象及索引
└── cache_manifest.json
```

`audit_report.json` 给出以下验收结论：

- 半径估计中位/平均绝对偏差、可信覆盖率；
- 各材质族标定单调性与最大偏差；
- 目标层清晰度提升比例、背景高频扩散控制比例；
- 注入错配帧的命中、漏检和误报；
- 缓存/增量结果与全量重算是否逐像素一致；
- 推荐的展陈焦点候选。

## 修改焦点候选或掩码

修改焦点候选时，推荐同步帧内嵌元数据；也可保留原内嵌元数据，校验会接受同 ID 配置覆盖并记录告警：

```bash
python3 -m art_refocus mutate-focus \
  --sequence work/data/sequence \
  --focus work/data/focus_candidates.json \
  --candidate-id focus_glazed_subject \
  --depth 0.57

# 只改配置、不改帧内嵌元数据时加 --config-only；校验会接受并记录告警，
# 配置值优先，仍会按焦点依赖关系只重算受影响帧
python3 -m art_refocus mutate-focus \
  --sequence work/data/sequence \
  --focus work/data/focus_candidates.json \
  --candidate-id focus_glazed_subject \
  --depth 0.57 --config-only

python3 -m art_refocus mutate-mask \
  --sequence work/data/sequence \
  --frame-id 3 \
  --layer-index 1 \
  --delta 0.035

python3 -m art_refocus run \
  --sequence work/data/sequence \
  --camera work/data/camera.json \
  --focus work/data/focus_candidates.json \
  --out work/run \
  --changed-focus-id focus_glazed_subject \
  --changed-mask-frame 3 \
  --verify-full
```

也可单独运行深检：

```bash
python3 -m art_refocus verify-resume \
  --sequence work/data/sequence --camera work/data/camera.json \
  --focus work/data/focus_candidates.json --out work/run

python3 -m art_refocus verify-incremental \
  --sequence work/data/sequence --camera work/data/camera.json \
  --focus work/data/focus_candidates.json --out work/run
```

## 测试

```bash
pytest -q
```

自动测试覆盖固定种子逐位复现、坏条目拒收不中断、解析半径偏差、标定单调性与失效区间、重对焦清晰度/背景控制、注入错配帧命中、局部重算依赖范围、续算结果与全量逐像素一致。

## 环境与限制

- 已在 Linux/WSL Ubuntu、Python 3.14、NumPy 2.5 上运行；代码要求 Python 3.10+、NumPy 1.26+。
- 半径估计以高斯模糊为解析真值，重对焦输出使用圆盘核扩散；两者是故意区分的估计模型与展陈扩散模型。
- 当目标层在输入帧中已经接近清晰时，清晰度增益约为 1，不会为了追求数值而过度锐化。
- 当某层输入模糊半径本身大于焦点候选所需半径时，该非目标层保留已有模糊，不额外反卷积；这避免背景高频能量回升。
