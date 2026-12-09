# 真实 Chromium 投放会话审计

- 结论：**PASS：可对外共享**
- 构建：`gsb-map-c9ae16a79e906f67` / source `c9ae16a79e906f67`
- 入口 bundle：`/assets/index-BatgVaSC.js`；CSS：`/assets/index-BMCfM93o.css`
- Chromium：159.0.8154.6（`/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome`）
- Express 会话：`http://127.0.0.1:44770`，静态根 `dist/app`
- 会话记录：`artifacts/browser-audit.json`、`browser-requests.jsonl`、`browser-clicks.jsonl`、`browser-field-checks.jsonl`
- 截图：`artifacts/screenshots/*.png`
- 汇总：字段不一致 0；点击失败 0；授权外请求 0；批次配额违例 0；片段脚本事件 0；页面错误 0
- 离线包：PASS（片段 100，安全链接 80，外请求 0）

## 矩阵逐轮结果

| 轮次 | 视口 | 带宽 | 片段量 | 渲染 | 字段一致 | 合法保留 | 点击落地 | 站外请求 | 目录请求 | 批次配额 | 脚本事件 | 峰值RSS | 结果 |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| desktop-broadband-base | desktop-1440x900 | 宽带 50Mbps/20ms | base×1 | 100/100 | 100/100 | 100.00% (80/80) | 80/80 | 0 | 80 | 0 | 0 | 1183.5MB | PASS |
| desktop-weak-base | desktop-1440x900 | 弱网 1.5Mbps/300ms | base×1 | 100/100 | 100/100 | 100.00% (80/80) | 80/80 | 0 | 80 | 0 | 0 | 1196MB | PASS |
| mobile-broadband-base | mobile-390x844 | 宽带 50Mbps/20ms | base×1 | 100/100 | 100/100 | 100.00% (80/80) | 80/80 | 0 | 80 | 0 | 0 | 1155.6MB | PASS |
| mobile-weak-base | mobile-390x844 | 弱网 1.5Mbps/300ms | base×1 | 100/100 | 100/100 | 100.00% (80/80) | 80/80 | 0 | 80 | 0 | 0 | 1155.5MB | PASS |
| desktop-broadband-triple | desktop-1440x900 | 宽带 50Mbps/20ms | triple×3 | 300/300 | 300/300 | 100.00% (240/240) | 240/240 | 0 | 240 | 0 | 0 | 1235MB | PASS |
| desktop-weak-triple | desktop-1440x900 | 弱网 1.5Mbps/300ms | triple×3 | 300/300 | 300/300 | 100.00% (240/240) | 240/240 | 0 | 240 | 0 | 0 | 1236.6MB | PASS |
| mobile-broadband-triple | mobile-390x844 | 宽带 50Mbps/20ms | triple×3 | 300/300 | 300/300 | 100.00% (240/240) | 240/240 | 0 | 240 | 0 | 0 | 1180.8MB | PASS |
| mobile-weak-triple | mobile-390x844 | 弱网 1.5Mbps/300ms | triple×3 | 300/300 | 300/300 | 100.00% (240/240) | 240/240 | 0 | 240 | 0 | 0 | 1182MB | PASS |

## 批次请求配额

### desktop-broadband-base

| 来源批次 | 声明链接数 | 落点核验目录请求数 | 配额 |
|---|---:|---:|---|
| BATCH-GSB-01 | 10 | 8 | OK |
| BATCH-GSB-02 | 10 | 8 | OK |
| BATCH-GSB-03 | 10 | 8 | OK |
| BATCH-GSB-04 | 10 | 8 | OK |
| BATCH-GSB-05 | 10 | 8 | OK |
| BATCH-GSB-06 | 10 | 8 | OK |
| BATCH-GSB-07 | 10 | 8 | OK |
| BATCH-GSB-08 | 10 | 8 | OK |
| BATCH-GSB-09 | 10 | 8 | OK |
| BATCH-GSB-10 | 10 | 8 | OK |

### desktop-weak-base

| 来源批次 | 声明链接数 | 落点核验目录请求数 | 配额 |
|---|---:|---:|---|
| BATCH-GSB-01 | 10 | 8 | OK |
| BATCH-GSB-02 | 10 | 8 | OK |
| BATCH-GSB-03 | 10 | 8 | OK |
| BATCH-GSB-04 | 10 | 8 | OK |
| BATCH-GSB-05 | 10 | 8 | OK |
| BATCH-GSB-06 | 10 | 8 | OK |
| BATCH-GSB-07 | 10 | 8 | OK |
| BATCH-GSB-08 | 10 | 8 | OK |
| BATCH-GSB-09 | 10 | 8 | OK |
| BATCH-GSB-10 | 10 | 8 | OK |

### mobile-broadband-base

| 来源批次 | 声明链接数 | 落点核验目录请求数 | 配额 |
|---|---:|---:|---|
| BATCH-GSB-01 | 10 | 8 | OK |
| BATCH-GSB-02 | 10 | 8 | OK |
| BATCH-GSB-03 | 10 | 8 | OK |
| BATCH-GSB-04 | 10 | 8 | OK |
| BATCH-GSB-05 | 10 | 8 | OK |
| BATCH-GSB-06 | 10 | 8 | OK |
| BATCH-GSB-07 | 10 | 8 | OK |
| BATCH-GSB-08 | 10 | 8 | OK |
| BATCH-GSB-09 | 10 | 8 | OK |
| BATCH-GSB-10 | 10 | 8 | OK |

### mobile-weak-base

| 来源批次 | 声明链接数 | 落点核验目录请求数 | 配额 |
|---|---:|---:|---|
| BATCH-GSB-01 | 10 | 8 | OK |
| BATCH-GSB-02 | 10 | 8 | OK |
| BATCH-GSB-03 | 10 | 8 | OK |
| BATCH-GSB-04 | 10 | 8 | OK |
| BATCH-GSB-05 | 10 | 8 | OK |
| BATCH-GSB-06 | 10 | 8 | OK |
| BATCH-GSB-07 | 10 | 8 | OK |
| BATCH-GSB-08 | 10 | 8 | OK |
| BATCH-GSB-09 | 10 | 8 | OK |
| BATCH-GSB-10 | 10 | 8 | OK |

### desktop-broadband-triple

| 来源批次 | 声明链接数 | 落点核验目录请求数 | 配额 |
|---|---:|---:|---|
| BATCH-GSB-01 | 30 | 24 | OK |
| BATCH-GSB-02 | 30 | 24 | OK |
| BATCH-GSB-03 | 30 | 24 | OK |
| BATCH-GSB-04 | 30 | 24 | OK |
| BATCH-GSB-05 | 30 | 24 | OK |
| BATCH-GSB-06 | 30 | 24 | OK |
| BATCH-GSB-07 | 30 | 24 | OK |
| BATCH-GSB-08 | 30 | 24 | OK |
| BATCH-GSB-09 | 30 | 24 | OK |
| BATCH-GSB-10 | 30 | 24 | OK |

### desktop-weak-triple

| 来源批次 | 声明链接数 | 落点核验目录请求数 | 配额 |
|---|---:|---:|---|
| BATCH-GSB-01 | 30 | 24 | OK |
| BATCH-GSB-02 | 30 | 24 | OK |
| BATCH-GSB-03 | 30 | 24 | OK |
| BATCH-GSB-04 | 30 | 24 | OK |
| BATCH-GSB-05 | 30 | 24 | OK |
| BATCH-GSB-06 | 30 | 24 | OK |
| BATCH-GSB-07 | 30 | 24 | OK |
| BATCH-GSB-08 | 30 | 24 | OK |
| BATCH-GSB-09 | 30 | 24 | OK |
| BATCH-GSB-10 | 30 | 24 | OK |

### mobile-broadband-triple

| 来源批次 | 声明链接数 | 落点核验目录请求数 | 配额 |
|---|---:|---:|---|
| BATCH-GSB-01 | 30 | 24 | OK |
| BATCH-GSB-02 | 30 | 24 | OK |
| BATCH-GSB-03 | 30 | 24 | OK |
| BATCH-GSB-04 | 30 | 24 | OK |
| BATCH-GSB-05 | 30 | 24 | OK |
| BATCH-GSB-06 | 30 | 24 | OK |
| BATCH-GSB-07 | 30 | 24 | OK |
| BATCH-GSB-08 | 30 | 24 | OK |
| BATCH-GSB-09 | 30 | 24 | OK |
| BATCH-GSB-10 | 30 | 24 | OK |

### mobile-weak-triple

| 来源批次 | 声明链接数 | 落点核验目录请求数 | 配额 |
|---|---:|---:|---|
| BATCH-GSB-01 | 30 | 24 | OK |
| BATCH-GSB-02 | 30 | 24 | OK |
| BATCH-GSB-03 | 30 | 24 | OK |
| BATCH-GSB-04 | 30 | 24 | OK |
| BATCH-GSB-05 | 30 | 24 | OK |
| BATCH-GSB-06 | 30 | 24 | OK |
| BATCH-GSB-07 | 30 | 24 | OK |
| BATCH-GSB-08 | 30 | 24 | OK |
| BATCH-GSB-09 | 30 | 24 | OK |
| BATCH-GSB-10 | 30 | 24 | OK |

## 失败明细

- 无
