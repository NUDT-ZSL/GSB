# 伸缩内核使用说明

面向“熔窑结构—温度分布”演示画面的保持音高时长伸缩内核。纯 Python 标准库 +
NumPy + soundfile，样本由固定种子本地生成，不依赖真实录音或外部服务。

## 环境

```bash
python3 -m pip install numpy soundfile
```

## 命令

```bash
# 1. 生成确定性讲解语音 / 逐词真值 / 内嵌基频轨迹
python3 -m stretch_kernel generate --work-dir artifacts/demo

# 2. E_ALIGN 校验演示 (坏标注: 越界 / 倒序 / 重叠 / 首尾缺失)
python3 -m stretch_kernel check-align --work-dir artifacts/demo

# 3. 五个演示段全量伸缩, 写 SQLite、WAV 与逐段报告
python3 -m stretch_kernel run --work-dir artifacts/demo

# 4. 端到端验收 (确定性 / 音高 / 对齐 / 超限 / E_ALIGN / 持久化, 35 项)
python3 -m stretch_kernel verify --work-dir artifacts/demo

# 5. 本地 HTTP 接口
python3 -m stretch_kernel serve --work-dir artifacts/demo --port 8765

# 单元测试
python3 -m pytest tests/ -q
```

## 模块与业务要求对应

| 要求 | 实现位置 |
| --- | --- |
| 标注校验 / E_ALIGN | `stretch_kernel/alignment.py` |
| 确定性样本与逐词真值、内嵌 f0 | `stretch_kernel/generator.py` |
| 自适应基音周期 / 逐帧基频 | `stretch_kernel/pitch.py` |
| TD-PSOLA 保持音高伸缩、相位连续 | `stretch_kernel/psola.py` |
| 比例、重映射、能量起点对齐、超限词、报告 | `stretch_kernel/pipeline.py` |
| SQLite 版本与复用 | `stretch_kernel/store.py` |
| HTTP 接口 / E_SEG / 整数业务码 | `stretch_kernel/server.py` |

## 业务码

| 码 | 含义 |
| --- | --- |
| 0 | OK |
| 1001 | E_ALIGN 标注非法 |
| 1002 | E_LIMIT 比例超上界 (标记不阻断) |
| 1003 | E_SEG 段号不存在 / 未计算 |
| 1004 | E_PARAM 入参非法 |

## HTTP 路由

```text
GET  /health
GET  /segments
GET  /segments/<seg_id>
GET  /segments/<seg_id>/versions
GET  /segments/<seg_id>/words
GET  /segments/<seg_id>/v/<version>
GET  /segments/<seg_id>/audio            # audio/pcm-f32le, X-Sample-Rate 头
POST /segments/<seg_id>/stretch          # 同请求指纹复用, 不重复计算
```

统一响应体：`{"code": <int>, "message": <str>, "data": <obj>}`。
若环境配置了 HTTP 代理，本机调用需加 `curl --noproxy '*'`。

## 演示段

| 段 | 场景 |
| --- | --- |
| S1 | 压缩 0.72 |
| S2 | 拉长 1.35 |
| S3 | 段级 0.9，词「碹顶」要求 0.42，越过 0.5 下界 |
| S4 | 要求 2.35，越过 2.0 上界，夹回 2.0 并给拆分建议 |
| S5 | 恒等 1.0，回归基线 |

## 算法要点

- 整采样点基音标记：浊音段标记间距等于局部基音周期，帧长取两周期、分析跳一周期。
- 合成标记在输出轴按一周期推进，经分段 warp 逆映射吸附到最近源标记；
  拉长复制源帧、压缩跳过源帧，合成事件间距恒为源周期，因此音高不漂移。
- Hann 窗重叠相加并按窗和归一化，保证相位连续与幅度平稳。
- 词边界经事件锚点线性插值重映射，再在映射起点附近做局部能量起点核验，
  不做整句平移。
- 全部计算无随机分支；同输入重跑 PCM 与重映射表逐采样 / 逐项一致。
