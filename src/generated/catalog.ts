import type { FilterOption, MaterialSummary } from '../types';

export const catalog: MaterialSummary[] = [
  {
    "id": "m01",
    "code": "钢-001",
    "name": "热轧钢板",
    "material": "metal",
    "materialLabel": "金属",
    "specs": [
      "1200×2400×12",
      "1500×3000×10"
    ],
    "primarySpec": "1200×2400×12",
    "dimensions": "1200×2400×12",
    "stock": 38,
    "unit": "张",
    "location": "A2 堆场",
    "condition": "A2 级 · 状态良好",
    "image": "/images/metal.svg?v=0883da9d6b",
    "images": [
      "/images/metal.svg?v=0883da9d6b",
      "/images/concrete.svg?v=67319be174"
    ],
    "inspectedAt": "2026-12-06",
    "revision": "300d7d86529dbf9a"
  },
  {
    "id": "m02",
    "code": "钢-002",
    "name": "焊接工字钢",
    "material": "metal",
    "materialLabel": "金属",
    "specs": [
      "200×100×40",
      "300×150×45"
    ],
    "primarySpec": "200×100×40",
    "dimensions": "200×100×40",
    "stock": 16,
    "unit": "根",
    "location": "B1 钢构区",
    "condition": "A1 级 · 精选存量",
    "image": "/images/metal.svg?v=0883da9d6b",
    "images": [
      "/images/metal.svg?v=0883da9d6b",
      "/images/glass.svg?v=60b866a30d"
    ],
    "inspectedAt": "2026-12-07",
    "revision": "49aaa881a1b5e789"
  },
  {
    "id": "m03",
    "code": "钢-003",
    "name": "幕墙铝型材",
    "material": "metal",
    "materialLabel": "金属",
    "specs": [
      "80×40×2.0"
    ],
    "primarySpec": "80×40×2.0",
    "dimensions": "80×40×2.0",
    "stock": 124,
    "unit": "支",
    "location": "A1 室内仓",
    "condition": "B 级 · 批量可用",
    "image": "/images/metal.svg?v=0883da9d6b",
    "images": [
      "/images/metal.svg?v=0883da9d6b",
      "/images/plastic.svg?v=6ab9a08f4e"
    ],
    "inspectedAt": "2026-12-08",
    "revision": "4833205b7e75c9ef"
  },
  {
    "id": "m04",
    "code": "钢-004",
    "name": "无缝钢管",
    "material": "metal",
    "materialLabel": "金属",
    "specs": [
      "Ø48×3.0",
      "Ø60×3.5"
    ],
    "primarySpec": "Ø48×3.0",
    "dimensions": "Ø48×3.0",
    "stock": 73,
    "unit": "根",
    "location": "B2 管材区",
    "condition": "A2 级 · 状态良好",
    "image": "/images/metal.svg?v=0883da9d6b",
    "images": [
      "/images/metal.svg?v=0883da9d6b",
      "/images/brick.svg?v=67ad3575dd"
    ],
    "inspectedAt": "2026-12-09",
    "revision": "31223b09aa4764a2"
  },
  {
    "id": "m05",
    "code": "钢-005",
    "name": "不锈钢板",
    "material": "metal",
    "materialLabel": "金属",
    "specs": [
      "1200×2400×3"
    ],
    "primarySpec": "1200×2400×3",
    "dimensions": "1200×2400×3",
    "stock": 9,
    "unit": "张",
    "location": "A2 堆场",
    "condition": "A1 级 · 精选存量",
    "image": "/images/metal.svg?v=0883da9d6b",
    "images": [
      "/images/metal.svg?v=0883da9d6b",
      "/images/metal.svg?v=0883da9d6b"
    ],
    "inspectedAt": "2026-12-10",
    "revision": "226d6e40e12eaf00"
  },
  {
    "id": "m06",
    "code": "钢-006",
    "name": "螺纹钢筋",
    "material": "metal",
    "materialLabel": "金属",
    "specs": [
      "Ø12×9000"
    ],
    "primarySpec": "Ø12×9000",
    "dimensions": "Ø12×9000",
    "stock": 210,
    "unit": "根",
    "location": "C1 长料区",
    "condition": "B 级 · 批量可用",
    "image": "/images/metal.svg?v=0883da9d6b",
    "images": [
      "/images/metal.svg?v=0883da9d6b",
      "/images/wood.svg?v=1f4fc1a10d"
    ],
    "inspectedAt": "2026-12-06",
    "revision": "554f2d2c90ab679e"
  },
  {
    "id": "m07",
    "code": "钢-007",
    "name": "铝合金板",
    "material": "metal",
    "materialLabel": "金属",
    "specs": [
      "1500×3000×2.5"
    ],
    "primarySpec": "1500×3000×2.5",
    "dimensions": "1500×3000×2.5",
    "stock": 21,
    "unit": "张",
    "location": "A1 室内仓",
    "condition": "A2 级 · 状态良好",
    "image": "/images/metal.svg?v=0883da9d6b",
    "images": [
      "/images/metal.svg?v=0883da9d6b",
      "/images/concrete.svg?v=67319be174"
    ],
    "inspectedAt": "2026-12-07",
    "revision": "e18f8b9c02823b7b"
  },
  {
    "id": "m08",
    "code": "木-001",
    "name": "松木建筑模板",
    "material": "wood",
    "materialLabel": "木材",
    "specs": [
      "2400×1220×18"
    ],
    "primarySpec": "2400×1220×18",
    "dimensions": "2400×1220×18",
    "stock": 46,
    "unit": "张",
    "location": "D1 木料棚",
    "condition": "A2 级 · 状态良好",
    "image": "/images/wood.svg?v=1f4fc1a10d",
    "images": [
      "/images/wood.svg?v=1f4fc1a10d",
      "/images/glass.svg?v=60b866a30d"
    ],
    "inspectedAt": "2026-12-08",
    "revision": "0781627a1245714c"
  },
  {
    "id": "m09",
    "code": "木-002",
    "name": "覆膜多层板",
    "material": "wood",
    "materialLabel": "木材",
    "specs": [
      "2400×1220×15"
    ],
    "primarySpec": "2400×1220×15",
    "dimensions": "2400×1220×15",
    "stock": 31,
    "unit": "张",
    "location": "D1 木料棚",
    "condition": "A2 级 · 状态良好",
    "image": "/images/wood.svg?v=1f4fc1a10d",
    "images": [
      "/images/wood.svg?v=1f4fc1a10d",
      "/images/plastic.svg?v=6ab9a08f4e"
    ],
    "inspectedAt": "2026-12-09",
    "revision": "565e8cb34fda9d67"
  },
  {
    "id": "m10",
    "code": "木-003",
    "name": "防腐木方",
    "material": "wood",
    "materialLabel": "木材",
    "specs": [
      "1800×900×25"
    ],
    "primarySpec": "1800×900×25",
    "dimensions": "1800×900×25",
    "stock": 58,
    "unit": "件",
    "location": "D2 室外区",
    "condition": "A2 级 · 状态良好",
    "image": "/images/wood.svg?v=1f4fc1a10d",
    "images": [
      "/images/wood.svg?v=1f4fc1a10d",
      "/images/brick.svg?v=67ad3575dd"
    ],
    "inspectedAt": "2026-12-10",
    "revision": "77f65891b682fac4"
  },
  {
    "id": "m11",
    "code": "木-004",
    "name": "旧建筑木梁",
    "material": "wood",
    "materialLabel": "木材",
    "specs": [
      "120×120×4000"
    ],
    "primarySpec": "120×120×4000",
    "dimensions": "120×120×4000",
    "stock": 12,
    "unit": "根",
    "location": "D2 室外区",
    "condition": "A1 级 · 精选存量",
    "image": "/images/wood.svg?v=1f4fc1a10d",
    "images": [
      "/images/wood.svg?v=1f4fc1a10d",
      "/images/metal.svg?v=0883da9d6b"
    ],
    "inspectedAt": "2026-12-06",
    "revision": "d15ef9abdc8084bb"
  },
  {
    "id": "m12",
    "code": "木-005",
    "name": "胶合板托盘料",
    "material": "wood",
    "materialLabel": "木材",
    "specs": [
      "1200×1000×14"
    ],
    "primarySpec": "1200×1000×14",
    "dimensions": "1200×1000×14",
    "stock": 88,
    "unit": "张",
    "location": "D3 周转区",
    "condition": "A2 级 · 状态良好",
    "image": "/images/wood.svg?v=1f4fc1a10d",
    "images": [
      "/images/wood.svg?v=1f4fc1a10d",
      "/images/wood.svg?v=1f4fc1a10d"
    ],
    "inspectedAt": "2026-12-07",
    "revision": "0fbad430b8249aea"
  },
  {
    "id": "m13",
    "code": "木-006",
    "name": "实木地板坯料",
    "material": "wood",
    "materialLabel": "木材",
    "specs": [
      "910×125×18"
    ],
    "primarySpec": "910×125×18",
    "dimensions": "910×125×18",
    "stock": 64,
    "unit": "箱",
    "location": "D3 周转区",
    "condition": "A2 级 · 状态良好",
    "image": "/images/wood.svg?v=1f4fc1a10d",
    "images": [
      "/images/wood.svg?v=1f4fc1a10d",
      "/images/concrete.svg?v=67319be174"
    ],
    "inspectedAt": "2026-12-08",
    "revision": "73abc50c3fdc41d7"
  },
  {
    "id": "m14",
    "code": "木-007",
    "name": "竹胶模板",
    "material": "wood",
    "materialLabel": "木材",
    "specs": [
      "1830×915×15"
    ],
    "primarySpec": "1830×915×15",
    "dimensions": "1830×915×15",
    "stock": 19,
    "unit": "张",
    "location": "D1 木料棚",
    "condition": "A1 级 · 精选存量",
    "image": "/images/wood.svg?v=1f4fc1a10d",
    "images": [
      "/images/wood.svg?v=1f4fc1a10d",
      "/images/glass.svg?v=60b866a30d"
    ],
    "inspectedAt": "2026-12-09",
    "revision": "55d6e7ef26ccd573"
  },
  {
    "id": "m15",
    "code": "砼-001",
    "name": "预制混凝土叠合板",
    "material": "concrete",
    "materialLabel": "混凝土",
    "specs": [
      "2400×1200×80"
    ],
    "primarySpec": "2400×1200×80",
    "dimensions": "2400×1200×80",
    "stock": 24,
    "unit": "块",
    "location": "E1 构件区",
    "condition": "A2 级 · 状态良好",
    "image": "/images/concrete.svg?v=67319be174",
    "images": [
      "/images/concrete.svg?v=67319be174",
      "/images/plastic.svg?v=6ab9a08f4e"
    ],
    "inspectedAt": "2026-12-10",
    "revision": "e0586d6abaec3f72"
  },
  {
    "id": "m16",
    "code": "砼-002",
    "name": "混凝土路缘石",
    "material": "concrete",
    "materialLabel": "混凝土",
    "specs": [
      "600×600×50"
    ],
    "primarySpec": "600×600×50",
    "dimensions": "600×600×50",
    "stock": 132,
    "unit": "块",
    "location": "E3 铺装区",
    "condition": "B 级 · 批量可用",
    "image": "/images/concrete.svg?v=67319be174",
    "images": [
      "/images/concrete.svg?v=67319be174",
      "/images/brick.svg?v=67ad3575dd"
    ],
    "inspectedAt": "2026-12-06",
    "revision": "e7e640c99f497090"
  },
  {
    "id": "m17",
    "code": "砼-003",
    "name": "钢筋混凝土梁",
    "material": "concrete",
    "materialLabel": "混凝土",
    "specs": [
      "300×450×3000"
    ],
    "primarySpec": "300×450×3000",
    "dimensions": "300×450×3000",
    "stock": 7,
    "unit": "根",
    "location": "E1 构件区",
    "condition": "A1 级 · 精选存量",
    "image": "/images/concrete.svg?v=67319be174",
    "images": [
      "/images/concrete.svg?v=67319be174",
      "/images/metal.svg?v=0883da9d6b"
    ],
    "inspectedAt": "2026-12-07",
    "revision": "21eb2c182f059123"
  },
  {
    "id": "m18",
    "code": "砼-004",
    "name": "混凝土空心砌块",
    "material": "concrete",
    "materialLabel": "混凝土",
    "specs": [
      "390×190×190"
    ],
    "primarySpec": "390×190×190",
    "dimensions": "390×190×190",
    "stock": 340,
    "unit": "块",
    "location": "E2 砌块区",
    "condition": "B 级 · 批量可用",
    "image": "/images/concrete.svg?v=67319be174",
    "images": [
      "/images/concrete.svg?v=67319be174",
      "/images/wood.svg?v=1f4fc1a10d"
    ],
    "inspectedAt": "2026-12-08",
    "revision": "be444aabae34b309"
  },
  {
    "id": "m19",
    "code": "砼-005",
    "name": "预制楼梯段",
    "material": "concrete",
    "materialLabel": "混凝土",
    "specs": [
      "1200×2800×180"
    ],
    "primarySpec": "1200×2800×180",
    "dimensions": "1200×2800×180",
    "stock": 4,
    "unit": "段",
    "location": "E1 构件区",
    "condition": "A1 级 · 精选存量",
    "image": "/images/concrete.svg?v=67319be174",
    "images": [
      "/images/concrete.svg?v=67319be174",
      "/images/concrete.svg?v=67319be174"
    ],
    "inspectedAt": "2026-12-09",
    "revision": "f257e94a8273d43f"
  },
  {
    "id": "m20",
    "code": "砼-006",
    "name": "混凝土排水管",
    "material": "concrete",
    "materialLabel": "混凝土",
    "specs": [
      "Ø600×2000"
    ],
    "primarySpec": "Ø600×2000",
    "dimensions": "Ø600×2000",
    "stock": 11,
    "unit": "节",
    "location": "E3 铺装区",
    "condition": "A1 级 · 精选存量",
    "image": "/images/concrete.svg?v=67319be174",
    "images": [
      "/images/concrete.svg?v=67319be174",
      "/images/glass.svg?v=60b866a30d"
    ],
    "inspectedAt": "2026-12-10",
    "revision": "80eebef23f079206"
  },
  {
    "id": "m21",
    "code": "砼-007",
    "name": "再生混凝土砖",
    "material": "concrete",
    "materialLabel": "混凝土",
    "specs": [
      "240×115×53"
    ],
    "primarySpec": "240×115×53",
    "dimensions": "240×115×53",
    "stock": 420,
    "unit": "块",
    "location": "E2 砌块区",
    "condition": "B 级 · 批量可用",
    "image": "/images/concrete.svg?v=67319be174",
    "images": [
      "/images/concrete.svg?v=67319be174",
      "/images/plastic.svg?v=6ab9a08f4e"
    ],
    "inspectedAt": "2026-12-06",
    "revision": "2602715a2865f53c"
  },
  {
    "id": "m22",
    "code": "玻-001",
    "name": "中空玻璃单元",
    "material": "glass",
    "materialLabel": "玻璃",
    "specs": [
      "1000×2000×6"
    ],
    "primarySpec": "1000×2000×6",
    "dimensions": "1000×2000×6",
    "stock": 6,
    "unit": "樘",
    "location": "F1 玻璃架",
    "condition": "A1 级 · 精选存量",
    "image": "/images/glass.svg?v=60b866a30d",
    "images": [
      "/images/glass.svg?v=60b866a30d",
      "/images/brick.svg?v=67ad3575dd"
    ],
    "inspectedAt": "2026-12-07",
    "revision": "cff15a2da0cae302"
  },
  {
    "id": "m23",
    "code": "玻-002",
    "name": "钢化玻璃板",
    "material": "glass",
    "materialLabel": "玻璃",
    "specs": [
      "1200×2400×8"
    ],
    "primarySpec": "1200×2400×8",
    "dimensions": "1200×2400×8",
    "stock": 17,
    "unit": "张",
    "location": "F1 玻璃架",
    "condition": "A1 级 · 精选存量",
    "image": "/images/glass.svg?v=60b866a30d",
    "images": [
      "/images/glass.svg?v=60b866a30d",
      "/images/metal.svg?v=0883da9d6b"
    ],
    "inspectedAt": "2026-12-08",
    "revision": "1e92dfde0cc91b95"
  },
  {
    "id": "m24",
    "code": "玻-003",
    "name": "夹胶玻璃",
    "material": "glass",
    "materialLabel": "玻璃",
    "specs": [
      "1800×2400×10"
    ],
    "primarySpec": "1800×2400×10",
    "dimensions": "1800×2400×10",
    "stock": 8,
    "unit": "张",
    "location": "F2 立放区",
    "condition": "A1 级 · 精选存量",
    "image": "/images/glass.svg?v=60b866a30d",
    "images": [
      "/images/glass.svg?v=60b866a30d",
      "/images/wood.svg?v=1f4fc1a10d"
    ],
    "inspectedAt": "2026-12-09",
    "revision": "ee1e6e44cb4e35d1"
  },
  {
    "id": "m25",
    "code": "玻-004",
    "name": "防火玻璃",
    "material": "glass",
    "materialLabel": "玻璃",
    "specs": [
      "1200×2400×12"
    ],
    "primarySpec": "1200×2400×12",
    "dimensions": "1200×2400×12",
    "stock": 5,
    "unit": "张",
    "location": "F2 立放区",
    "condition": "A1 级 · 精选存量",
    "image": "/images/glass.svg?v=60b866a30d",
    "images": [
      "/images/glass.svg?v=60b866a30d",
      "/images/concrete.svg?v=67319be174"
    ],
    "inspectedAt": "2026-12-10",
    "revision": "3f1978f772867de6"
  },
  {
    "id": "m26",
    "code": "玻-005",
    "name": "玻璃幕墙板块",
    "material": "glass",
    "materialLabel": "玻璃",
    "specs": [
      "1500×3000×10"
    ],
    "primarySpec": "1500×3000×10",
    "dimensions": "1500×3000×10",
    "stock": 13,
    "unit": "块",
    "location": "F1 玻璃架",
    "condition": "A1 级 · 精选存量",
    "image": "/images/glass.svg?v=60b866a30d",
    "images": [
      "/images/glass.svg?v=60b866a30d",
      "/images/glass.svg?v=60b866a30d"
    ],
    "inspectedAt": "2026-12-06",
    "revision": "d23a6504573cb667"
  },
  {
    "id": "m27",
    "code": "玻-006",
    "name": "磨砂玻璃",
    "material": "glass",
    "materialLabel": "玻璃",
    "specs": [
      "1000×2000×5"
    ],
    "primarySpec": "1000×2000×5",
    "dimensions": "1000×2000×5",
    "stock": 23,
    "unit": "张",
    "location": "F2 立放区",
    "condition": "A2 级 · 状态良好",
    "image": "/images/glass.svg?v=60b866a30d",
    "images": [
      "/images/glass.svg?v=60b866a30d",
      "/images/plastic.svg?v=6ab9a08f4e"
    ],
    "inspectedAt": "2026-12-07",
    "revision": "3d25af35558002cf"
  },
  {
    "id": "m28",
    "code": "玻-007",
    "name": "Low-E 玻璃",
    "material": "glass",
    "materialLabel": "玻璃",
    "specs": [
      "1200×2000×6"
    ],
    "primarySpec": "1200×2000×6",
    "dimensions": "1200×2000×6",
    "stock": 10,
    "unit": "张",
    "location": "F1 玻璃架",
    "condition": "A1 级 · 精选存量",
    "image": "/images/glass.svg?v=60b866a30d",
    "images": [
      "/images/glass.svg?v=60b866a30d",
      "/images/brick.svg?v=67ad3575dd"
    ],
    "inspectedAt": "2026-12-08",
    "revision": "bdd558e9ea8635b6"
  },
  {
    "id": "m29",
    "code": "塑-001",
    "name": "PVC 建筑模板",
    "material": "plastic",
    "materialLabel": "塑料",
    "specs": [
      "1200×2400×15"
    ],
    "primarySpec": "1200×2400×15",
    "dimensions": "1200×2400×15",
    "stock": 27,
    "unit": "张",
    "location": "G1 塑料区",
    "condition": "A2 级 · 状态良好",
    "image": "/images/plastic.svg?v=6ab9a08f4e",
    "images": [
      "/images/plastic.svg?v=6ab9a08f4e",
      "/images/metal.svg?v=0883da9d6b"
    ],
    "inspectedAt": "2026-12-09",
    "revision": "a52e30483211b663"
  },
  {
    "id": "m30",
    "code": "塑-002",
    "name": "聚碳酸酯板",
    "material": "plastic",
    "materialLabel": "塑料",
    "specs": [
      "1000×2000×3"
    ],
    "primarySpec": "1000×2000×3",
    "dimensions": "1000×2000×3",
    "stock": 44,
    "unit": "张",
    "location": "G1 塑料区",
    "condition": "A2 级 · 状态良好",
    "image": "/images/plastic.svg?v=6ab9a08f4e",
    "images": [
      "/images/plastic.svg?v=6ab9a08f4e",
      "/images/wood.svg?v=1f4fc1a10d"
    ],
    "inspectedAt": "2026-12-10",
    "revision": "1792a9a65efa3e9c"
  },
  {
    "id": "m31",
    "code": "塑-003",
    "name": "HDPE 板材",
    "material": "plastic",
    "materialLabel": "塑料",
    "specs": [
      "800×600×5"
    ],
    "primarySpec": "800×600×5",
    "dimensions": "800×600×5",
    "stock": 62,
    "unit": "张",
    "location": "G2 原料区",
    "condition": "A2 级 · 状态良好",
    "image": "/images/plastic.svg?v=6ab9a08f4e",
    "images": [
      "/images/plastic.svg?v=6ab9a08f4e",
      "/images/concrete.svg?v=67319be174"
    ],
    "inspectedAt": "2026-12-06",
    "revision": "373112d089002ab9"
  },
  {
    "id": "m32",
    "code": "塑-004",
    "name": "PVC 排水管",
    "material": "plastic",
    "materialLabel": "塑料",
    "specs": [
      "Ø110×3000"
    ],
    "primarySpec": "Ø110×3000",
    "dimensions": "Ø110×3000",
    "stock": 96,
    "unit": "根",
    "location": "G2 原料区",
    "condition": "A2 级 · 状态良好",
    "image": "/images/plastic.svg?v=6ab9a08f4e",
    "images": [
      "/images/plastic.svg?v=6ab9a08f4e",
      "/images/glass.svg?v=60b866a30d"
    ],
    "inspectedAt": "2026-12-07",
    "revision": "feda22a9173467be"
  },
  {
    "id": "m33",
    "code": "塑-005",
    "name": "塑料托盘料",
    "material": "plastic",
    "materialLabel": "塑料",
    "specs": [
      "1200×1000×150"
    ],
    "primarySpec": "1200×1000×150",
    "dimensions": "1200×1000×150",
    "stock": 35,
    "unit": "个",
    "location": "G3 周转区",
    "condition": "A2 级 · 状态良好",
    "image": "/images/plastic.svg?v=6ab9a08f4e",
    "images": [
      "/images/plastic.svg?v=6ab9a08f4e",
      "/images/plastic.svg?v=6ab9a08f4e"
    ],
    "inspectedAt": "2026-12-08",
    "revision": "026b3dffdae91d40"
  },
  {
    "id": "m34",
    "code": "塑-006",
    "name": "亚克力板",
    "material": "plastic",
    "materialLabel": "塑料",
    "specs": [
      "1000×2000×4"
    ],
    "primarySpec": "1000×2000×4",
    "dimensions": "1000×2000×4",
    "stock": 18,
    "unit": "张",
    "location": "G1 塑料区",
    "condition": "A1 级 · 精选存量",
    "image": "/images/plastic.svg?v=6ab9a08f4e",
    "images": [
      "/images/plastic.svg?v=6ab9a08f4e",
      "/images/brick.svg?v=67ad3575dd"
    ],
    "inspectedAt": "2026-12-09",
    "revision": "51b34233f18f3bc1"
  },
  {
    "id": "m35",
    "code": "塑-007",
    "name": "塑木地板",
    "material": "plastic",
    "materialLabel": "塑料",
    "specs": [
      "140×25×3000"
    ],
    "primarySpec": "140×25×3000",
    "dimensions": "140×25×3000",
    "stock": 118,
    "unit": "根",
    "location": "G3 周转区",
    "condition": "B 级 · 批量可用",
    "image": "/images/plastic.svg?v=6ab9a08f4e",
    "images": [
      "/images/plastic.svg?v=6ab9a08f4e",
      "/images/metal.svg?v=0883da9d6b"
    ],
    "inspectedAt": "2026-12-10",
    "revision": "6cc179c3338b9889"
  },
  {
    "id": "m36",
    "code": "砖-001",
    "name": "烧结红砖",
    "material": "brick",
    "materialLabel": "砖石",
    "specs": [
      "240×115×53"
    ],
    "primarySpec": "240×115×53",
    "dimensions": "240×115×53",
    "stock": 560,
    "unit": "块",
    "location": "H1 砖垛",
    "condition": "B 级 · 批量可用",
    "image": "/images/brick.svg?v=67ad3575dd",
    "images": [
      "/images/brick.svg?v=67ad3575dd",
      "/images/wood.svg?v=1f4fc1a10d"
    ],
    "inspectedAt": "2026-12-06",
    "revision": "bd66de58683d8edf"
  },
  {
    "id": "m37",
    "code": "砖-002",
    "name": "再生混凝土砖",
    "material": "brick",
    "materialLabel": "砖石",
    "specs": [
      "200×100×40"
    ],
    "primarySpec": "200×100×40",
    "dimensions": "200×100×40",
    "stock": 280,
    "unit": "块",
    "location": "H1 砖垛",
    "condition": "B 级 · 批量可用",
    "image": "/images/brick.svg?v=67ad3575dd",
    "images": [
      "/images/brick.svg?v=67ad3575dd",
      "/images/concrete.svg?v=67319be174"
    ],
    "inspectedAt": "2026-12-07",
    "revision": "cddf2dd5ff6a8d8d"
  },
  {
    "id": "m38",
    "code": "砖-003",
    "name": "陶土空心砖",
    "material": "brick",
    "materialLabel": "砖石",
    "specs": [
      "390×190×190"
    ],
    "primarySpec": "390×190×190",
    "dimensions": "390×190×190",
    "stock": 96,
    "unit": "块",
    "location": "H2 砌块区",
    "condition": "A2 级 · 状态良好",
    "image": "/images/brick.svg?v=67ad3575dd",
    "images": [
      "/images/brick.svg?v=67ad3575dd",
      "/images/glass.svg?v=60b866a30d"
    ],
    "inspectedAt": "2026-12-08",
    "revision": "6a6324d814f64f82"
  },
  {
    "id": "m39",
    "code": "砖-004",
    "name": "耐火砖",
    "material": "brick",
    "materialLabel": "砖石",
    "specs": [
      "230×114×65"
    ],
    "primarySpec": "230×114×65",
    "dimensions": "230×114×65",
    "stock": 73,
    "unit": "块",
    "location": "H2 砌块区",
    "condition": "A2 级 · 状态良好",
    "image": "/images/brick.svg?v=67ad3575dd",
    "images": [
      "/images/brick.svg?v=67ad3575dd",
      "/images/plastic.svg?v=6ab9a08f4e"
    ],
    "inspectedAt": "2026-12-09",
    "revision": "f2586d808634c20a"
  },
  {
    "id": "m40",
    "code": "砖-005",
    "name": "灰砂砖",
    "material": "brick",
    "materialLabel": "砖石",
    "specs": [
      "240×115×53"
    ],
    "primarySpec": "240×115×53",
    "dimensions": "240×115×53",
    "stock": 610,
    "unit": "块",
    "location": "H1 砖垛",
    "condition": "B 级 · 批量可用",
    "image": "/images/brick.svg?v=67ad3575dd",
    "images": [
      "/images/brick.svg?v=67ad3575dd",
      "/images/brick.svg?v=67ad3575dd"
    ],
    "inspectedAt": "2026-12-10",
    "revision": "59567bca675931b4"
  },
  {
    "id": "m41",
    "code": "砖-006",
    "name": "路沿砖",
    "material": "brick",
    "materialLabel": "砖石",
    "specs": [
      "500×250×80"
    ],
    "primarySpec": "500×250×80",
    "dimensions": "500×250×80",
    "stock": 58,
    "unit": "块",
    "location": "H3 室外区",
    "condition": "A2 级 · 状态良好",
    "image": "/images/brick.svg?v=67ad3575dd",
    "images": [
      "/images/brick.svg?v=67ad3575dd",
      "/images/metal.svg?v=0883da9d6b"
    ],
    "inspectedAt": "2026-12-06",
    "revision": "2395261b4362d4d3"
  },
  {
    "id": "m42",
    "code": "砖-007",
    "name": "旧青砖",
    "material": "brick",
    "materialLabel": "砖石",
    "specs": [
      "240×120×50"
    ],
    "primarySpec": "240×120×50",
    "dimensions": "240×120×50",
    "stock": 145,
    "unit": "块",
    "location": "H3 室外区",
    "condition": "B 级 · 批量可用",
    "image": "/images/brick.svg?v=67ad3575dd",
    "images": [
      "/images/brick.svg?v=67ad3575dd",
      "/images/wood.svg?v=1f4fc1a10d"
    ],
    "inspectedAt": "2026-12-07",
    "revision": "f65773ae3d9cc686"
  }
];

export const catalogRevisions: Record<string, string> = {
  "m01": "300d7d86529dbf9a",
  "m02": "49aaa881a1b5e789",
  "m03": "4833205b7e75c9ef",
  "m04": "31223b09aa4764a2",
  "m05": "226d6e40e12eaf00",
  "m06": "554f2d2c90ab679e",
  "m07": "e18f8b9c02823b7b",
  "m08": "0781627a1245714c",
  "m09": "565e8cb34fda9d67",
  "m10": "77f65891b682fac4",
  "m11": "d15ef9abdc8084bb",
  "m12": "0fbad430b8249aea",
  "m13": "73abc50c3fdc41d7",
  "m14": "55d6e7ef26ccd573",
  "m15": "e0586d6abaec3f72",
  "m16": "e7e640c99f497090",
  "m17": "21eb2c182f059123",
  "m18": "be444aabae34b309",
  "m19": "f257e94a8273d43f",
  "m20": "80eebef23f079206",
  "m21": "2602715a2865f53c",
  "m22": "cff15a2da0cae302",
  "m23": "1e92dfde0cc91b95",
  "m24": "ee1e6e44cb4e35d1",
  "m25": "3f1978f772867de6",
  "m26": "d23a6504573cb667",
  "m27": "3d25af35558002cf",
  "m28": "bdd558e9ea8635b6",
  "m29": "a52e30483211b663",
  "m30": "1792a9a65efa3e9c",
  "m31": "373112d089002ab9",
  "m32": "feda22a9173467be",
  "m33": "026b3dffdae91d40",
  "m34": "51b34233f18f3bc1",
  "m35": "6cc179c3338b9889",
  "m36": "bd66de58683d8edf",
  "m37": "cddf2dd5ff6a8d8d",
  "m38": "6a6324d814f64f82",
  "m39": "f2586d808634c20a",
  "m40": "59567bca675931b4",
  "m41": "2395261b4362d4d3",
  "m42": "f65773ae3d9cc686"
};

export const materialOptions: FilterOption[] = [
  {
    "value": "all",
    "label": "全部材质",
    "count": 42
  },
  {
    "value": "metal",
    "label": "金属",
    "count": 7
  },
  {
    "value": "wood",
    "label": "木材",
    "count": 7
  },
  {
    "value": "concrete",
    "label": "混凝土",
    "count": 7
  },
  {
    "value": "glass",
    "label": "玻璃",
    "count": 7
  },
  {
    "value": "plastic",
    "label": "塑料",
    "count": 7
  },
  {
    "value": "brick",
    "label": "砖石",
    "count": 7
  }
];

export const specOptions: FilterOption[] = [
  {
    "value": "all",
    "label": "全部规格",
    "count": 42
  },
  {
    "value": "1200×2400×12",
    "label": "1200×2400×12",
    "count": 2
  },
  {
    "value": "1500×3000×10",
    "label": "1500×3000×10",
    "count": 2
  },
  {
    "value": "200×100×40",
    "label": "200×100×40",
    "count": 2
  },
  {
    "value": "300×150×45",
    "label": "300×150×45",
    "count": 1
  },
  {
    "value": "80×40×2.0",
    "label": "80×40×2.0",
    "count": 1
  },
  {
    "value": "Ø48×3.0",
    "label": "Ø48×3.0",
    "count": 1
  },
  {
    "value": "Ø60×3.5",
    "label": "Ø60×3.5",
    "count": 1
  },
  {
    "value": "1200×2400×3",
    "label": "1200×2400×3",
    "count": 1
  },
  {
    "value": "Ø12×9000",
    "label": "Ø12×9000",
    "count": 1
  },
  {
    "value": "1500×3000×2.5",
    "label": "1500×3000×2.5",
    "count": 1
  },
  {
    "value": "2400×1220×18",
    "label": "2400×1220×18",
    "count": 1
  },
  {
    "value": "2400×1220×15",
    "label": "2400×1220×15",
    "count": 1
  },
  {
    "value": "1800×900×25",
    "label": "1800×900×25",
    "count": 1
  },
  {
    "value": "120×120×4000",
    "label": "120×120×4000",
    "count": 1
  },
  {
    "value": "1200×1000×14",
    "label": "1200×1000×14",
    "count": 1
  },
  {
    "value": "910×125×18",
    "label": "910×125×18",
    "count": 1
  },
  {
    "value": "1830×915×15",
    "label": "1830×915×15",
    "count": 1
  },
  {
    "value": "2400×1200×80",
    "label": "2400×1200×80",
    "count": 1
  },
  {
    "value": "600×600×50",
    "label": "600×600×50",
    "count": 1
  },
  {
    "value": "300×450×3000",
    "label": "300×450×3000",
    "count": 1
  },
  {
    "value": "390×190×190",
    "label": "390×190×190",
    "count": 2
  },
  {
    "value": "1200×2800×180",
    "label": "1200×2800×180",
    "count": 1
  },
  {
    "value": "Ø600×2000",
    "label": "Ø600×2000",
    "count": 1
  },
  {
    "value": "240×115×53",
    "label": "240×115×53",
    "count": 3
  },
  {
    "value": "1000×2000×6",
    "label": "1000×2000×6",
    "count": 1
  },
  {
    "value": "1200×2400×8",
    "label": "1200×2400×8",
    "count": 1
  },
  {
    "value": "1800×2400×10",
    "label": "1800×2400×10",
    "count": 1
  },
  {
    "value": "1000×2000×5",
    "label": "1000×2000×5",
    "count": 1
  },
  {
    "value": "1200×2000×6",
    "label": "1200×2000×6",
    "count": 1
  },
  {
    "value": "1200×2400×15",
    "label": "1200×2400×15",
    "count": 1
  },
  {
    "value": "1000×2000×3",
    "label": "1000×2000×3",
    "count": 1
  },
  {
    "value": "800×600×5",
    "label": "800×600×5",
    "count": 1
  },
  {
    "value": "Ø110×3000",
    "label": "Ø110×3000",
    "count": 1
  },
  {
    "value": "1200×1000×150",
    "label": "1200×1000×150",
    "count": 1
  },
  {
    "value": "1000×2000×4",
    "label": "1000×2000×4",
    "count": 1
  },
  {
    "value": "140×25×3000",
    "label": "140×25×3000",
    "count": 1
  },
  {
    "value": "230×114×65",
    "label": "230×114×65",
    "count": 1
  },
  {
    "value": "500×250×80",
    "label": "500×250×80",
    "count": 1
  },
  {
    "value": "240×120×50",
    "label": "240×120×50",
    "count": 1
  }
];
