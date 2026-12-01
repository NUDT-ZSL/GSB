# artguard —— 户外金属雕塑年度巡检本地处理内核

仅依赖 **Python 3.10+ / NumPy / Pillow**（HTTP 服务、CLI、JSON 持久化、测试均用标准库）。
所有样本、位姿真值、损伤与背景演员均由固定种子生成器在本地产出，无需网络或外部数据集。

## 一键验收

```bash
pip install -r requirements.txt          # 环境已具备 numpy / Pillow 时可跳过
bash scripts/acceptance.sh               # 自检 + 单测 + 生成两批数据 + 确定性对拍
                                         # + 全量处理 + 真值独立验收 + 局部重算 + HTTP 冒烟
```

成功结束时打印 `ACCEPTANCE_OK`，退出码 0；配置/参数错误退出码 2，运行期业务失败退出码 1。

## 目录与模块

```
artguard/
  codes.py        统一业务码（E_MISSING_FILE/E_POSE/E_KEYPOINT/E_DELTA/E_RECORD_VERSION…）与中文说明
  geometry.py     作品坐标系、相机约定、基础体素网格、局部变形、射线求交
  model.py        7 个部件 / 3 个材料容差分区 / 35 个带彩色标靶的表面关键点
  render.py       确定性软件渲染（z-buffer、金属着色、天空地面阴影、类别标签、掩码 PNG）
  generate.py     固定种子巡检照片 + 内外参真值 + 关键点真值 + 行人/树木掩码生成器（两遍稳健损伤选点）
  imgutil.py      图像读写、灰度、形态学、8 连通域
  features.py     Harris 角点、归一化补丁描述子、Lowe 匹配、本质矩阵 RANSAC 核验
  markers.py      高饱和彩色标靶检测、加权亚像素质心、置信度过滤
  pose.py         DLT(PnP, Hartley 归一化) + RANSAC + LM 精化；匹配不足/共线退化 → E_POSE
  segment.py      几何投影覆盖 + z-buffer 部件归属 + RGB GMM 外观精修 + 遮挡/不完整判定与掩码落盘
  keypoints.py    多视 DLT 三角化 + LM 精化 + 异常视角迭代剔除；单视射线兜底；偏差/超差计算
  regions.py      超差关键点按部件+空间聚类 → 候选损伤区域、统计、超差倍数、优先级排序
  store.py        JSON 记录持久化、schema 版本校验、基准坐标逐字段一致、按点/部件/批次查询
  pipeline.py     全量编排与局部重算（子集/部件展开、局部 vs 全量逐点比对，不一致 → E_DELTA）
  api.py          标准库 ThreadingHTTP 接口与统一错误信封
  cli.py          generate / run / recompute / query / serve / verify / selftest
  verify.py       读取真值的独立验收（独立投影核算、位姿误差、偏差/超差、掩码 IoU/排除、重算一致性）
  selftest.py     不依赖数据集的合成自检
tests/test_artguard.py  11 项单元/集成测试（含小型端到端）
scripts/acceptance.sh    端到端验收脚本
scripts/http_smoke.py    HTTP 接口冒烟客户端
```

## 数据集布局（生成器产物）

```
datasets/<batch>/
  photos/view_00.png ... view_06.png     巡检照片（内核运行期输入）
  camera.json                            相机内参 K / 分辨率（所有视角同一固定焦距）
  model/artwork_model.json               分区几何模型、材料容差、关键点名义坐标与标靶颜色
  manifest.json                          数据集清单
  truth/                                 ★ 真值独立目录，相机运动估计运行期禁止读取 ★
    poses/view_XX.json                   每张照片内外参真值（K/R_wc/C）
    keypoints.json                       关键点本次作品坐标真值、名义坐标、损伤调度
    masks/ped_view_XX.png                背景行人类别掩码
    masks/tree_view_XX.png               树木类别掩码
    masks/labels_view_XX.png             全类别标签图（部件序号 1..7 / 90 树 / 91 行人）
    generator.json                       种子、场景、损伤、每视图检测数
```

同一 `(seed, scenario)` 重复生成的全部文件（图像与真值）逐字节一致（验收脚本用 `diff -r` 与
`verify` 内的重生成哈希比对双重确认）。

## 典型工作流

```bash
# 1) 生成上一次（基准，无损伤）与本次（含种子损伤 + 背景演员 + 遮挡视角）
python3 -m artguard generate --seed 20250101 --out datasets/baseline --scenario baseline
python3 -m artguard generate --seed 20261202 --out datasets/current  --scenario current

# 2) 首次提交基准批次（自动建立关键点基准坐标）
python3 -m artguard run --inspection datasets/baseline --store runs/store \
    --batch-id baseline --role baseline

# 3) 处理本次巡检（自动与基准比对、输出候选损伤区域）
python3 -m artguard run --inspection datasets/current --store runs/store \
    --batch-id current --role auto

# 4) 基于真值的独立验收（含确定性重生成比对；加 --skip-determinism 可跳过）
python3 -m artguard verify --current datasets/current --baseline datasets/baseline \
    --store runs/store --batch current

# 5) 局部重算：指定关键点子集或部件范围（只重算受影响点/部件，并与全量逐点比对）
python3 -m artguard recompute --store runs/store --batch current \
    --keypoints KP-008,KP-031,KP-019
python3 -m artguard recompute --store runs/store --batch current --parts P03

# 6) 历史回查
python3 -m artguard query --store runs/store --batches
python3 -m artguard query --store runs/store --regions --batch current
python3 -m artguard query --store runs/store --keypoint KP-019
python3 -m artguard query --store runs/store --part P03
python3 -m artguard query --store runs/store --batch current

# 7) 本地 HTTP 服务
python3 -m artguard serve --store runs/store --host 127.0.0.1 --port 8765
```

## HTTP 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/health` | 健康检查 |
| GET | `/api/batches` | 批次列表（配准/超差/区域计数） |
| GET | `/api/batches/<id>` | 批次完整记录（位姿、偏差、分割、区域） |
| GET | `/api/regions?batch=<id>` | 候选损伤区域（默认最新批次，按优先级排序） |
| GET | `/api/keypoints/<kp_id>?batch=<id>` | 单关键点记录或跨批次历史 |
| GET | `/api/parts/<part_id>/history` | 部件下关键点与区域历史 |
| GET | `/api/baseline` | 当前基准关键点坐标 |
| POST | `/api/inspections` | 提交巡检目录：`{"inspection_dir": "...", "batch_id": "...", "role": "auto|baseline|inspection"}` |
| POST | `/api/recompute` | 局部重算：`{"batch_id": "...", "keypoints": ["KP-001"], "parts": ["P03"]}` |
| POST | `/api/generate` | 辅助：固定种子生成数据集 |

错误统一返回：

```json
{"ok": false, "error": {"code": "E_POSE", "message": "配准失败：……", "details": {...}}}
```

业务码：`E_MISSING_FILE`（缺文件/目录，404）、`E_BAD_CONFIG`（配置错误，CLI 退出码 2）、
`E_BAD_REQUEST`（参数无效，400）、`E_POSE`（匹配不足/几何退化，422，该照片标记 failed 且无位姿）、
`E_KEYPOINT`（关键点/部件越界，422）、`E_DELTA`（局部与全量偏差不一致并定位具体点，409）、
`E_RECORD_VERSION`（记录格式版本不兼容，409）、`E_INTERNAL`（500）。

## 关键业务约定

- **位姿估计不读真值**：运行期输入只有照片、`camera.json` 内参与 `model/artwork_model.json`；
  `truth/` 仅供生成核对与 `verify` 验收。
- **配准失败照片**：记录 `status=failed / business_code=E_POSE / pose=null`，不使用默认位姿；
  其检测到的关键点不进入三角化与超差判定。
- **偏差判定**：仅采用配准成功视角下、多视三角化且重投影质量达标的关键点；单视射线点仅留档。
  偏差量级为作品坐标系下相对上次巡检基准坐标的欧氏距离，与材料分区容差比较，
  `exceed = delta_m > tolerance_m`，超差倍数 `ratio = delta_m / tolerance_m`。
- **候选区域**：超差关键点按部件归属、部件内 0.6 m 空间聚类；输出偏差 min/max/mean/rms、
  容差依据、最大/平均超差倍数与 `P1/P2/P3` 优先级，按超差倍数与最大偏差排序。
- **局部重算**：按关键点子集/部件范围展开，只重算受影响点；同时全量重算作为参照逐点比对
  （容差 `1e-9 m` 与超差标签），不一致即 `E_DELTA` 并给出具体关键点。
- **持久化版本**：`runs/store/format.json` 与每条记录带 `schema_version`；当前支持 v1，
  遇到更高/缺失版本抛 `E_RECORD_VERSION` 拒绝读取。基准坐标以 JSON 浮点原文存取，
  重载后与写入逐字段一致（验收含位级相等检查）。
- **分割**：估计位姿下逐部件 z-buffer 投影给出覆盖与深度归属；RGB GMM 外观精修剔除投影区内
  行人/树木等外来遮挡，标靶检测作为强前景锚点；记录每部件分离依据、像素统计、遮挡比例与
  `incomplete` 标记；部件掩码严格约束在几何投影内，背景演员不并入部件。

## 测试与自检

```bash
python3 -m artguard selftest          # 合成数学/业务码/存储版本/E_DELTA 自检
python3 -m unittest discover -s tests  # 11 项单元 + 小型端到端
```

`artguard verify` 以固定种子真值独立核算：位姿旋转/平移误差、独立投影重投影、
两批真值坐标的偏差与超差标记、区域统计排序、掩码 IoU 与行人/树木排除、不完整标记、
局部/全量逐点一致、越界业务码与生成确定性。
