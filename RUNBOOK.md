# 冰雕工坊证书轮换与归属验收运行手册

## 一键验收

在仓库根目录执行：

```bash
./run_all.sh
```

该命令会：

1. 使用 OpenSSL 命令行生成两组本地自签名新老证书与 `certs/cert-manifest.json`。
2. 编译 C/OpenSSL 服务 `build/workshop_server`。
3. 运行跨连接归属负向守卫测试，确认伪造的展位声明会被记录并拒绝。
4. 用固定种子 `20261209` 连续运行 5 次 400 展位场景。
5. 再运行 1 次 900 展位扩展场景。
6. 对每个运行做逐条真值校验，生成展位清单、规范化对照和跨轮哈希。
7. 输出 `results/ACCEPTANCE_REPORT.md` 与 `results/repeat-consistency.json`。

终端全量输出同时保存到 `results/terminal-capture.log`。

## 环境准备

标准 WSL Ubuntu 可安装：

```bash
sudo apt-get update
sudo apt-get install -y gcc make libssl-dev openssl python3
```

当前验证环境没有免密 `sudo`，因此开发文件被解压到仓库内 `.deps/openssl-dev/usr`；`Makefile` 会自动检测该前缀并加入头文件、库路径和 RPATH。若系统已安装 `libssl-dev`，`make` 会直接使用 `pkg-config`。

也可以分步执行：

```bash
bash scripts/generate_certs.sh "$PWD/certs" --force
make -j2
python3 scripts/run_benchmark.py --clients 400 --repeat 5 --out-root results
python3 scripts/run_benchmark.py --clients 900 --repeat 1 --out-root results
python3 scripts/verify_runs.py --results-root results
```

负向归属守卫可单独运行：

```bash
python3 scripts/test_attribution_guard.py --out-dir results/guard-test
```

小规模冒烟（不要求达到 400 FPS 正式门槛）：

```bash
python3 scripts/run_benchmark.py --clients 8 --repeat 1 --out-root results-smoke --skip-setup
python3 scripts/verify_runs.py --run-dir results-smoke/c8-r01
```

## 修复设计

- 每条 TCP/TLS 连接由一个独立工作线程持有独立 `SSL` 对象和 `Connection` 上下文；服务端没有“按展位查当前连接后写全局 socket”的路径。
- 客户端在 `HELLO` 中提交确定性 `conn_id` 与 `booth_id`，服务端将二者绑定到该连接；后续每条请求都必须与本连接绑定值完全一致，否则记录 `attribution_violation` 并拒绝。
- 服务启动时加载 old/new 两套 `SSL_CTX`。收到 `SIGUSR1` 后，主事件循环原子切换活动上下文为 new；之后新 `accept` 出的连接在创建 `SSL` 时记录证书代次。
- 已建立连接继续使用自己的 `SSL` 和握手时材料，不被轮换打断；服务端不主动关闭任何正常连接。
- 每个请求使用固定二进制帧，包含 `request_id`、展位、连接令牌、切削/路径参数；服务端按同一公式生成灯光参数和 FNV-1a 校验值，客户端与 `scripts/verify_run.py` 逐条比对。

## 固定种子场景

种子默认 `20261209`。`scripts/workshop_common.py` 按种子生成相同的展位集合、连接令牌、连接时刻、相位和请求参数；同一 `--clients` 的五次运行具有相同的 `expected_connections.jsonl` 与 `expected_requests.jsonl`。

关键时间轴（相对客户端 `t0`，单位毫秒）：

- `200–2000`：400/900 条既有长连接 `C-Bxxxx-POLD` 陆续建立，使用旧证书。
- `4000–14000`：基线窗口；每个展位每秒 1 帧数据、每 2 秒约 0.5 条切削指令，400 展位恰好 400 帧/s。
- `15000`：编排器按客户端元数据中的固定时刻发送 `SIGUSR1`，服务端切换到新证书上下文。
- `15000–21000`：正式切换测量窗口；既有长连接保持同节奏请求。
- `16000–20600`：种子选中的空闲复用连接 `C-Bxxxx-REUSE` 结束长空闲后恢复请求，使用旧证书。
- `17000–20950`：种子选中的切换中新建连接 `C-Bxxxx-AUX` 使用新证书并产生请求。
- `21500`：旧材料并存排水截止；旧连接按计划关闭，之后不再有旧证书请求。
- `22500–24000`（400）或 `22500–25500`（900）：每个展位的切换后新连接 `C-Bxxxx-PNEW` 建立，全部使用新证书。
- `26000–33000`：新连接后置流量，用于切换后逐展位结果核对。

## 产物与值班核对

每个运行目录（例如 `results/c400-r01/`）包含：

- `expected_connections.jsonl`：连接级真值，含类别、预期证书代次、计划建立/关闭时刻和事件数。
- `expected_requests.jsonl`：请求级真值，含切削参数、路径坐标、预期灯光参数和校验值。
- `truth_scenario.json`：完整种子场景。
- `connections.jsonl`：服务端 `accept`、`open`、`close` 记录，含连接 ID、展位、角色、证书 subject/serial/SHA-256 指纹、TLS 版本、断开原因、请求计数和生命周期。
- `requests.jsonl`：每条请求的实际 `request_id`、`conn_id`、`booth_id`、证书代次/指纹、参数、灯光回执、校验值和服务端时延。
- `control.jsonl`：新旧证书材料、`cert_rotate` 和服务启停记录。
- `client_connections.jsonl`、`client_requests.jsonl`、`client_summary.json`：客户端视角的握手指纹、逐条结果和时延统计。
- `booth_checklist.csv`：每个展位的既有长连接、空闲复用、切换中新建、切换后新建连接核对清单。
- `booth_connection_checklist.csv`：每条连接的归属匹配、强制断开、影响状态和证据位置。
- `canonical_connections.json`、`canonical_requests.json`、`canonical_hashes.json`：剔除时间戳、端口和时延后的逐字段规范化对照。
- `analysis.json`：SLA 计算、失败项、作用范围覆盖和总体判定。

跨五次运行的哈希与范围结论汇总在 `results/repeat-consistency.json`；人读报告在 `results/ACCEPTANCE_REPORT.md`。

## 验收阈值

校验器自动执行以下判定：

- 400 展位既有长连接切换窗口成功率 `>= 99.5%`；900 展位 `>= 99%`。
- 服务端异常/强制断开的既有长连接比例 `<= 0.5%`；本实现正常运行结果为 0。
- 请求归属到错误展位或错误连接的数量为 0，900 展位以连接为单位的归属错误连接数也为 0。
- 400 展位基线帧吞吐 `>= 400 帧/s`。
- 核心既有长连接切换窗口吞吐相对 10 秒基线的下降 `<= 15%`。
- 核心请求 P99 时延增量 `<= 50 ms`。
- 切换后新建连接指纹全部等于 `certs/cert-manifest.json` 的 new 指纹。
- 并存截止后旧证书请求数为 0。
- 三类（实际四类标签）作用范围均有连接和请求证据：`existing_long`、`idle_reuse`、`new_during_switch`、`post_switch_new`。
- 400 组别五次运行的连接清单、请求归属对照和展位清单哈希分别一致。
- 900 组别从轮换到最后一条切换后新连接建立的耗时小于 30 秒。

性能数字是同一台本机、同一负载脚本下的多次测量；跨轮允许时延和吞吐数值波动，但确定性归属字段必须一致。

## 仅检查已有结果

```bash
python3 scripts/verify_run.py --run-dir results/c400-r01
python3 scripts/verify_runs.py --results-root results
```
