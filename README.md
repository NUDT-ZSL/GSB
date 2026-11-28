# 防震减灾科普馆：地震波-场地-结构响应互动引擎

本项目把“分层场地射线到时 → 土层传递函数与基础输入运动 → 多自由度结构逐步积分 → 波场快照/响应曲线对照”串成一条确定性、可复核的本地处理链。工程可直接在 Linux / WSL Ubuntu 上运行，Flask 接口供互动展项读取与触发参数变更。

## 快速启动

```bash
python3 -m pip install -r requirements.txt
python3 scripts/generate_sample.py
python3 -m flask --app app run --host 127.0.0.1 --port 5000
```

健康检查与工程列表：

```bash
curl http://127.0.0.1:5000/api/health
curl http://127.0.0.1:5000/api/projects
curl http://127.0.0.1:5000/api/projects/seismic-exhibit-demo
```

运行测试：

```bash
pytest -q
```

## 目录结构

```text
seismic_exhibit/
  models.py         输入解析、内部模型、字段级业务校验、切片归位
  travel_time.py    直射 Snell 射线、界面临界头波、界面到时闭合
  amplification.py  分层传递函数、阻抗/阻尼累积、基础输入运动
  structure.py      Newmark 平均加速度法、层间位移角、到时诊断
  snapshots.py      波场快照、波前几何、响应曲线对照标注
  engine.py         全量计算、依赖感知局部重算、全量一致性核验
  service.py        工程状态与参数变更服务
  web.py            Flask API
scripts/
  generate_sample.py  固定种子确定性样本生成器
samples/
  demo_project.json   由上述生成器生成的唯一演示样本
tests/               校验、物理链路、局部重算、边界与 API 测试
```

## 输入模型

样本字段如下（节选）：

```json
{
  "schema_version": "1.0",
  "project_id": "seismic-exhibit-demo",
  "site": {
    "layers": [
      {
        "id": "L1",
        "top_depth": 0.0,
        "thickness": 10.03,
        "vs": 194.5,
        "density": 1810.0,
        "damping": 0.04
      }
    ]
  },
  "source": {
    "x": 43.47,
    "depth": 28.45,
    "magnitude": 6.2,
    "amplitude": 0.022,
    "dominant_frequency_hz": 3.4,
    "rise_time": 0.055,
    "decay_time": 0.62
  },
  "grid": {"x_min": -100, "x_max": 100, "nx": 101, "z_min": 0, "z_max": 69.62, "nz": 65},
  "building": {
    "foundation": {"x": 0.0, "depth": 0.0},
    "damping_ratio": 0.05,
    "floors": [
      {"level": 1, "mass": 410000.0, "story_stiffness": 2.55e8, "story_height": 3.6}
    ]
  },
  "time": {
    "dt": 0.005,
    "duration": 3.2,
    "alignment_tolerance": 0.02,
    "slices": [{"id": "T01", "time": 0.02}]
  }
}
```

必填字段缺失、非数值、非有限值或业务约束不满足时不会被默认值修补，而是返回可定位字段的业务错误。例如：

```json
{
  "ok": false,
  "error": {
    "code": "SITE_LAYER_THICKNESS_NON_POSITIVE",
    "field": "site.layers[1].thickness",
    "message": "土层厚度必须大于 0"
  }
}
```

主要错误码：

- `SITE_LAYER_THICKNESS_NON_POSITIVE` / `SITE_LAYER_VS_NON_POSITIVE`
- `SITE_LAYER_DEPTH_DISCONTINUITY` / `SITE_FIRST_LAYER_TOP_NOT_ZERO`
- `BUILDING_FLOOR_STIFFNESS_MISSING` / `BUILDING_FLOOR_STIFFNESS_NON_POSITIVE`
- `TIME_SLICE_OUT_OF_RANGE` / `TIME_SLICE_ID_DUPLICATE`
- `GRID_Z_EXCEEDS_SITE_DEPTH` / `SOURCE_DEPTH_OUT_OF_SITE`
- `PROJECT_NOT_FOUND` / `SNAPSHOT_NOT_FOUND`

切片允许乱序输入：解析后按 `time` 稳定排序，同时返回 `TIME_SLICE_ORDER_REORDERED`、`TIME_SLICE_LARGE_GAP` 或 `TIME_SLICE_DUPLICATE_TIME` 序列异常。越出 `[0, duration]` 的切片会直接拒绝。

## 数值处理链

1. **射线到时**：对震源到任意深度采样点/基础，逐层累积斜路径。直射支路通过水平慢度二分满足 Snell 参数在各层界面连续；对更深高速层增加界面临界头波支路；再以“界面到时 + 同横向位置垂向传播”的合法路径闭合数值边界，保证层界两侧到时连续。
2. **土层放大**：沿震源到基础的垂向路径，按各层阻抗 `Z=ρVs` 累积界面透射系数，并按 `exp(-ω ζ h / Vs)` 累积阻尼衰减；频率响应在震源主频处给出基础运动放大系数。基础位于地表时计入自由表面因子 2。
3. **基础输入运动**：因果脉冲严格在射线首次抵达基础时刻之后开始。基础输入、幅值极值时间和结构响应时间轴都使用 `event_origin_seconds`。
4. **结构响应**：以楼层质量、层间刚度组成剪切型 MDOF，Rayleigh 阻尼由结构阻尼比和前两阶模态确定，使用 Newmark 平均加速度法积分。响应起始时刻采用射线到达基础的连续时刻，诊断同时报告首个离散激励样本偏差。
5. **快照对照**：每个切片给出二维波场强度、左右波前位置、层界采样几何、基础波前与同时间戳的楼层位移/层间位移/层间位移角。

## 局部重算

`ProjectEngine.update()` 根据参数依赖关系选择全量或局部路径，并在返回的 `recompute` 中明确说明：

- 场地密度/阻尼变化：到时场完全复用，重新计算传递函数、基础输入与结构响应有效区段。
- 场地速度/层厚或震源位置变化：按射线几何依赖重建到时场；早于受影响最小到时的波场切片直接复用。
- 源波形（震级、幅值、主频等）变化：到时场复用，波场强度与基础输入重算。
- 楼层质量/刚度/阻尼变化：波场与基础输入复用，仅结构响应重算。
- 网格或积分时间轴变化：属于不可切分全局依赖，回退全量重算并在 `recompute.reason` 标注。

基础输入前缀在首次有效样本前严格为零，因此结构积分可从可信前缀状态续算。局部结果需与全量结果逐点一致：

```bash
curl -X POST http://127.0.0.1:5000/api/projects/seismic-exhibit-demo/verify-recompute
```

返回 `all_checks_passed: true` 时，旅行时场、基础到时、放大时程、楼层位移、层间位移角与所有快照字段均和全量重算逐点一致。

## 边界处理

- **震源恰在层界面**：向浅部传播使用上层速度，向深部使用下层速度；放大路径在界面分割为上下两段，界面零厚度不增加走时。
- **震源/建筑位于横向边缘**：波场只显示域内一侧，`left_clipped` / `right_clipped` 明确标注裁切；不做反射、镜像或周期延拓。
- **显示边界对起始时刻的影响**：基础到时使用无界径向射线解，不依赖显示网格裁切，因此边界几何退化对结构响应起始时刻影响为 `0 s`。

这些策略会出现在结果 `boundary_handling` 和 `/diagnostics` 中。

## Flask API

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 服务健康检查 |
| GET | `/api/projects` | 工程列表 |
| GET | `/api/projects/<id>` | 工程摘要、当前结果来源与到时对齐状态 |
| GET | `/api/projects/<id>/result` | 全量结果；`?include_fields=1` 同时包含快照矩阵 |
| GET | `/api/projects/<id>/travel-times` | 网格/径向到时与基础射线 |
| GET | `/api/projects/<id>/responses` | 基础输入、楼层位移、层间位移、层间位移角 |
| GET | `/api/projects/<id>/snapshots` | 全部快照几何与时间基准 |
| GET | `/api/projects/<id>/snapshots/<slice_id>` | 单切片波场矩阵、波前与响应对照 |
| GET | `/api/projects/<id>/comparisons` | 每切片快照/曲线共用时间轴标注 |
| GET | `/api/projects/<id>/diagnostics` | 到时、结构起始与边界诊断 |
| POST | `/api/projects/<id>/changes` | 触发参数变更，默认走局部重算 |
| POST | `/api/projects/<id>/full-recompute` | 强制全量重算 |
| POST | `/api/projects/<id>/verify-recompute` | 局部结果对全量结果逐点核验 |

参数变更示例：

```bash
curl -X POST http://127.0.0.1:5000/api/projects/seismic-exhibit-demo/changes \
  -H 'Content-Type: application/json' \
  -d '{
    "changes": [
      {"path": "source.depth", "value": 31.0},
      {"path": "site.layers[2].vs", "value": 410.0}
    ],
    "verify": true,
    "include": "result"
  }'
```

也可使用嵌套对象：

```bash
curl -X POST http://127.0.0.1:5000/api/projects/seismic-exhibit-demo/changes \
  -H 'Content-Type: application/json' \
  -d '{"patch": {"source": {"depth": 30.0}}}'
```

变更接口顶层与结果内部均返回 `result_source: "full" | "local"`，并给出复用/重算切片清单、受影响深度范围、结构续算索引和依赖说明。相同工程未发生参数变化时，重复 GET 请求返回完全一致的结果。

## 确定性样本

样本只能由仓库内生成器生成：

```bash
python3 scripts/generate_sample.py --seed 20261129 \
  --output samples/demo_project.json
```

生成器使用 `numpy.random.default_rng(seed)`，并将仓库解析到时函数算出的 `expected.base_arrival_s` 写入样本供自检。相同种子和代码生成的文件逐字节相同。
