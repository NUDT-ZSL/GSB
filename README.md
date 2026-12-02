# 碳酸盐岩薄片孔隙—喉道连通性核验

本项目从固定种子生成含孔隙团块、细长喉道、方解石噪点、注入缺口与成片伪桥噪点的二值薄片掩膜，依次完成形态学去噪、单位宽骨架细化、骨架拓扑统计、真值连接表比对、断裂/伪连接归因、逐管路核验报告、诊断叠加图与分轮次快照追溯。

所有输入、输出、真值图和快照都保存在仓库本地目录，不访问网络或外部服务。运行依赖仅为 Python 3、NumPy 与 Pillow。

## 环境准备

```bash
python3 -m pip install -r requirements.txt
python3 --version
```

本项目已在 Python 3.14、NumPy 2.5、Pillow 13 下验证。

## 快速运行

仓库已保留默认样本的两轮结果。重新生成基准两轮并落盘：

```bash
python3 scripts/reproduce_demo.py
```

对一个新的薄片 ID 从首轮开始运行；随后把结构元素从 3×3 调整为 5×5：

```bash
python3 petro_cli.py run --sample-id CARB-CLI --round 1 --pretty
python3 petro_cli.py run --sample-id CARB-CLI --round 2 --analyze-se-scale 5 --pretty
```

查询历史、加载结论和逐管路对照：

```bash
python3 petro_cli.py history --sample-id CARB-001 --pretty
python3 petro_cli.py show --sample-id CARB-001 --round 1 --with-report --pretty
python3 petro_cli.py compare --sample-id CARB-001 --previous 1 --current 2 --pretty
```

若省略 `--round`，程序会在同一薄片的已有快照之后自动递增轮次；显式指定已存在的轮次会返回 `E_SNAPSHOT`，避免覆盖历史结论。

完整演示脚本等价于重新生成默认样本的两轮结果：

```bash
python3 scripts/reproduce_demo.py
```

## 命令入口

```text
python3 petro_cli.py generate [参数]
python3 petro_cli.py analyze --sample-id ID [--se-scale 奇数] [--round N]
python3 petro_cli.py run [参数] [--analyze-se-scale 奇数] [--round N]
python3 petro_cli.py history --sample-id ID
python3 petro_cli.py show --sample-id ID [--round N] [--with-report]
python3 petro_cli.py compare --sample-id ID [--previous N] [--current N]
python3 petro_cli.py validate-skeleton --mask MASK.png --skeleton SKELETON.png
```

生成器默认读取 `configs/default_sample.json`。常用覆盖参数如下：

```bash
python3 petro_cli.py generate \
  --sample-id CARB-DEMO \
  --width 480 --height 320 \
  --seed 20261203 \
  --noise-density 0.008 \
  --throat-width 9 \
  --gap T2:0.58:11
```

`--gap` 可重复使用，格式为 `THROAT:FRACTION:LENGTH`，或 `GAP_ID:THROAT:FRACTION:LENGTH`。

## 参数区间与错误码

| 字段 | 允许区间/约束 |
| --- | --- |
| `width`, `height` | 整数 `[240, 2048]`，且 `width * height <= 2,100,000` |
| `seed` | 整数 `[0, 2^32-1]` |
| `noise_density` | 数值 `[0.0, 0.05]` |
| `throat_width` | 整数 `[3, 31]` 像素 |
| `injection_gaps[].center_fraction` | 数值 `[0.10, 0.90]` |
| `injection_gaps[].length_px` | 整数 `[2, 31]` 像素 |
| `se_scale` | 奇数整数 `[3, 15]`，表示正方形结构元素边长 |

出错时 CLI 返回非零退出码并打印 JSON：

```json
{
  "ok": false,
  "error": {
    "code": "E_SE",
    "message": "se_scale must be an odd integer in [3, 15]",
    "field": "se_scale",
    "allowed": {"min": 3, "max": 15, "odd": true}
  }
}
```

- `E_PARAM`：尺寸、种子、噪点密度、喉道宽度或缺口参数越界，附 `field`。
- `E_SE`：结构元素尺度越界或为偶数，附允许区间。
- `E_SKELETON`：骨架越界或细化改变连通分量数，附越界像素 `[x,y]`。
- `E_SNAPSHOT`：快照不存在、轮次重复或缺少可比较轮次。

## 默认薄片与核验结论

默认样本 `CARB-001` 为 `480×320`，包含 6 个孔隙团块、3 条喉道和 3 条管路，噪点密度声明为 `0.008`，喉道宽 `9 px`。`T2` 在 `58%` 弧长处注入 `11 px` 缺口；`T1` 与 `T3` 之间注入了宽 `4 px` 的成片噪点桥。

首轮 `SE=3×3`：

- 开运算清除噪点 `1150` 像素、`443` 个噪点连通块；保留线状喉道 `4885 / 5057` 像素，保留率 `96.6%`。
- 骨架 `559` 像素、`3` 个连通分量、`8` 个端点、`2` 个分叉点；全部位于去噪掩膜内，且无新增孤立像素、无 `2×2` 厚块。
- 差异表：`R3/T2` 缺失连接；`T1-T3` 多余连接；T2 缺口两端各 1 个端点归属不符。
- 断裂 `BRK1` 位于 `(400.0, 169.5)`，归因为“原始掩膜缺口”；伪连接 `FC1` 位于 `(127.0, 109.0)`，归因为“噪点残留”。
- `R1`、`R2` 骨架连通但受 `FC1` 污染；`R3` 断裂。整体判定：**不可用于渗透率模拟**。

第二轮 `SE=5×5`：

- 残留噪点降为 `0`；`FC1` 消失，`closing_bridged_component_count=0`。
- `R1`、`R2` 变为 `CONNECTED_VALID` 且可用于模拟；`R3/T2` 仍因原始缺口断裂。
- 对照清单标出 `R1`、`R2` 的连通判定发生变化，并记录 `FC1` 被移除。
- 由于真实管路 `R3` 仍缺失连接，整体判定仍为 **不可用于渗透率模拟**。这说明放大结构元素解决了伪连接，但不能替代对原始薄片缺口的处理。

## 输出目录

```text
data/<sample_id>/
  mask.png                    # 生成器输出的含噪二值掩膜
  signal_truth.png            # 去掉缺口与噪点后的真值结构信号
  noise_only.png              # 注入噪点（散点、缺口半填、伪桥）
  injected_gap.png            # 注入缺口带
  truth_structure.png         # 真值结构图（孔隙/喉道/缺口）
  connections.json            # 孔隙—喉道连接关系表与几何真值
  manifest.json               # 参数、统计与可复算内容指纹

snapshots/<sample_id>/
  latest.json
  round_001/
    denoised_mask.png
    skeleton.png
    skeleton_stats.json
    component_mapping.json
    topology_diff.json
    topology_diff.csv
    discontinuities.json
    discontinuities.csv
    connectivity_report.json
    connectivity_report.csv
    metrics.json
    diagnostic_overlay.png
    comparison_to_previous.json
    snapshot.json
  round_002/
    ...
```

诊断叠加图中浅绿色为去噪掩膜、深蓝为单位宽骨架、橙色为分叉点、红色圈为断裂、洋红色圈为伪连接；细蓝/绿线为真值孔隙与喉道轮廓，供核对去噪是否伤及喉道走向。

## 核验口径

- 连通性按骨架 8 邻接计算；骨架路径长度按正交步长 1、对角步长 `sqrt(2)` 计算。
- 每个骨架连通分量根据骨架像素到真值喉道中心线的距离，映射到 `T1/T2/T3`；端点再映射到最近声明孔隙。
- 两条真值上不属于同一真值分量的喉道出现在同一骨架分量时，判为伪连接。
- 连接关系表声明连通、但骨架分裂为不同分量时，判为断裂；断裂位置取跨分量最近端点对的中点。
- 归因优先级：断裂落在注入缺口带内判为 `ORIGINAL_MASK_GAP`；真值结构连续但当前骨架断开判为 `SE_SCALE_INAPPROPRIATE`；其余噪点支撑判为 `NOISE_RESIDUE`。
- 核验报告严格为连接关系表的每条管路生成一条记录，`route_count` 与 `expected_route_count` 必须一致。

完整字段说明见 `docs/output_schema.md`。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖参数错误契约、固定种子复算、开闭运算去噪与不桥接、细化包含/连通性校验、越界骨架坐标报错，以及 SE=3→SE=5 的端到端差异与快照追溯。
