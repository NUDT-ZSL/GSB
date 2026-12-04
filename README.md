# 大口径反射镜面形检测与像质评价系统

本机 Python 程序：沿每条光线与镜面求交、积分光程差、渲染成像路径与
像差分布，并给出可核对的像质指标（泽尼克系数、斯特列尔比），
作为镜面是否需要返修的依据。样本由程序内固定种子生成器产出，
不依赖外部测量文件或网络资源。

## 环境

- Python 3 + NumPy + Pillow（数值计算与预览图写出）
- SQLite（标准库 `sqlite3`，无需额外数据库服务）

## 模块结构（`mirror_inspect/`）

- `config.py` — 光学系统配置、参数注入校验（非法值返回 `E_PARA` 并记录
  参数快照）、随波长与采样数声明的容差（`opd_tol` / `zernike_tol` 等）
- `generator.py` — 确定性测量生成器：解析面形（低频球差项 + 中频正弦
  环带 + 随机高频正弦噪声）、误差网格、视场光线束；同步产出逐光线
  解析光程差真值、泽尼克系数理论值与斯特列尔比理论值；
  同种子重复生成逐字节一致
- `surface.py` — 镜面几何模型：误差网格双线性插值 + 解析名义抛物面，
  角点梯度插值法线；固定步进 + 二分求交（与网格块遍历顺序无关），
  越界/无解/退化返回 `E_GEOM`
- `tracer.py` — 反射追迹与光程积分：反射定律追迹到参考球面
  （球心为理想高斯像点），逐光线 OPD 与相位；单条异常按光线粒度
  降级，不中断整批
- `zernike.py` — Noll 归一化泽尼克基、密采样投影（理论值）与散射点
  最小二乘拟合、去活塞/倾斜 RMS、Marechal 斯特列尔比
- `render.py` — 离屏渲染：三维光路视角（焦斑、各视场光线路径、按面形
  误差着色的镜面网格）+ 逐像素相位误差分布图（梯度显著区域标注
  关键像差区域）；重复渲染逐像素一致，参数快照随图保存
- `incremental.py` — 增量重算与全量对照：面形区域修改按受影响网格块
  定位失效光线（含 1 块余量），只重算这些光线与对应像素；主光线基准
  变化引起的活塞项按视场解析平移；波长变化走相位重标定、焦距变化
  走整体重算；逐光线/逐像素与全量比对并列出偏差归因
- `db.py` — SQLite 持久化：运行、逐光线结果、泽尼克系数、像质指标、
  渲染记录（含 sha256）、错误记录、面形修正版本（追加保留旧版本）
- `pipeline.py` — 检测主流程编排与解析真值核验
- `cli.py` — 命令行入口

## 用法

```bash
# 生成确定性测量数据与真值（mirror_grid.npy / truth.json / config.json）
python3 -m mirror_inspect.cli generate --seed 42 --out data/run1

# 完整检测：追迹 + 拟合 + 渲染 + 入库 + 真值核验
python3 -m mirror_inspect.cli run --seed 42 --out data/run1 --db results.db

# 增量重算：修改网格区域 / 改波长 / 改焦距，并与全量对照
python3 -m mirror_inspect.cli incremental --seed 42 \
    --region 200 200 260 260 --delta 5e-8 --out data/run1 --db results.db
python3 -m mirror_inspect.cli incremental --seed 42 \
    --new-wavelength 550e-9 --out data/run1 --db results.db

# 按镜面编号回看历史检测记录
python3 -m mirror_inspect.cli history --mirror-id MIRROR-001 --db results.db
```

## 验收

```bash
python3 run_acceptance.py
```

覆盖：生成器逐字节确定性、光程差/泽尼克/斯特列尔比与解析真值核验、
重复渲染逐像素一致、增量重算（区域修改/波长/焦距）与全量一致、
非法参数返回 `E_PARA`、坏光线返回 `E_GEOM` 且整批不中断、
历史检测回看与修正版本追加。
