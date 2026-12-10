# 资源清单与发布契约

## 清单文件

清单是 UTF-8 JSON 文件，默认路径由 CLI `--manifest` 指定；批量模式使用 `<corpus>/<case>/manifest.json`。

```json
{
  "schemaVersion": 1,
  "manifestId": "gsb-font-stress-400-g12",
  "name": "GSB 字库换代清单",
  "generations": [
    { "index": 11, "id": "gen-11", "label": "第 11 代" },
    { "index": 12, "id": "gen-12", "label": "第 12 代" }
  ],
  "targetGeneration": 12,
  "resources": [
    {
      "id": "coverage-cjk-slot-014-g12-14",
      "type": "coverage-list",
      "title": "中文码点覆盖片段",
      "generation": 12,
      "lineageId": "coverage-cjk-slot-014",
      "digest": "sha256-of-artifact-bytes",
      "bytes": 3600,
      "path": "./resources/coverage-cjk-slot-014-g12-14.gfr",
      "codepoints": [19977, 23383],
      "ranges": [
        { "start": 19968, "end": 40959, "count": 20992, "block": "CJK Unified Ideographs" }
      ],
      "dependencies": [
        {
          "id": "glyph-cjk-a-slot-006-g11-06",
          "generation": 11,
          "lineageId": "glyph-cjk-a-slot-006",
          "reason": "码点片段依赖上一代字形卷"
        }
      ]
    }
  ]
}
```

## 字段别名

- 资源类型支持 `glyph-volume` / `glyph` / `字形卷`，`weight-file` / `weight` / `字重文件`，`coverage-list` / `coverage` / `码点覆盖清单`，以及 `demo-page`。
- 世代支持数字 `12`、`"g12"`、`"gen-12"`、`"generation-12"`、`"v12"`、`"第 12 代"`，或 `{ "index": 12, "id": "gen-12" }`。
- 摘要支持 `digest`、`contentDigest`、`contentHash`、`sha256`、`hash`、`checksum`；可带 `sha256:` 前缀。
- 本地路径支持 `path`、`sourcePath`、`file`、`artifactPath`，相对于清单文件目录解析；也支持绝对路径和 `file://` URL。
- 依赖可以是资源 ID 字符串，或 `{ id, generation, generationIndex, lineageId, reason, optional }`。

## 发布产物

每次发布生成确定性批次目录：

```text
releases/<manifestId-slug>-<manifest-fingerprint-12>/
  release.json
  mapping.json
  conflicts.json
  pending.json
  publish-report.json
  generation-1.json
  ...
  generation-12.json
  artifacts/gen-12/<kind-directory>/<resource-id>-<digest-12>.<ext>
```

`mapping.json` 中每个资源都有：

- `resourceId`
- `artifactName` 与 `artifactPath`、`url`
- `digest`、`bytes`
- `generation.index/id/label`
- `generationSource`
- `status: mapped | pending-adjudication`
- `conflictClassification: null | digest-collision | cross-generation-dependency`
- `conflictCategories`、`conflictStatus`、`conflictReasons`
- `lineageId`、`dependencyComplete`、`dependencyTraces`

`release.json` 标明 `manifestId`、`manifestFingerprint`、`releaseKey`、完整世代列表和目标代结论。重复发布相同摘要与依赖时，`releaseKey`、逐资源映射和结论不变。

## 冲突与待裁定

- 相同内容摘要被多个资源标识共用时，相关映射标记 `digest-collision`，并进入 `conflicts.json`。
- 跨代依赖若能通过相同 `lineageId + 类型 + 目标代` 找到同血缘产物，会生成 `cross-generation-rewritten` 轨迹；浏览器按重写后的目标代 URL 加载。
- 依赖标识缺失或闭包不完整的资源进入 `pending.json`，状态为 `pending-adjudication`，且 `dependencyComplete=false`。它们保留候选映射和产物，但不进入浏览器在用集合；服务不会因此拒绝整份清单。
- 400 资源压力样本包含 4 个摘要碰撞条目和 4 个依赖不完整待裁定条目，冲突总数 8，恰好为 2% 上限。

## HTTP API

- `GET /api/health`
- `GET /api/releases`
- `POST /api/publish`，请求体为 `{ "manifestPath": "<绝对或相对于 --manifest-dir 的路径>" }` 或 `{ "manifest": { ... } }`
- `GET /releases/<releaseKey>/release.json`
- `GET /releases/<releaseKey>/mapping.json`
- `GET /releases/<releaseKey>/conflicts.json`
- `GET /releases/<releaseKey>/generation-<n>.json`
- `GET /releases/<releaseKey>/artifacts/...`

演示页地址：

```text
http://127.0.0.1:4317/?manifest=<releaseKey>&from=11&to=12
```

不带 `manifest` 时，页面会请求 `/api/releases` 并选择最近发布批次。
