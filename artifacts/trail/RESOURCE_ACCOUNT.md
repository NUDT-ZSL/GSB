# 步道巡查双导出资源账目

- 生成时间：2026-12-10T03:04:12.527Z
- 数据来源：真实 Chromium Playwright 网络响应记录 `artifacts/trail/resource-ledger.jsonl` 与 `browser-results.json`。
- 字节口径：本地静态服务未启用压缩，账目取浏览器实际响应体字节；`KiB = bytes / 1024`。
- 累积控制：每个场景使用独立浏览器和冷缓存上下文；同一 URL 在同一场景内去重为一条账目，多次导航只累加 `requestCount`，不无限追加资源条目。
- 台账总行数：256；场景数：8。

## 首屏资源逐条账目（高配视口 canonical 观测）

| 导出条件 | 规模 | Build ID | 资源路径 | 角色 | 字节 | KiB | 属于首个可见轨迹视图 |
| --- | ---: | --- | --- | --- | ---: | ---: | --- |
| lite | 1 | `TE-S1-7a1328cba0e6` | `/lite/` | app-document | 849 | 0.83 | 是 |
| lite | 1 | `TE-S1-7a1328cba0e6` | `/lite/assets/index-Cp_kHtD5.js` | app-core-entry | 48406 | 47.27 | 是 |
| lite | 1 | `TE-S1-7a1328cba0e6` | `/lite/assets/react-runtime-Bt4lNSbZ.js` | react-runtime | 141658 | 138.34 | 是 |
| lite | 1 | `TE-S1-7a1328cba0e6` | `/lite/assets/index-Cpub4Rlw.css` | app-styles | 12285 | 12 | 是 |
| **合计** | 1 | `TRAIL-LITE-S1-7a1328cba0e6` | 首屏响应体合计 | — | **203198** | **198.44** | — |
| full | 1 | `LL-S1-7a1328cba0e6` | `/full/` | app-document | 849 | 0.83 | 是 |
| full | 1 | `LL-S1-7a1328cba0e6` | `/full/assets/index-Frv1CH81.js` | app-core-entry | 48406 | 47.27 | 是 |
| full | 1 | `LL-S1-7a1328cba0e6` | `/full/assets/react-runtime-Bt4lNSbZ.js` | react-runtime | 141658 | 138.34 | 是 |
| full | 1 | `LL-S1-7a1328cba0e6` | `/full/assets/index-Cpub4Rlw.css` | app-styles | 12285 | 12 | 是 |
| full | 1 | `LL-S1-7a1328cba0e6` | `/full/map/terrain-full.svg` | full-map-terrain-layer | 137566 | 134.34 | 是 |
| **合计** | 1 | `TRAIL-FULL-S1-7a1328cba0e6` | 首屏响应体合计 | — | **340764** | **332.78** | — |
| lite | 3 | `TE-S3-bbf48fd54f46` | `/lite-3x/` | app-document | 849 | 0.83 | 是 |
| lite | 3 | `TE-S3-bbf48fd54f46` | `/lite-3x/assets/index-DB-xXb0m.js` | app-core-entry | 99826 | 97.49 | 是 |
| lite | 3 | `TE-S3-bbf48fd54f46` | `/lite-3x/assets/react-runtime-Bt4lNSbZ.js` | react-runtime | 141658 | 138.34 | 是 |
| lite | 3 | `TE-S3-bbf48fd54f46` | `/lite-3x/assets/index-Cpub4Rlw.css` | app-styles | 12285 | 12 | 是 |
| **合计** | 3 | `TRAIL-LITE-S3-bbf48fd54f46` | 首屏响应体合计 | — | **254618** | **248.65** | — |
| full | 3 | `LL-S3-bbf48fd54f46` | `/full-3x/` | app-document | 849 | 0.83 | 是 |
| full | 3 | `LL-S3-bbf48fd54f46` | `/full-3x/assets/index-DejLVVIr.js` | app-core-entry | 99826 | 97.49 | 是 |
| full | 3 | `LL-S3-bbf48fd54f46` | `/full-3x/assets/react-runtime-Bt4lNSbZ.js` | react-runtime | 141658 | 138.34 | 是 |
| full | 3 | `LL-S3-bbf48fd54f46` | `/full-3x/assets/index-Cpub4Rlw.css` | app-styles | 12285 | 12 | 是 |
| full | 3 | `LL-S3-bbf48fd54f46` | `/full-3x/map/terrain-full.svg` | full-map-terrain-layer | 137566 | 134.34 | 是 |
| **合计** | 3 | `TRAIL-FULL-S3-bbf48fd54f46` | 首屏响应体合计 | — | **392184** | **382.99** | — |

## 全操作会话去重请求台账

### full-3x-high-tablet

- Build：`TRAIL-FULL-S3-bbf48fd54f46`；终端视口：高配巡检平板视口。
- 去重资源条目：33；首屏字节：382.99 KiB。

| 资源路径 | 角色 | 字节 | KiB | 首屏轨迹视图 | 状态 | 请求次数 |
| --- | --- | ---: | ---: | --- | ---: | ---: |
| `/full-3x/` | app-document | 849 | 0.83 | 是 | 200 | 3 |
| `/full-3x/assets/index-DejLVVIr.js` | app-core-entry | 99826 | 97.49 | 是 | 200 | 3 |
| `/full-3x/assets/react-runtime-Bt4lNSbZ.js` | react-runtime | 141658 | 138.34 | 是 | 200 | 3 |
| `/full-3x/assets/index-Cpub4Rlw.css` | app-styles | 12285 | 12.00 | 是 | 200 | 3 |
| `/full-3x/map/terrain-full.svg` | full-map-terrain-layer | 137566 | 134.34 | 是 | 200 | 3 |
| `/full-3x/assets/PhotoPanel-BiJS9RD1.js` | photo-panel-resource | 4548 | 4.44 | 否 | 200 | 1 |
| `/full-3x/assets/catalogs-CvBLGnEt.js` | photo-panel-resource | 268 | 0.26 | 否 | 200 | 1 |
| `/full-3x/assets/photo-catalog-DC3mLOxo.js` | photo-panel-resource | 223308 | 218.07 | 否 | 200 | 1 |
| `/full-3x/photos/thumb-0001.svg` | photo-thumbnail | 1092 | 1.07 | 否 | 200 | 1 |
| `/full-3x/photos/thumb-0002.svg` | photo-thumbnail | 1085 | 1.06 | 否 | 200 | 1 |
| `/full-3x/photos/thumb-0003.svg` | photo-thumbnail | 1082 | 1.06 | 否 | 200 | 1 |
| `/full-3x/photos/thumb-0004.svg` | photo-thumbnail | 1073 | 1.05 | 否 | 200 | 1 |
| `/full-3x/photos/thumb-0005.svg` | photo-thumbnail | 1069 | 1.04 | 否 | 200 | 1 |
| `/full-3x/photos/thumb-0006.svg` | photo-thumbnail | 1074 | 1.05 | 否 | 200 | 1 |
| `/full-3x/photos/thumb-0007.svg` | photo-thumbnail | 1090 | 1.06 | 否 | 200 | 1 |
| `/full-3x/photos/thumb-0008.svg` | photo-thumbnail | 1076 | 1.05 | 否 | 200 | 1 |
| `/full-3x/photos/thumb-0009.svg` | photo-thumbnail | 1084 | 1.06 | 否 | 200 | 1 |
| `/full-3x/photos/thumb-0010.svg` | photo-thumbnail | 1084 | 1.06 | 否 | 200 | 1 |
| `/full-3x/photos/thumb-0011.svg` | photo-thumbnail | 1091 | 1.07 | 否 | 200 | 1 |
| `/full-3x/photos/photo-0001.svg` | photo-lightbox-image | 2355 | 2.30 | 否 | 200 | 1 |
| `/full-3x/photos/photo-0002.svg` | photo-lightbox-image | 2348 | 2.29 | 否 | 200 | 1 |
| `/full-3x/photos/photo-0003.svg` | photo-lightbox-image | 2345 | 2.29 | 否 | 200 | 1 |
| `/full-3x/photos/photo-0004.svg` | photo-lightbox-image | 2336 | 2.28 | 否 | 200 | 1 |
| `/full-3x/photos/photo-0005.svg` | photo-lightbox-image | 2332 | 2.28 | 否 | 200 | 1 |
| `/full-3x/photos/photo-0006.svg` | photo-lightbox-image | 2337 | 2.28 | 否 | 200 | 1 |
| `/full-3x/photos/photo-0007.svg` | photo-lightbox-image | 2353 | 2.30 | 否 | 200 | 1 |
| `/full-3x/photos/photo-0008.svg` | photo-lightbox-image | 2339 | 2.28 | 否 | 200 | 1 |
| `/full-3x/photos/photo-0009.svg` | photo-lightbox-image | 2347 | 2.29 | 否 | 200 | 1 |
| `/full-3x/photos/photo-0010.svg` | photo-lightbox-image | 2347 | 2.29 | 否 | 200 | 1 |
| `/full-3x/photos/photo-0011.svg` | photo-lightbox-image | 2354 | 2.30 | 否 | 200 | 1 |
| `/full-3x/photos/photo-0012.svg` | photo-lightbox-image | 2346 | 2.29 | 否 | 200 | 1 |
| `/full-3x/assets/ClimatePanel-QDEcANgI.js` | climate-facet-resource | 4175 | 4.08 | 否 | 200 | 1 |
| `/full-3x/assets/climate-data-h6WyHHmJ.js` | climate-facet-resource | 40021 | 39.08 | 否 | 200 | 1 |

### full-3x-low-handheld

- Build：`TRAIL-FULL-S3-bbf48fd54f46`；终端视口：低配手持终端视口。
- 去重资源条目：32；首屏字节：382.99 KiB。

| 资源路径 | 角色 | 字节 | KiB | 首屏轨迹视图 | 状态 | 请求次数 |
| --- | --- | ---: | ---: | --- | ---: | ---: |
| `/full-3x/` | app-document | 849 | 0.83 | 是 | 200 | 3 |
| `/full-3x/assets/index-DejLVVIr.js` | app-core-entry | 99826 | 97.49 | 是 | 200 | 3 |
| `/full-3x/assets/react-runtime-Bt4lNSbZ.js` | react-runtime | 141658 | 138.34 | 是 | 200 | 3 |
| `/full-3x/assets/index-Cpub4Rlw.css` | app-styles | 12285 | 12.00 | 是 | 200 | 3 |
| `/full-3x/map/terrain-full.svg` | full-map-terrain-layer | 137566 | 134.34 | 是 | 200 | 3 |
| `/full-3x/assets/PhotoPanel-BiJS9RD1.js` | photo-panel-resource | 4548 | 4.44 | 否 | 200 | 1 |
| `/full-3x/assets/catalogs-CvBLGnEt.js` | photo-panel-resource | 268 | 0.26 | 否 | 200 | 1 |
| `/full-3x/assets/photo-catalog-DC3mLOxo.js` | photo-panel-resource | 223308 | 218.07 | 否 | 200 | 1 |
| `/full-3x/photos/thumb-0001.svg` | photo-thumbnail | 1092 | 1.07 | 否 | 200 | 1 |
| `/full-3x/photos/thumb-0002.svg` | photo-thumbnail | 1085 | 1.06 | 否 | 200 | 1 |
| `/full-3x/photos/thumb-0003.svg` | photo-thumbnail | 1082 | 1.06 | 否 | 200 | 1 |
| `/full-3x/photos/thumb-0004.svg` | photo-thumbnail | 1073 | 1.05 | 否 | 200 | 1 |
| `/full-3x/photos/thumb-0005.svg` | photo-thumbnail | 1069 | 1.04 | 否 | 200 | 1 |
| `/full-3x/photos/thumb-0006.svg` | photo-thumbnail | 1074 | 1.05 | 否 | 200 | 1 |
| `/full-3x/photos/thumb-0007.svg` | photo-thumbnail | 1090 | 1.06 | 否 | 200 | 1 |
| `/full-3x/photos/thumb-0008.svg` | photo-thumbnail | 1076 | 1.05 | 否 | 200 | 1 |
| `/full-3x/photos/thumb-0009.svg` | photo-thumbnail | 1084 | 1.06 | 否 | 200 | 1 |
| `/full-3x/photos/thumb-0010.svg` | photo-thumbnail | 1084 | 1.06 | 否 | 200 | 1 |
| `/full-3x/photos/photo-0001.svg` | photo-lightbox-image | 2355 | 2.30 | 否 | 200 | 1 |
| `/full-3x/photos/photo-0002.svg` | photo-lightbox-image | 2348 | 2.29 | 否 | 200 | 1 |
| `/full-3x/photos/photo-0003.svg` | photo-lightbox-image | 2345 | 2.29 | 否 | 200 | 1 |
| `/full-3x/photos/photo-0004.svg` | photo-lightbox-image | 2336 | 2.28 | 否 | 200 | 1 |
| `/full-3x/photos/photo-0005.svg` | photo-lightbox-image | 2332 | 2.28 | 否 | 200 | 1 |
| `/full-3x/photos/photo-0006.svg` | photo-lightbox-image | 2337 | 2.28 | 否 | 200 | 1 |
| `/full-3x/photos/photo-0007.svg` | photo-lightbox-image | 2353 | 2.30 | 否 | 200 | 1 |
| `/full-3x/photos/photo-0008.svg` | photo-lightbox-image | 2339 | 2.28 | 否 | 200 | 1 |
| `/full-3x/photos/photo-0009.svg` | photo-lightbox-image | 2347 | 2.29 | 否 | 200 | 1 |
| `/full-3x/photos/photo-0010.svg` | photo-lightbox-image | 2347 | 2.29 | 否 | 200 | 1 |
| `/full-3x/photos/photo-0011.svg` | photo-lightbox-image | 2354 | 2.30 | 否 | 200 | 1 |
| `/full-3x/photos/photo-0012.svg` | photo-lightbox-image | 2346 | 2.29 | 否 | 200 | 1 |
| `/full-3x/assets/ClimatePanel-QDEcANgI.js` | climate-facet-resource | 4175 | 4.08 | 否 | 200 | 1 |
| `/full-3x/assets/climate-data-h6WyHHmJ.js` | climate-facet-resource | 40021 | 39.08 | 否 | 200 | 1 |

### full-high-tablet

- Build：`TRAIL-FULL-S1-7a1328cba0e6`；终端视口：高配巡检平板视口。
- 去重资源条目：33；首屏字节：332.78 KiB。

| 资源路径 | 角色 | 字节 | KiB | 首屏轨迹视图 | 状态 | 请求次数 |
| --- | --- | ---: | ---: | --- | ---: | ---: |
| `/full/` | app-document | 849 | 0.83 | 是 | 200 | 3 |
| `/full/assets/index-Frv1CH81.js` | app-core-entry | 48406 | 47.27 | 是 | 200 | 3 |
| `/full/assets/react-runtime-Bt4lNSbZ.js` | react-runtime | 141658 | 138.34 | 是 | 200 | 3 |
| `/full/assets/index-Cpub4Rlw.css` | app-styles | 12285 | 12.00 | 是 | 200 | 3 |
| `/full/map/terrain-full.svg` | full-map-terrain-layer | 137566 | 134.34 | 是 | 200 | 3 |
| `/full/assets/PhotoPanel-Dhxbv7Kl.js` | photo-panel-resource | 4548 | 4.44 | 否 | 200 | 1 |
| `/full/assets/catalogs-DPGMfScu.js` | photo-panel-resource | 268 | 0.26 | 否 | 200 | 1 |
| `/full/assets/photo-catalog-BOW9vK0M.js` | photo-panel-resource | 74384 | 72.64 | 否 | 200 | 1 |
| `/full/photos/thumb-0001.svg` | photo-thumbnail | 1092 | 1.07 | 否 | 200 | 1 |
| `/full/photos/thumb-0002.svg` | photo-thumbnail | 1083 | 1.06 | 否 | 200 | 1 |
| `/full/photos/thumb-0003.svg` | photo-thumbnail | 1084 | 1.06 | 否 | 200 | 1 |
| `/full/photos/thumb-0004.svg` | photo-thumbnail | 1075 | 1.05 | 否 | 200 | 1 |
| `/full/photos/thumb-0005.svg` | photo-thumbnail | 1072 | 1.05 | 否 | 200 | 1 |
| `/full/photos/thumb-0006.svg` | photo-thumbnail | 1078 | 1.05 | 否 | 200 | 1 |
| `/full/photos/thumb-0007.svg` | photo-thumbnail | 1089 | 1.06 | 否 | 200 | 1 |
| `/full/photos/thumb-0008.svg` | photo-thumbnail | 1075 | 1.05 | 否 | 200 | 1 |
| `/full/photos/thumb-0009.svg` | photo-thumbnail | 1084 | 1.06 | 否 | 200 | 1 |
| `/full/photos/thumb-0010.svg` | photo-thumbnail | 1084 | 1.06 | 否 | 200 | 1 |
| `/full/photos/thumb-0011.svg` | photo-thumbnail | 1090 | 1.06 | 否 | 200 | 1 |
| `/full/photos/photo-0001.svg` | photo-lightbox-image | 2355 | 2.30 | 否 | 200 | 1 |
| `/full/photos/photo-0002.svg` | photo-lightbox-image | 2346 | 2.29 | 否 | 200 | 1 |
| `/full/photos/photo-0003.svg` | photo-lightbox-image | 2347 | 2.29 | 否 | 200 | 1 |
| `/full/photos/photo-0004.svg` | photo-lightbox-image | 2338 | 2.28 | 否 | 200 | 1 |
| `/full/photos/photo-0005.svg` | photo-lightbox-image | 2335 | 2.28 | 否 | 200 | 1 |
| `/full/photos/photo-0006.svg` | photo-lightbox-image | 2341 | 2.29 | 否 | 200 | 1 |
| `/full/photos/photo-0007.svg` | photo-lightbox-image | 2352 | 2.30 | 否 | 200 | 1 |
| `/full/photos/photo-0008.svg` | photo-lightbox-image | 2338 | 2.28 | 否 | 200 | 1 |
| `/full/photos/photo-0009.svg` | photo-lightbox-image | 2347 | 2.29 | 否 | 200 | 1 |
| `/full/photos/photo-0010.svg` | photo-lightbox-image | 2347 | 2.29 | 否 | 200 | 1 |
| `/full/photos/photo-0011.svg` | photo-lightbox-image | 2353 | 2.30 | 否 | 200 | 1 |
| `/full/photos/photo-0012.svg` | photo-lightbox-image | 2347 | 2.29 | 否 | 200 | 1 |
| `/full/assets/ClimatePanel-BHtGlBxK.js` | climate-facet-resource | 4175 | 4.08 | 否 | 200 | 1 |
| `/full/assets/climate-data-C5xvZc9X.js` | climate-facet-resource | 13430 | 13.12 | 否 | 200 | 1 |

### full-low-handheld

- Build：`TRAIL-FULL-S1-7a1328cba0e6`；终端视口：低配手持终端视口。
- 去重资源条目：32；首屏字节：332.78 KiB。

| 资源路径 | 角色 | 字节 | KiB | 首屏轨迹视图 | 状态 | 请求次数 |
| --- | --- | ---: | ---: | --- | ---: | ---: |
| `/full/` | app-document | 849 | 0.83 | 是 | 200 | 3 |
| `/full/assets/index-Frv1CH81.js` | app-core-entry | 48406 | 47.27 | 是 | 200 | 3 |
| `/full/assets/react-runtime-Bt4lNSbZ.js` | react-runtime | 141658 | 138.34 | 是 | 200 | 3 |
| `/full/assets/index-Cpub4Rlw.css` | app-styles | 12285 | 12.00 | 是 | 200 | 3 |
| `/full/map/terrain-full.svg` | full-map-terrain-layer | 137566 | 134.34 | 是 | 200 | 3 |
| `/full/assets/PhotoPanel-Dhxbv7Kl.js` | photo-panel-resource | 4548 | 4.44 | 否 | 200 | 1 |
| `/full/assets/catalogs-DPGMfScu.js` | photo-panel-resource | 268 | 0.26 | 否 | 200 | 1 |
| `/full/assets/photo-catalog-BOW9vK0M.js` | photo-panel-resource | 74384 | 72.64 | 否 | 200 | 1 |
| `/full/photos/thumb-0001.svg` | photo-thumbnail | 1092 | 1.07 | 否 | 200 | 1 |
| `/full/photos/thumb-0002.svg` | photo-thumbnail | 1083 | 1.06 | 否 | 200 | 1 |
| `/full/photos/thumb-0003.svg` | photo-thumbnail | 1084 | 1.06 | 否 | 200 | 1 |
| `/full/photos/thumb-0004.svg` | photo-thumbnail | 1075 | 1.05 | 否 | 200 | 1 |
| `/full/photos/thumb-0005.svg` | photo-thumbnail | 1072 | 1.05 | 否 | 200 | 1 |
| `/full/photos/thumb-0006.svg` | photo-thumbnail | 1078 | 1.05 | 否 | 200 | 1 |
| `/full/photos/thumb-0007.svg` | photo-thumbnail | 1089 | 1.06 | 否 | 200 | 1 |
| `/full/photos/thumb-0008.svg` | photo-thumbnail | 1075 | 1.05 | 否 | 200 | 1 |
| `/full/photos/thumb-0009.svg` | photo-thumbnail | 1084 | 1.06 | 否 | 200 | 1 |
| `/full/photos/thumb-0010.svg` | photo-thumbnail | 1084 | 1.06 | 否 | 200 | 1 |
| `/full/photos/photo-0001.svg` | photo-lightbox-image | 2355 | 2.30 | 否 | 200 | 1 |
| `/full/photos/photo-0002.svg` | photo-lightbox-image | 2346 | 2.29 | 否 | 200 | 1 |
| `/full/photos/photo-0003.svg` | photo-lightbox-image | 2347 | 2.29 | 否 | 200 | 1 |
| `/full/photos/photo-0004.svg` | photo-lightbox-image | 2338 | 2.28 | 否 | 200 | 1 |
| `/full/photos/photo-0005.svg` | photo-lightbox-image | 2335 | 2.28 | 否 | 200 | 1 |
| `/full/photos/photo-0006.svg` | photo-lightbox-image | 2341 | 2.29 | 否 | 200 | 1 |
| `/full/photos/photo-0007.svg` | photo-lightbox-image | 2352 | 2.30 | 否 | 200 | 1 |
| `/full/photos/photo-0008.svg` | photo-lightbox-image | 2338 | 2.28 | 否 | 200 | 1 |
| `/full/photos/photo-0009.svg` | photo-lightbox-image | 2347 | 2.29 | 否 | 200 | 1 |
| `/full/photos/photo-0010.svg` | photo-lightbox-image | 2347 | 2.29 | 否 | 200 | 1 |
| `/full/photos/photo-0011.svg` | photo-lightbox-image | 2353 | 2.30 | 否 | 200 | 1 |
| `/full/photos/photo-0012.svg` | photo-lightbox-image | 2347 | 2.29 | 否 | 200 | 1 |
| `/full/assets/ClimatePanel-BHtGlBxK.js` | climate-facet-resource | 4175 | 4.08 | 否 | 200 | 1 |
| `/full/assets/climate-data-C5xvZc9X.js` | climate-facet-resource | 13430 | 13.12 | 否 | 200 | 1 |

### lite-3x-high-tablet

- Build：`TRAIL-LITE-S3-bbf48fd54f46`；终端视口：高配巡检平板视口。
- 去重资源条目：32；首屏字节：248.65 KiB。

| 资源路径 | 角色 | 字节 | KiB | 首屏轨迹视图 | 状态 | 请求次数 |
| --- | --- | ---: | ---: | --- | ---: | ---: |
| `/lite-3x/` | app-document | 849 | 0.83 | 是 | 200 | 3 |
| `/lite-3x/assets/index-DB-xXb0m.js` | app-core-entry | 99826 | 97.49 | 是 | 200 | 3 |
| `/lite-3x/assets/react-runtime-Bt4lNSbZ.js` | react-runtime | 141658 | 138.34 | 是 | 200 | 3 |
| `/lite-3x/assets/index-Cpub4Rlw.css` | app-styles | 12285 | 12.00 | 是 | 200 | 3 |
| `/lite-3x/assets/PhotoPanel-BqG4Pzlt.js` | photo-panel-resource | 4548 | 4.44 | 否 | 200 | 1 |
| `/lite-3x/assets/catalogs-BXpmSGKs.js` | photo-panel-resource | 268 | 0.26 | 否 | 200 | 1 |
| `/lite-3x/assets/photo-catalog-DC3mLOxo.js` | photo-panel-resource | 223308 | 218.07 | 否 | 200 | 1 |
| `/lite-3x/photos/thumb-0001.svg` | photo-thumbnail | 1092 | 1.07 | 否 | 200 | 1 |
| `/lite-3x/photos/thumb-0002.svg` | photo-thumbnail | 1085 | 1.06 | 否 | 200 | 1 |
| `/lite-3x/photos/thumb-0003.svg` | photo-thumbnail | 1082 | 1.06 | 否 | 200 | 1 |
| `/lite-3x/photos/thumb-0004.svg` | photo-thumbnail | 1073 | 1.05 | 否 | 200 | 1 |
| `/lite-3x/photos/thumb-0005.svg` | photo-thumbnail | 1069 | 1.04 | 否 | 200 | 1 |
| `/lite-3x/photos/thumb-0006.svg` | photo-thumbnail | 1074 | 1.05 | 否 | 200 | 1 |
| `/lite-3x/photos/thumb-0007.svg` | photo-thumbnail | 1090 | 1.06 | 否 | 200 | 1 |
| `/lite-3x/photos/thumb-0008.svg` | photo-thumbnail | 1076 | 1.05 | 否 | 200 | 1 |
| `/lite-3x/photos/thumb-0009.svg` | photo-thumbnail | 1084 | 1.06 | 否 | 200 | 1 |
| `/lite-3x/photos/thumb-0010.svg` | photo-thumbnail | 1084 | 1.06 | 否 | 200 | 1 |
| `/lite-3x/photos/thumb-0011.svg` | photo-thumbnail | 1091 | 1.07 | 否 | 200 | 1 |
| `/lite-3x/photos/photo-0001.svg` | photo-lightbox-image | 2355 | 2.30 | 否 | 200 | 1 |
| `/lite-3x/photos/photo-0002.svg` | photo-lightbox-image | 2348 | 2.29 | 否 | 200 | 1 |
| `/lite-3x/photos/photo-0003.svg` | photo-lightbox-image | 2345 | 2.29 | 否 | 200 | 1 |
| `/lite-3x/photos/photo-0004.svg` | photo-lightbox-image | 2336 | 2.28 | 否 | 200 | 1 |
| `/lite-3x/photos/photo-0005.svg` | photo-lightbox-image | 2332 | 2.28 | 否 | 200 | 1 |
| `/lite-3x/photos/photo-0006.svg` | photo-lightbox-image | 2337 | 2.28 | 否 | 200 | 1 |
| `/lite-3x/photos/photo-0007.svg` | photo-lightbox-image | 2353 | 2.30 | 否 | 200 | 1 |
| `/lite-3x/photos/photo-0008.svg` | photo-lightbox-image | 2339 | 2.28 | 否 | 200 | 1 |
| `/lite-3x/photos/photo-0009.svg` | photo-lightbox-image | 2347 | 2.29 | 否 | 200 | 1 |
| `/lite-3x/photos/photo-0010.svg` | photo-lightbox-image | 2347 | 2.29 | 否 | 200 | 1 |
| `/lite-3x/photos/photo-0011.svg` | photo-lightbox-image | 2354 | 2.30 | 否 | 200 | 1 |
| `/lite-3x/photos/photo-0012.svg` | photo-lightbox-image | 2346 | 2.29 | 否 | 200 | 1 |
| `/lite-3x/assets/ClimatePanel-B2DfBwu7.js` | climate-facet-resource | 4175 | 4.08 | 否 | 200 | 1 |
| `/lite-3x/assets/climate-data-h6WyHHmJ.js` | climate-facet-resource | 40021 | 39.08 | 否 | 200 | 1 |

### lite-3x-low-handheld

- Build：`TRAIL-LITE-S3-bbf48fd54f46`；终端视口：低配手持终端视口。
- 去重资源条目：31；首屏字节：248.65 KiB。

| 资源路径 | 角色 | 字节 | KiB | 首屏轨迹视图 | 状态 | 请求次数 |
| --- | --- | ---: | ---: | --- | ---: | ---: |
| `/lite-3x/` | app-document | 849 | 0.83 | 是 | 200 | 3 |
| `/lite-3x/assets/index-DB-xXb0m.js` | app-core-entry | 99826 | 97.49 | 是 | 200 | 3 |
| `/lite-3x/assets/react-runtime-Bt4lNSbZ.js` | react-runtime | 141658 | 138.34 | 是 | 200 | 3 |
| `/lite-3x/assets/index-Cpub4Rlw.css` | app-styles | 12285 | 12.00 | 是 | 200 | 3 |
| `/lite-3x/assets/PhotoPanel-BqG4Pzlt.js` | photo-panel-resource | 4548 | 4.44 | 否 | 200 | 1 |
| `/lite-3x/assets/catalogs-BXpmSGKs.js` | photo-panel-resource | 268 | 0.26 | 否 | 200 | 1 |
| `/lite-3x/assets/photo-catalog-DC3mLOxo.js` | photo-panel-resource | 223308 | 218.07 | 否 | 200 | 1 |
| `/lite-3x/photos/thumb-0001.svg` | photo-thumbnail | 1092 | 1.07 | 否 | 200 | 1 |
| `/lite-3x/photos/thumb-0002.svg` | photo-thumbnail | 1085 | 1.06 | 否 | 200 | 1 |
| `/lite-3x/photos/thumb-0003.svg` | photo-thumbnail | 1082 | 1.06 | 否 | 200 | 1 |
| `/lite-3x/photos/thumb-0004.svg` | photo-thumbnail | 1073 | 1.05 | 否 | 200 | 1 |
| `/lite-3x/photos/thumb-0005.svg` | photo-thumbnail | 1069 | 1.04 | 否 | 200 | 1 |
| `/lite-3x/photos/thumb-0006.svg` | photo-thumbnail | 1074 | 1.05 | 否 | 200 | 1 |
| `/lite-3x/photos/thumb-0007.svg` | photo-thumbnail | 1090 | 1.06 | 否 | 200 | 1 |
| `/lite-3x/photos/thumb-0008.svg` | photo-thumbnail | 1076 | 1.05 | 否 | 200 | 1 |
| `/lite-3x/photos/thumb-0009.svg` | photo-thumbnail | 1084 | 1.06 | 否 | 200 | 1 |
| `/lite-3x/photos/thumb-0010.svg` | photo-thumbnail | 1084 | 1.06 | 否 | 200 | 1 |
| `/lite-3x/photos/photo-0001.svg` | photo-lightbox-image | 2355 | 2.30 | 否 | 200 | 1 |
| `/lite-3x/photos/photo-0002.svg` | photo-lightbox-image | 2348 | 2.29 | 否 | 200 | 1 |
| `/lite-3x/photos/photo-0003.svg` | photo-lightbox-image | 2345 | 2.29 | 否 | 200 | 1 |
| `/lite-3x/photos/photo-0004.svg` | photo-lightbox-image | 2336 | 2.28 | 否 | 200 | 1 |
| `/lite-3x/photos/photo-0005.svg` | photo-lightbox-image | 2332 | 2.28 | 否 | 200 | 1 |
| `/lite-3x/photos/photo-0006.svg` | photo-lightbox-image | 2337 | 2.28 | 否 | 200 | 1 |
| `/lite-3x/photos/photo-0007.svg` | photo-lightbox-image | 2353 | 2.30 | 否 | 200 | 1 |
| `/lite-3x/photos/photo-0008.svg` | photo-lightbox-image | 2339 | 2.28 | 否 | 200 | 1 |
| `/lite-3x/photos/photo-0009.svg` | photo-lightbox-image | 2347 | 2.29 | 否 | 200 | 1 |
| `/lite-3x/photos/photo-0010.svg` | photo-lightbox-image | 2347 | 2.29 | 否 | 200 | 1 |
| `/lite-3x/photos/photo-0011.svg` | photo-lightbox-image | 2354 | 2.30 | 否 | 200 | 1 |
| `/lite-3x/photos/photo-0012.svg` | photo-lightbox-image | 2346 | 2.29 | 否 | 200 | 1 |
| `/lite-3x/assets/ClimatePanel-B2DfBwu7.js` | climate-facet-resource | 4175 | 4.08 | 否 | 200 | 1 |
| `/lite-3x/assets/climate-data-h6WyHHmJ.js` | climate-facet-resource | 40021 | 39.08 | 否 | 200 | 1 |

### lite-high-tablet

- Build：`TRAIL-LITE-S1-7a1328cba0e6`；终端视口：高配巡检平板视口。
- 去重资源条目：32；首屏字节：198.44 KiB。

| 资源路径 | 角色 | 字节 | KiB | 首屏轨迹视图 | 状态 | 请求次数 |
| --- | --- | ---: | ---: | --- | ---: | ---: |
| `/lite/` | app-document | 849 | 0.83 | 是 | 200 | 3 |
| `/lite/assets/index-Cp_kHtD5.js` | app-core-entry | 48406 | 47.27 | 是 | 200 | 3 |
| `/lite/assets/react-runtime-Bt4lNSbZ.js` | react-runtime | 141658 | 138.34 | 是 | 200 | 3 |
| `/lite/assets/index-Cpub4Rlw.css` | app-styles | 12285 | 12.00 | 是 | 200 | 3 |
| `/lite/assets/PhotoPanel-DNGNeTme.js` | photo-panel-resource | 4548 | 4.44 | 否 | 200 | 1 |
| `/lite/assets/catalogs-BW_kbl4V.js` | photo-panel-resource | 268 | 0.26 | 否 | 200 | 1 |
| `/lite/assets/photo-catalog-BOW9vK0M.js` | photo-panel-resource | 74384 | 72.64 | 否 | 200 | 1 |
| `/lite/photos/thumb-0001.svg` | photo-thumbnail | 1092 | 1.07 | 否 | 200 | 1 |
| `/lite/photos/thumb-0002.svg` | photo-thumbnail | 1083 | 1.06 | 否 | 200 | 1 |
| `/lite/photos/thumb-0003.svg` | photo-thumbnail | 1084 | 1.06 | 否 | 200 | 1 |
| `/lite/photos/thumb-0004.svg` | photo-thumbnail | 1075 | 1.05 | 否 | 200 | 1 |
| `/lite/photos/thumb-0005.svg` | photo-thumbnail | 1072 | 1.05 | 否 | 200 | 1 |
| `/lite/photos/thumb-0006.svg` | photo-thumbnail | 1078 | 1.05 | 否 | 200 | 1 |
| `/lite/photos/thumb-0007.svg` | photo-thumbnail | 1089 | 1.06 | 否 | 200 | 1 |
| `/lite/photos/thumb-0008.svg` | photo-thumbnail | 1075 | 1.05 | 否 | 200 | 1 |
| `/lite/photos/thumb-0009.svg` | photo-thumbnail | 1084 | 1.06 | 否 | 200 | 1 |
| `/lite/photos/thumb-0010.svg` | photo-thumbnail | 1084 | 1.06 | 否 | 200 | 1 |
| `/lite/photos/thumb-0011.svg` | photo-thumbnail | 1090 | 1.06 | 否 | 200 | 1 |
| `/lite/photos/photo-0001.svg` | photo-lightbox-image | 2355 | 2.30 | 否 | 200 | 1 |
| `/lite/photos/photo-0002.svg` | photo-lightbox-image | 2346 | 2.29 | 否 | 200 | 1 |
| `/lite/photos/photo-0003.svg` | photo-lightbox-image | 2347 | 2.29 | 否 | 200 | 1 |
| `/lite/photos/photo-0004.svg` | photo-lightbox-image | 2338 | 2.28 | 否 | 200 | 1 |
| `/lite/photos/photo-0005.svg` | photo-lightbox-image | 2335 | 2.28 | 否 | 200 | 1 |
| `/lite/photos/photo-0006.svg` | photo-lightbox-image | 2341 | 2.29 | 否 | 200 | 1 |
| `/lite/photos/photo-0007.svg` | photo-lightbox-image | 2352 | 2.30 | 否 | 200 | 1 |
| `/lite/photos/photo-0008.svg` | photo-lightbox-image | 2338 | 2.28 | 否 | 200 | 1 |
| `/lite/photos/photo-0009.svg` | photo-lightbox-image | 2347 | 2.29 | 否 | 200 | 1 |
| `/lite/photos/photo-0010.svg` | photo-lightbox-image | 2347 | 2.29 | 否 | 200 | 1 |
| `/lite/photos/photo-0011.svg` | photo-lightbox-image | 2353 | 2.30 | 否 | 200 | 1 |
| `/lite/photos/photo-0012.svg` | photo-lightbox-image | 2347 | 2.29 | 否 | 200 | 1 |
| `/lite/assets/ClimatePanel-AVspAKg7.js` | climate-facet-resource | 4175 | 4.08 | 否 | 200 | 1 |
| `/lite/assets/climate-data-C5xvZc9X.js` | climate-facet-resource | 13430 | 13.12 | 否 | 200 | 1 |

### lite-low-handheld

- Build：`TRAIL-LITE-S1-7a1328cba0e6`；终端视口：低配手持终端视口。
- 去重资源条目：31；首屏字节：198.44 KiB。

| 资源路径 | 角色 | 字节 | KiB | 首屏轨迹视图 | 状态 | 请求次数 |
| --- | --- | ---: | ---: | --- | ---: | ---: |
| `/lite/` | app-document | 849 | 0.83 | 是 | 200 | 3 |
| `/lite/assets/index-Cp_kHtD5.js` | app-core-entry | 48406 | 47.27 | 是 | 200 | 3 |
| `/lite/assets/react-runtime-Bt4lNSbZ.js` | react-runtime | 141658 | 138.34 | 是 | 200 | 3 |
| `/lite/assets/index-Cpub4Rlw.css` | app-styles | 12285 | 12.00 | 是 | 200 | 3 |
| `/lite/assets/PhotoPanel-DNGNeTme.js` | photo-panel-resource | 4548 | 4.44 | 否 | 200 | 1 |
| `/lite/assets/catalogs-BW_kbl4V.js` | photo-panel-resource | 268 | 0.26 | 否 | 200 | 1 |
| `/lite/assets/photo-catalog-BOW9vK0M.js` | photo-panel-resource | 74384 | 72.64 | 否 | 200 | 1 |
| `/lite/photos/thumb-0001.svg` | photo-thumbnail | 1092 | 1.07 | 否 | 200 | 1 |
| `/lite/photos/thumb-0002.svg` | photo-thumbnail | 1083 | 1.06 | 否 | 200 | 1 |
| `/lite/photos/thumb-0003.svg` | photo-thumbnail | 1084 | 1.06 | 否 | 200 | 1 |
| `/lite/photos/thumb-0004.svg` | photo-thumbnail | 1075 | 1.05 | 否 | 200 | 1 |
| `/lite/photos/thumb-0005.svg` | photo-thumbnail | 1072 | 1.05 | 否 | 200 | 1 |
| `/lite/photos/thumb-0006.svg` | photo-thumbnail | 1078 | 1.05 | 否 | 200 | 1 |
| `/lite/photos/thumb-0007.svg` | photo-thumbnail | 1089 | 1.06 | 否 | 200 | 1 |
| `/lite/photos/thumb-0008.svg` | photo-thumbnail | 1075 | 1.05 | 否 | 200 | 1 |
| `/lite/photos/thumb-0009.svg` | photo-thumbnail | 1084 | 1.06 | 否 | 200 | 1 |
| `/lite/photos/thumb-0010.svg` | photo-thumbnail | 1084 | 1.06 | 否 | 200 | 1 |
| `/lite/photos/photo-0001.svg` | photo-lightbox-image | 2355 | 2.30 | 否 | 200 | 1 |
| `/lite/photos/photo-0002.svg` | photo-lightbox-image | 2346 | 2.29 | 否 | 200 | 1 |
| `/lite/photos/photo-0003.svg` | photo-lightbox-image | 2347 | 2.29 | 否 | 200 | 1 |
| `/lite/photos/photo-0004.svg` | photo-lightbox-image | 2338 | 2.28 | 否 | 200 | 1 |
| `/lite/photos/photo-0005.svg` | photo-lightbox-image | 2335 | 2.28 | 否 | 200 | 1 |
| `/lite/photos/photo-0006.svg` | photo-lightbox-image | 2341 | 2.29 | 否 | 200 | 1 |
| `/lite/photos/photo-0007.svg` | photo-lightbox-image | 2352 | 2.30 | 否 | 200 | 1 |
| `/lite/photos/photo-0008.svg` | photo-lightbox-image | 2338 | 2.28 | 否 | 200 | 1 |
| `/lite/photos/photo-0009.svg` | photo-lightbox-image | 2347 | 2.29 | 否 | 200 | 1 |
| `/lite/photos/photo-0010.svg` | photo-lightbox-image | 2347 | 2.29 | 否 | 200 | 1 |
| `/lite/photos/photo-0011.svg` | photo-lightbox-image | 2353 | 2.30 | 否 | 200 | 1 |
| `/lite/photos/photo-0012.svg` | photo-lightbox-image | 2347 | 2.29 | 否 | 200 | 1 |
| `/lite/assets/ClimatePanel-AVspAKg7.js` | climate-facet-resource | 4175 | 4.08 | 否 | 200 | 1 |
| `/lite/assets/climate-data-C5xvZc9X.js` | climate-facet-resource | 13430 | 13.12 | 否 | 200 | 1 |

