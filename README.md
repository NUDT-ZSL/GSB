# 考古探方群体运动推演内核

本地可反复运行的多记录员群体运动推演系统：从固定种子确定性生成探方场景，逐帧
计算目标吸引力、记录员互斥力、地层/器物滑动避让力与队形保持力，在速度上限与
加速度约束下合成下一帧速度与位置，检测碰撞与脱队事件，持久化到 SQLite，并提供
绑定本地回环地址的 Flask 俯视交互视图与两次重放一致性校验。

## 环境准备

```bash
python3 -m pip install -r requirements.txt   # numpy / Flask / pytest，sqlite3 为标准库
```

## 目录结构

```
crowd_sim/
  geometry.py     # 向量/多边形/圆几何：有符号间隙、最近点、外法向
  scene.py        # 数据模型、固定种子确定性生成、JSON 读写、非法输入校验
  forces.py       # 目标吸引力、互斥力、障碍滑动避让、队形保持力
  events.py       # 碰撞与脱队事件检测、同帧排序、全局编号
  simulator.py    # 逐帧推演：力合成、加速度/速度裁剪、子步积分、硬约束
  database.py     # SQLite 持久化与按记录员/事件/帧回查
  replay.py       # 两次独立重放比对、局部调整后重算
  verification.py # 验收：安全间距、障碍不侵入、事件一致性、重放一致性
  web/            # Flask API + 俯视画布（原生 JS，无构建步骤）
scripts/acceptance.py  # 一键验收脚本
tests/                    # 单元测试
data/                     # 场景 JSON 与 SQLite 数据库（运行后生成）
```

## 力学模型

- 目标吸引力：沿目标方向，期望速度随接近距离在到达减速区内线性减小，避免冲过折返。
- 记录员互斥力：两两距离小于避让半径之和时按反比平方衰减，多邻近求和后截断最大
  排斥力；子步积分再叠加等质量位置硬解与相向速度消除，保证不互相穿越。
- 障碍滑动避让：地层多边形与器物圆不可通行；进入影响区后沿最近表面法线产生排斥力，
  并叠加带记忆的切向绕行分量（绕行侧首次贴近时确定后保持恒定），贴边滑行而不卡死或
  穿越。位置硬约束始终把单位保持在避让半径之外，指向内部的法向速度被重定向为切向滑行。
- 队形保持力：支持松散圆形与单列队列，按标识排序固定槽位；以期望间距与实际密度
  自适应权重，并在接近各自记录点时线性释放，末端让位于目标吸引力。
- 运动学约束：期望速度先按角向转向预算与纵向变速预算裁剪到加速度允许增量，再裁剪
  最大速度；帧末对壁面重定向后的速度再次兜底裁剪，严格满足两项约束。
- 确定性：全部计算仅依赖 NumPy 纯函数，无随机数参与；同种子同输入逐帧完全可复现。

## 命令行用法

```bash
# 1. 生成固定种子场景
python3 -m crowd_sim.main generate --seed 20261203 --scene data/scene.json

# 2. 运行推演并写入 SQLite
python3 -m crowd_sim.main run --scene data/scene.json --db data/simulation.db --label seed-run

# 3. 完整验收（安全间距/障碍/事件/重放）
python3 -m crowd_sim.main verify --scene data/scene.json

# 4. 两次独立重放并比对逐帧输出
python3 -m crowd_sim.main replay --scene data/scene.json

# 5. 启动本地 Flask 视图（仅绑定回环地址）
python3 -m crowd_sim.main serve --scene data/scene.json --db data/simulation.db --port 5050

# 或一键验收
python3 scripts/acceptance.py data/scene.json
```

## 非法输入处理

`validate_scene` 聚合全部错误后一次性抛出 `SceneValidationError`，每条错误定位到具体
记录员、器物或地层边界，推演器在初始化与每帧推进前都会校验，非法输入直接拒绝推进。
覆盖：越界坐标、非有限数值、避让半径为负、最大速度/加速度非正、目标点或初始位置位于
障碍内部、记录员初始重叠、多边形顶点不足或越界、障碍半径非正、队形参数非法等。

## 事件与回查

- 碰撞：两两距离严格小于避让半径之和，记录帧、时刻、双方标识、位置、实际距离与阈值。
- 脱队：记录员距队伍中心超过队形参考半径（几何半径与实际平均半径取大）的容忍倍数。
- 同一帧事件按记录员标识排序，事件编号全局唯一递增，可按事件编号或时刻回查触发依据。
- SQLite 表：`runs`、`frames`、`agent_states`（含完整力分量 JSON）、`events`，
  支持按记录员标识/事件编号回看任一帧位置、速度、力来源与判定距离。

## Flask 视图与 API

打开 `http://127.0.0.1:5050/` 可见俯视画布：探方边界、地层多边形、器物圆、记录员
位置与速度向量、期望队形轮廓，并高亮碰撞（红）与脱队（黄）事件。支持帧步进/播放、
按记录员或事件编号查询、局部参数调整重算、两次重放一致性确认。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/scene` | 场景模型 |
| GET | `/api/runs` | 全部推演记录 |
| POST | `/api/run` | 运行推演并入库 |
| GET | `/api/frame/<frame>` | 某帧全部单位状态与事件 |
| GET | `/api/agent/<id>` | 按记录员回查（可带 `frame`） |
| GET | `/api/event/<id>` | 按事件编号回查判定依据 |
| GET | `/api/events` | 事件清单（可按 `kind` 过滤） |
| GET | `/api/replay` | 两次重放一致性比对 |
| POST | `/api/recompute` | 局部调整后重算（非法调整返回 400） |

## 测试

```bash
python3 -m pytest tests/ -q
```

覆盖确定性生成、非法输入定位与拒绝、互斥力求和截断、安全间距与障碍不侵入、
速度/加速度约束、事件排序与编号、SQLite 持久化回查、两次重放一致、局部调整重算。
