# 工程与报告格式

## 目录结构

固定种子工程由 `manifest.json` 作为入口。相对路径均相对于清单文件所在目录。

```text
project/
  manifest.json
  reference.png
  observed.png
  kernel_params.json
  kernel_truth.npy
  regions.json
```

PNG 为单通道灰度。8 位保存为 Pillow `L`；16 位保存为 `I;16` 对应的 16 位 PNG。像素值范围为 0..255 或 0..65535。

## manifest.json

```json
{
  "schema_version": "1.0",
  "project_id": "psf-gaussian-16bit-n0.0200-20261129",
  "seed": 20261129,
  "bit_depth": 16,
  "images": {
    "reference": "reference.png",
    "observed": "observed.png",
    "reference_sha256": "...",
    "observed_sha256": "..."
  },
  "noise": {
    "level": 0.02,
    "sigma_normalized": 0.02,
    "sigma_code": 1310.7,
    "snr_db": 27.68,
    "seed": 20261146,
    "version": "noise-n0.0200-b16-v1-1129"
  },
  "kernel": {
    "type": "gaussian",
    "params_file": "kernel_params.json",
    "truth_file": "kernel_truth.npy",
    "version": "kernel-gaussian-s2.35-n21-v1-1129"
  },
  "annotations": "regions.json",
  "tolerances": {
    "global": {
      "psnr_db_min": 18.5,
      "ssim_min": 0.55,
      "edge_sharpness_min": 0.45
    },
    "region_overrides": {
      "R_LINES": {
        "psnr_db_min": 16.5,
        "ssim_min": 0.65,
        "edge_sharpness_min": 0.40
      }
    },
    "kernel": {
      "size_min": 7,
      "size_max": 35,
      "support_area_min": 5,
      "support_area_max": 700,
      "area_ratio_min": 0.35,
      "area_ratio_max": 3.0,
      "similarity_min": 0.58,
      "mse_max": 0.018,
      "angle_tolerance_deg": 7.0,
      "angle_stability_max_deg": 12.0
    }
  }
}
```

字段约定：

- `noise.level`：归一化高斯噪声 σ，即 σ 除以满量程。`sigma_code = level * (2^bit_depth - 1)`。
- `noise.sigma_normalized`：若存在，必须与 `level` 一致。
- `noise.sigma_code`：若存在，必须与 `level` 和声明位深一致。
- `noise.snr_db`：可选的满量程信噪比诊断值。
- `kernel.version`、`noise.version`、`annotations.version` 和每个区域的 `version` 共同决定增量重算范围。

装载器也兼容若干常见别名，例如 `images.blurred`、`blurred_image`、`kernel_file`、`truth_kernel_file` 和 `regions_file`；固定种子生成器始终写出上述规范字段。

## kernel_params.json

高斯核：

```json
{
  "schema_version": "1.0",
  "type": "gaussian",
  "size": 21,
  "shape": [21, 21],
  "sigma": 2.35,
  "angle_deg": 0.0,
  "support_threshold": 0.01,
  "version": "kernel-gaussian-s2.35-n21-v1-1129",
  "truth_file": "kernel_truth.npy",
  "design_tolerance": {
    "size_min": 7,
    "size_max": 35,
    "support_area_min": 5,
    "support_area_max": 700,
    "similarity_min": 0.58,
    "mse_max": 0.018,
    "angle_tolerance_deg": 7.0,
    "angle_stability_max_deg": 12.0
  }
}
```

运动核将 `sigma` 替换为 `length`，并可包含 `thickness`：

```json
{
  "type": "motion",
  "size": 21,
  "shape": [21, 21],
  "length": 17,
  "thickness": 0.9,
  "angle_deg": 28.0,
  "support_threshold": 0.01,
  "version": "kernel-motion-l17-a28.0-n21-v1-1129"
}
```

`angle_deg` 为图像显示坐标中从 `+x` 逆时针的方向，折返到 `[0, 180)`。`size` 可为单个奇数边长，`shape` 可为 `[height, width]`。

## regions.json

```json
{
  "schema_version": "1.0",
  "image_shape": [512, 512],
  "version": "annotations-20261129-v1",
  "fiducials": [
    {"id": "F00", "x": 20, "y": 28, "polarity": "bright"}
  ],
  "regions": [
    {
      "id": "R_EDGE",
      "name": "edge_and_slant",
      "bbox": [272, 56, 472, 184],
      "bbox_convention": "x0,y0,x1,y1 (x1/y1 exclusive)",
      "kind": "edge",
      "kernel_sensitive": true,
      "evaluate": true,
      "version": "r_edge-v1"
    }
  ],
  "region_dependencies": {
    "kernel": ["R_EDGE"],
    "noise": ["R_EDGE"]
  }
}
```

- `bbox` 原点为左上角，`x1`、`y1` 不含。
- `kernel_sensitive=false` 的区域仅做噪声抑制，核版本变化时可复用缓存。
- `evaluate=false` 的区域可参与恢复但不进入验收清单。
- `fiducials` 是观测图中的孤立点源坐标；估计器不读取参考图像素值。

## report.json

顶层字段：

| 字段 | 说明 |
| --- | --- |
| `status` | `ok`、`degraded` 或 `rejected` |
| `inputs` | 图像路径、尺寸、位深、哈希、噪声和版本 |
| `validation` | 校验结果、异常和受影响区域 |
| `noise_assessment` | 估计前噪声/位深影响说明 |
| `kernel.estimation` | 核类型、尺寸、方向、支撑域、点源统计 |
| `kernel.truth_comparison` | 相似度、MSE、角度误差、尺寸/面积检查 |
| `kernel.trusted` | 核是否可信 |
| `kernel.untrusted_reasons` | 不可信原因代码列表 |
| `deconvolution` | 正则参数、求解次数、终止判据和区域求解记录 |
| `incremental` | 受影响/复用区域、背景是否重算、变化参数 |
| `regions` | 逐区域指标、门限、检查和结论 |
| `failed_regions` | 未达标区域及逐指标超出量 |
| `indeterminate_regions` | 无确定性结论区域及原因 |
| `saturation` | 饱和簇、坐标和受影响区域 |
| `diagnostics` | 残差/核诊断文件索引 |
| `summary` | 通过、失败、不确定区域计数和总体验收结论 |
| `hashes` | 恢复数组、恢复 PNG、残差和估计核哈希 |

区域状态示例：

```json
{
  "id": "R_EDGE",
  "bbox": [272, 56, 472, 184],
  "metrics": {
    "psnr_db": 23.4,
    "ssim": 0.56,
    "edge_sharpness": 0.52,
    "edge_sharpness_applicable": true
  },
  "tolerances": {
    "psnr_db_min": 22.0,
    "ssim_min": 0.55,
    "edge_sharpness_min": 0.48
  },
  "checks": {
    "psnr_db": true,
    "ssim": true,
    "edge_sharpness": true
  },
  "status": "pass",
  "passed": true,
  "failures": []
}
```

对最小门限指标，失败时 `excess` 与 `shortfall` 均为 `threshold - value` 的正数，表示低于设计门限的超出量；`unit` 为 `dB` 或 `ratio`。

## 指标定义

### PSNR

```text
MSE = mean((reference - restored)^2)
PSNR = 10 log10(1 / MSE)   # MSE=0 时报告 99 dB
```

### SSIM

11×11 均匀窗，边界反射填充，`C1=(0.01)^2`，`C2=(0.03)^2`：

```text
SSIM = mean( ((2 ux uy + C1)(2 cov_xy + C2))
             / ((ux^2 + uy^2 + C1)(var_x + var_y + C2)) )
```

### 边缘锐度

```text
G = Sobel magnitude
mask = G_reference >= max(percentile(G_reference > 0, 90), 0.015)
edge_sharpness = mean(G_restored[mask]) / mean(G_reference[mask])
```

若边缘像素少于 8，`edge_sharpness_applicable=false`，该指标不参与判定。

## 错误码

| 错误码 | 典型字段 | 含义 |
| --- | --- | --- |
| `MANIFEST_MISSING` | `manifest` | 找不到 `manifest.json` / `project.json` |
| `JSON_FORMAT_INVALID` | `manifest` 或具体文件字段 | JSON 语法错误 |
| `IMAGE_MISSING` | `images.reference` / `images.observed` | 图像不存在 |
| `IMAGE_READ_FAILED` | 图像字段 | Pillow 无法读取 |
| `IMAGE_CHANNEL_UNSUPPORTED` | 图像字段 | 不是单通道灰度图 |
| `IMAGE_SIZE_MISMATCH` | `images.observed.shape` | 参考图与观测图尺寸不同 |
| `BIT_DEPTH_MISSING` | `bit_depth` | 未声明位深 |
| `BIT_DEPTH_UNSUPPORTED` | `bit_depth` | 非 8/16 位 |
| `BIT_DEPTH_RANGE_MISMATCH` | `images.*` / `images.*.data_range` | 声明位深与文件表示或数据范围不一致 |
| `NOISE_PARAM_MISSING` | `noise` / `noise.level` | 缺少噪声对象或等级 |
| `NOISE_PARAM_INVALID` | `noise.level` 等 | 噪声参数非数值、越界或 SNR 非法 |
| `NOISE_PARAM_INCONSISTENT` | `noise.sigma_code` | 噪声 sigma 与等级/位深不一致 |
| `ANNOTATION_MISSING` | `annotations` | 未指定标注文件 |
| `ANNOTATION_FORMAT_INVALID` | `regions[i]...` | 区域或点源结构错误 |
| `ANNOTATION_OUT_OF_BOUNDS` | `regions[i].bbox` | 区域/点源越界 |
| `ANNOTATION_SIZE_MISMATCH` | `annotations.image_shape` | 标注尺寸与观测图不同 |
| `KERNEL_FORMAT_INVALID` | `kernel.params_file...` | 核参数损坏；降级继续并标记区域 |
| `KERNEL_TRUTH_MISSING` | `kernel.truth_file` | 真值核不可用；跳过真值对照 |
| `BASELINE_STATE_MISSING` | `baseline_run.state` | 增量基线缺少 `state.json` |
| `BASELINE_STATE_INVALID` | `baseline_run.state` | 基线状态字段不完整 |

## state.json 与增量版本

`state.json` 至少包含：

```json
{
  "inputs": {
    "observed_sha256": "...",
    "reference_sha256": "...",
    "bit_depth": 16,
    "image_shape": [512, 512]
  },
  "versions": {
    "kernel": "kernel-gaussian-...",
    "kernel_parameter_type": "gaussian",
    "noise": "noise-...",
    "noise_level": 0.02,
    "annotations": "annotations-...",
    "regions": {"R_FLAT": "r_flat-v1"}
  },
  "kernel_estimated_sha256": "...",
  "background_path": "background.npy",
  "region_patches": {
    "R_FLAT": "region_patches/R_FLAT.npy"
  }
}
```

重算影响规则：

1. 观测图、位深、尺寸或噪声版本/等级变化：全部区域和背景重算。
2. 核版本、参数类型、估计类型或估计核哈希变化：只重算 `kernel_sensitive=true` 的区域。
3. 标注版本、区域版本、区域边界变化：重算对应区域。
4. 参考图哈希变化：恢复缓存可复用，但所有区域指标用新参考图重新判定。

局部区域使用与全量运行完全相同的局部窗口、FFT 尺寸、边界模式、核和正则参数，因此复用未受影响区域后，`restored.npy` 与独立全量重算逐像素相同。
