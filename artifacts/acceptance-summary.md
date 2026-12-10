# GSB 剖面工作台验收报告

- 生成时间：2026-12-10T23:53:31.434Z
- Chromium：159.0.8154.6
- 可执行文件：/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome
- 总判定：PASS（75/75 项检查通过）

| 场景 | 结果 | 首屏 ms | 首屏 KiB | 返回 ms | 往返 KiB | 缩放 P95 ms | >500ms | 几何偏差 px | 错配/陈旧 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| desktop-common-single | PASS | 169.1 | 69.9 | 100.0 | 0.00 | 96.0 | 0 | 0.000 | 0/0 |
| tablet-restricted-duplicate | PASS | 1441.8 | 70.2 | 127.0 | 0.00 | 126.0 | 0 | 0.000 | 0/0 |
| desktop-common-empty | PASS | 202.5 | 69.1 | 100.0 | 0.00 | 112.0 | 0 | 0.000 | 0/0 |
| desktop-common-duplicate-boundary | PASS | 157.1 | 70.2 | 100.0 | 0.00 | 105.0 | 0 | 0.000 | 0/0 |

## 图例版本替换：PASS

- [x] version-v1-consistency: 第一版加载后零错配 — {"ok":true,"version":"LEGEND-2025.1","contentId":"lg-v1-base-8bb224","layerCount":6,"mismatchCount":0,"staleHitCount":0,"mismatches":[]}
- [x] version-v2-consistency: 替换后符号/条目/映射逐层一致 — {"ok":true,"version":"LEGEND-2026.2","contentId":"lg-v2-replaced-reczz","layerCount":6,"mismatchCount":0,"staleHitCount":0,"mismatches":[]}
- [x] version-hash-content: 运行时资源哈希与替换后本地文件一致 — {"hashMismatches":[],"runtime":{"legend-sheet.svg":"58230265fda8310633a7c3d7b3a4e1dff660c851d80417d55333f5813c7241ea","symbols/Qal.svg":"23fad9ceddbd60879cd5d10468058718e199a4bbe7255ae9b91cd77c4a14d170","symbols/K.svg":"f5e1ebf130b4ddb541727c8cbbf9060b04f4a6d6cecabf36f6cc4a4e921bc03d","symbols/J.svg":"7da05d1e5ae6ef7e5ff9aeb1e84e04ed1edeb92e7343557af772f4844b8d0e5c","symbols/T.svg":"f34f62c69d50d288d52dbf2876a2fc5f4d7252142d42d59b3c1f8578b4206bbd","symbols/P.svg":"44e82f7e51a0c0586a927967d8a6b1a48676a05d065f68708ec55dfa58696cc8","symbols/G.svg":"0176444742fcb6ba08552f1bd4ee4bf0b2a5e81f55bc99646438b3d8a4e401f3","legend-map.json":"57f663c3f7b0b33fbf35b775f48711981af2ae922bb1397d9d15bda3c6e06c34"}}
- [x] version-unchanged-cache-or-304: 未替换同名资源按内容缓存复用或经 304 不完整取得 — [{"path":"symbols/Qal.svg","reusedByContentCache":true,"revalidated304":false,"records":[]},{"path":"symbols/P.svg","reusedByContentCache":true,"revalidated304":false,"records":[]},{"path":"symbols/G.svg","reusedByContentCache":true,"revalidated304":false,"records":[]}]
- [x] version-changed-200: 已替换同名资源取得新内容 — {"symbols/K.svg":[{"status":200,"bytes":818}],"symbols/J.svg":[{"status":200,"bytes":796}],"symbols/T.svg":[{"status":200,"bytes":812}],"legend-sheet.svg":[{"status":200,"bytes":1712}],"legend-map.json":[{"status":200,"bytes":1402}]}
- [x] version-roundtrip-state: 新版本往返后不回退旧图层 — {"changedFields":[],"bytesKiB":0}
- [x] version-after-return: 返回后仍为第二版且零陈旧命中 — {"ok":true,"version":"LEGEND-2026.2","contentId":"lg-v2-replaced-reczz","layerCount":6,"mismatchCount":0,"staleHitCount":0,"mismatches":[]}
- [x] version-v2-empty-profile: 第二版下图例一致性覆盖empty-profile — {"boundaryConsistency":{"ok":true,"version":"LEGEND-2026.2","contentId":"lg-v2-replaced-reczz","layerCount":0,"mismatchCount":0,"staleHitCount":0,"mismatches":[]},"markerReport":{"expected":0,"rowCount":0,"domGroupCount":0,"rows":[],"domGroups":[]}}
- [x] version-v2-duplicate-marks: 第二版下图例一致性覆盖duplicate-marks — {"boundaryConsistency":{"ok":true,"version":"LEGEND-2026.2","contentId":"lg-v2-replaced-reczz","layerCount":6,"mismatchCount":0,"staleHitCount":0,"mismatches":[]},"markerReport":{"expected":8,"rowCount":8,"domGroupCount":8,"rows":[{"occurrenceId":"ZK-07-R01","groupId":"MG-01","recordNo":"DM-001"},{"occurrenceId":"ZK-07-R02","groupId":"MG-01","recordNo":"DM-002"},{"occurrenceId":"ZK-07-R03","groupId":"MG-01","recordNo":"DM-003"},{"occurrenceId":"ZK-12-R01","groupId":"MG-02","recordNo":"DM-004"},{"occurrenceId":"ZK-12-R02","groupId":"MG-02","recordNo":"DM-005"},{"occurrenceId":"ZK-18-R01","groupId":"MG-03","recordNo":"DM-006"},{"occurrenceId":"ZK-18-R02","groupId":"MG-03","recordNo":"DM-007"},{"occurrenceId":"ZK-21-R01","groupId":"MG-04","recordNo":"DM-008"}],"domGroups":[{"occurrenceId":"ZK-07-R01","groupId":"MG-01","x":166.48332977294922,"y":451.37188720703125},{"occurrenceId":"ZK-07-R02","groupId":"MG-01","x":244.08333587646484,"y":459.4552001953125},{"occurrenceId":"ZK-07-R03","groupId":"MG-01","x":321.68333435058594,"y":451.37188720703125},{"occurrenceId":"ZK-12-R01","groupId":"MG-02","x":455.8666687011719,"y":540.2885437011719},{"occurrenceId":"ZK-12-R02","groupId":"MG-02","x":533.4666748046875,"y":540.2885437011719},{"occurrenceId":"ZK-18-R01","groupId":"MG-03","x":690.2833251953125,"y":475.62188720703125},{"occurrenceId":"ZK-18-R02","groupId":"MG-03","x":767.8833312988281,"y":475.62188720703125},{"occurrenceId":"ZK-21-R01","groupId":"MG-04","x":882.6666870117188,"y":676.0885314941406}]}}

## 失败检查

无。
