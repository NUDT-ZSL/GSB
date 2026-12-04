木偶戏数字化工程师为一套肘部关节动画教学演示准备蒙皮管线：木偶分段网格的大臂与前臂在绑定姿态下贴合良好，但关节大角度扭转时线性混合蒙皮的画面出现明显体积塌陷，部分顶点权重之和不为1，另有个别顶点引用已从骨骼层级移除的关节。教学设计师需要逐帧查看变形网格，判断该动作能否进入课堂演示，并区分塌陷来自权重异常还是线性蒙皮本身的扭转缺陷。

任务环境与准备：
准备 Python 运行环境，安装 NumPy 用于矩阵运算与逐顶点形变计算。
在 WSL Ubuntu 工作目录中从零建立项目，运行入口接受固定种子与塌陷阈值参数，样本由内置生成器产生，无需外部数据集或网络服务。

业务要求：
1. 实现固定种子的木偶样本生成器，产出带绑定姿态的分段网格（顶点、三角面片与绑定法线）、关节影响权重表、骨骼父子层级与逐帧关节旋转和平移，并内嵌若干解析可算的刚体旋转检验用例作为真值参照。
2. 由骨骼父子层级与逆绑定矩阵计算每帧每根骨骼的世界变换及蒙皮矩阵，组装成蒙皮矩阵调色板；层级中出现环或缺失父关节时返回 E_HIER 并指出环上关节。
3. 对每个顶点汇总其多根骨骼影响的权重并归一化，记录原始和与缩放因子；识别权重全零、出现负权重及引用不存在关节的退化顶点，生成带顶点编号与原因码的清单，且这些顶点不参与后续形变。
4. 按调色板与归一化权重逐帧执行线性混合蒙皮，输出变形后的顶点位置与用蒙皮矩阵上三角变换并归一化的法线；退化关节权重按回退规则重新分配后仍缺失影响的顶点按绑定姿态保留。
5. 在相邻两关节形成大角度扭转的顶点集合上，计算相对绑定姿态的体积比与截面周长比作为塌陷指标，按可配置阈值标记塌陷顶点，并输出逐帧塌陷顶点数与最大塌陷比。
6. 对塌陷区域施加双四元数蒙皮补偿，按线性混合与双四元数两种结果逐顶点比对位置偏差、体积比改善量，标注改善为正或为负的顶点并统计补偿是否引入新的穿出绑定包围盒的顶点。
7. 当关节旋转或阈值改变后，只重算受波及帧的调色板与形变，并核验其与全量重算逐顶点一致；未受影响帧复用已提交结果而不重算。
8. 输出逐帧变形网格、权重退化清单、塌陷标记与双四元数补偿前后对照诊断，作为教学设计师判定动作可用性的依据，并保留源样本标识使结果可按固定种子复现。

验收：
核验刚体旋转用例的蒙皮位置、权重归一化与退化清单、扭转样本的塌陷标记及双四元数补偿的体积改善量，并确认局部重算与全量重算逐顶点一致。

---

## Implementation

This repository now contains a from-scratch NumPy implementation. No external
mesh, dataset, or network service is used. The built-in generator is seeded by
`--seed`; the source sample ID is a stable hash of the generator version, seed
and geometry parameters and is repeated in every diagnostic artifact.

### Environment and run

```bash
python3 -m pip install -r requirements.txt
python3 main.py --seed 20260214 --collapse-threshold 0.80 --output-dir artifacts/elbow_demo
```

The same entry point is available as a module:

```bash
python3 -m puppet_skinning --seed 20260214 --collapse-threshold 0.80
```

Useful options:

- `--frames N`: number of animation frames (default 9, from 0° through 180° twist)
- `--twist-max-deg DEG`: maximum forearm twist angle
- `--ring-vertices N`: vertices per cross-section ring
- `--no-obj`: skip per-frame OBJ exports
- `--strict-degenerate`: freeze every flagged degenerate vertex at bind pose;
  the default policy keeps repaired fallback weights so requirement 4 can be
  demonstrated while still excluding flagged vertices from collapse statistics

### Modules

- `puppet_skinning/generator.py`: deterministic tube/puppet mesh, weights,
  hierarchy, frame poses, intentionally removed joints, and four analytic
  rigid-rotation truth cases.
- `puppet_skinning/hierarchy.py`: parent/child world transforms, inverse-bind
  skinning matrices, palette assembly, and `E_HIER` cycle/missing-parent
  diagnostics.
- `puppet_skinning/weights.py`: raw-sum/scale-factor reporting, normalization,
  zero/negative/missing-joint reason codes, fallback repair, and bind-pose
  fallback for vertices with no surviving influence.
- `puppet_skinning/skinning.py`: vector-free per-vertex LBS and dual-quaternion
  skinning. Normals use the upper-left 3×3 block of the skinning matrix and are
  normalized.
- `puppet_skinning/metrics.py`: ring area/perimeter and local slice volume
  ratios, configurable collapse flags, DQS position/volume comparison, and
  bind-AABB escape counting.
- `puppet_skinning/pipeline.py`: frame cache, one-frame pose invalidation,
  metric-only threshold updates, and bitwise local-vs-full recompute checks.
- `puppet_skinning/reporting.py`: manifest, weight lists, per-frame JSON/OBJ,
  NPZ arrays, diagnostics and a human-readable `summary.md`.

Quaternions are scalar-first `[w, x, y, z]`; homogeneous transforms are 4×4
column-vector matrices. Frame rotations and translations are absolute local
joint values, not deltas from bind.

### Weight policy

The raw table intentionally contains vertices whose positive weights sum to a
value other than 1, a negative influence, an all-zero entry, and influences on
joints absent from the hierarchy. Normalization records `raw_sum`,
`normalization_scale`, repaired/applied positive sum and the final normalized
influences for every vertex.

Reason codes are:

- `E_WEIGHT_ZERO_SUM`
- `E_WEIGHT_NEGATIVE`
- `E_WEIGHT_MISSING_JOINT`
- `E_WEIGHT_NONFINITE`

Missing-joint influences use an explicit valid fallback target when one is
declared; otherwise they are redistributed proportionally over the remaining
valid influences. If no valid positive influence remains, the vertex is kept at
its bind pose. Flagged vertices are excluded from collapse-metric eligibility.
`weights_normalization.json` separately records the repaired weights and the
weights actually used for deformation.

### Artifacts

The CLI writes:

- `manifest.json`: sample ID, seed, threshold, hierarchy, rings, frame list,
  rigid-case status, weight policy, acceptance checks.
- `weights_degenerate.json`: vertex number, reason codes, raw weights,
  invalid/negative joints, fallback action.
- `weights_normalization.json`: raw sums, scale factors, normalized weights,
  actual deformation weights.
- `rigid_cases.json`: per-case analytic error against closed-form truth.
- `diagnostics.json`: per-frame collapse count, max collapse severity, minimum
  volume/perimeter ratio, DQS improvement labels, bbox escapes.
- `incremental_recompute.json`: affected/reused frame lists and local-vs-full
  recompute evidence.
- `frames/frame_XXX.json`, `frames/frame_XXX_lbs.obj`,
  `frames/frame_XXX_dqs.obj`: per-frame deformed mesh and palette.
- `deformed_meshes.npz`: all LBS/DQS positions, normals, collapse masks and
  DQS diagnostics for downstream inspection.
- `summary.md`: classroom-facing diagnostic table.

### Tests

```bash
python3 -m unittest discover -s tests -v
```

The tests cover quaternion/dual-quaternion math, hierarchy cycles and missing
parents, analytic rigid rotations, weight normalization and reason codes,
bind-pose fallback, normals, collapse thresholds, DQS improvement, bbox escapes,
single-frame invalidation, threshold-only updates, artifact serialization and
fixed-seed reproducibility.
