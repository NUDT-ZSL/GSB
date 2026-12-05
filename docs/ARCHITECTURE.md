# 模块结构与可复现性

```
gemtrace/
  rng.py         SplitMix64 确定性随机源（唯一随机来源）
  optics.py      Snell 矢量/角形式、临界角、Fresnel、反射、Beer 吸收
  geom.py        Mesh、JSON 解析、E_GEOM 校验、向量化 Möller–Trumbore
  sampleio.py    样本包加载
  generate.py    固定种子生成器（宝石/镶口/材料/场景/夹具/真值编排）
  truth.py       独立参考真值（面循环求交、角形式 Snell、确定性积分）
  trace.py       MC 分层采样 + 加权折射链内核 + 报告写出
  gap.py         金属几何工厂、间隙可见性、宽度扫描、手工板区间推导/夹具
  incremental.py 单切面局部重算 vs 全量、差异扫描
  diagnosis.py   设计师导向的确定性主因结论与建议
  views.py       确定性 SVG（data-* 校验锚点）+ matplotlib PNG 仪表盘
  reports.py     确定性 JSON/CSV/TXT、有效数字规范化、SHA-256 树
  verify.py      R1–R8 验收检查器
  pipeline.py    双次回放与哈希比对
  cli.py         命令行入口（generate/run/local/replay/verify/validate/all）
tests/bad_mesh.json   E_GEOM 三类坏面片夹具
run.sh           一键入口（python3 -m gemtrace.cli all）
setup_env.sh     环境校验/依赖安装
data/            生成的样本与 truth.json（固定种子可重复生成）
out/             报告、视图、local/、replay_a/、replay_b/、verify_report.*
```

复现保证：

- 种子 `SEED=20261206`；几何抖动、MC 抖动、镜头样本均为种子/索引的纯函数。
- 不使用 `random`、`numpy.random`、时间戳或绝对路径写入报告；JSON 键排序、
  浮点按 12 位有效数字规范化、CSV 固定格式、文本固定换行。
- `verify` 用 AST 扫描源码确认没有违规随机源；`replay` 对两次完整运行的
  `reports/` 树逐文件 SHA-256 比对。
- 所有数值结论都能由 `verify` 重新计算：它独立重读 `data/truth.json`、
  手工推导夹具、重算 Snell/临界角、解析 SVG 数据属性并核对局部/全量 NPZ。
