// 自动生成 by scripts/generate-data.mjs —— 请勿手工编辑。
import type { WindowRecord } from "../types";

export const BASELINE_WINDOWS: WindowRecord[] = [
  {
    "id": "W-003",
    "date": "2026-12-10",
    "dayIndex": 0,
    "index": 1,
    "startMin": 1133,
    "endMin": 1173,
    "startLabel": "18:53",
    "endLabel": "19:33",
    "durationMin": 40,
    "site": "凤凰岭台站",
    "instrument": "ALL-SKY 广角监测相机",
    "priority": "P1 最高优先级",
    "status": "受限",
    "target": {
      "id": "T-0003",
      "name": "昴星团",
      "catalog": "M45",
      "designation": "NGC 4932",
      "ra": "03h47m24s",
      "dec": "+24°07′00″",
      "mag": 1.4,
      "type": "疏散星团",
      "constellation": "金牛座"
    },
    "constraints": [
      {
        "code": "ALT_MIN",
        "label": "最低地平高度",
        "requirement": "≥30°",
        "pass": false
      },
      {
        "code": "MOON_SEP",
        "label": "月球角距",
        "requirement": "≥30°",
        "pass": true
      },
      {
        "code": "SEEING",
        "label": "视宁度上限",
        "requirement": "≤1.6″",
        "pass": true
      },
      {
        "code": "CLOUD",
        "label": "云量上限",
        "requirement": "≤30%",
        "pass": true
      }
    ]
  },
  {
    "id": "W-017",
    "date": "2026-12-10",
    "dayIndex": 0,
    "index": 2,
    "startMin": 1154,
    "endMin": 1193,
    "startLabel": "19:14",
    "endLabel": "19:53",
    "durationMin": 39,
    "site": "凤凰岭台站",
    "instrument": "ALL-SKY 广角监测相机",
    "priority": "P3 常规排队",
    "status": "可排",
    "target": {
      "id": "T-0017",
      "name": "雪茄星系",
      "catalog": "M82",
      "designation": "NGC 3034",
      "ra": "09h55m52s",
      "dec": "+69°40′47″",
      "mag": 8.3,
      "type": "星暴星系",
      "constellation": "大熊座"
    },
    "constraints": [
      {
        "code": "ALT_MIN",
        "label": "最低地平高度",
        "requirement": "≥45°",
        "pass": true
      },
      {
        "code": "MOON_SEP",
        "label": "月球角距",
        "requirement": "≥30°",
        "pass": true
      },
      {
        "code": "SEEING",
        "label": "视宁度上限",
        "requirement": "≤1.5″",
        "pass": true
      }
    ]
  },
  {
    "id": "W-001",
    "date": "2026-12-10",
    "dayIndex": 0,
    "index": 3,
    "startMin": 1157,
    "endMin": 1213,
    "startLabel": "19:17",
    "endLabel": "20:13",
    "durationMin": 56,
    "site": "凤凰岭台站",
    "instrument": "SAT-03 35cm 施密特望远镜",
    "priority": "P2 高优先级",
    "status": "可排",
    "target": {
      "id": "T-0001",
      "name": "猎户座大星云",
      "catalog": "M42",
      "designation": "NGC 1976",
      "ra": "05h35m17s",
      "dec": "-05°23′28″",
      "mag": 5.5,
      "type": "发射星云",
      "constellation": "猎户座"
    },
    "constraints": [
      {
        "code": "ALT_MIN",
        "label": "最低地平高度",
        "requirement": "≥35°",
        "pass": true
      },
      {
        "code": "MOON_SEP",
        "label": "月球角距",
        "requirement": "≥25°",
        "pass": true
      },
      {
        "code": "SEEING",
        "label": "视宁度上限",
        "requirement": "≤1.3″",
        "pass": true
      },
      {
        "code": "CLOUD",
        "label": "云量上限",
        "requirement": "≤20%",
        "pass": true
      }
    ]
  },
  {
    "id": "W-024",
    "date": "2026-12-10",
    "dayIndex": 0,
    "index": 4,
    "startMin": 1177,
    "endMin": 1238,
    "startLabel": "19:37",
    "endLabel": "20:38",
    "durationMin": 61,
    "site": "凤凰岭台站",
    "instrument": "ALL-SKY 广角监测相机",
    "priority": "P1 最高优先级",
    "status": "可排",
    "target": {
      "id": "T-0024",
      "name": "巨蟹座老年星团",
      "catalog": "M67",
      "designation": "NGC 2682",
      "ra": "08h51m23s",
      "dec": "+11°49′02″",
      "mag": 6.1,
      "type": "疏散星团",
      "constellation": "巨蟹座"
    },
    "constraints": [
      {
        "code": "ALT_MIN",
        "label": "最低地平高度",
        "requirement": "≥45°",
        "pass": true
      },
      {
        "code": "MOON_SEP",
        "label": "月球角距",
        "requirement": "≥40°",
        "pass": true
      },
      {
        "code": "SEEING",
        "label": "视宁度上限",
        "requirement": "≤1.4″",
        "pass": true
      },
      {
        "code": "CLOUD",
        "label": "云量上限",
        "requirement": "≤30%",
        "pass": true
      }
    ]
  },
  {
    "id": "W-022",
    "date": "2026-12-10",
    "dayIndex": 0,
    "index": 5,
    "startMin": 1229,
    "endMin": 1288,
    "startLabel": "20:29",
    "endLabel": "21:28",
    "durationMin": 59,
    "site": "凤凰岭台站",
    "instrument": "SAT-01 40cm 折反射望远镜",
    "priority": "P3 常规排队",
    "status": "可排",
    "target": {
      "id": "T-0022",
      "name": "蜂巢星团",
      "catalog": "M44",
      "designation": "NGC 2632",
      "ra": "08h40m24s",
      "dec": "+19°40′00″",
      "mag": 3.1,
      "type": "疏散星团",
      "constellation": "巨蟹座"
    },
    "constraints": [
      {
        "code": "ALT_MIN",
        "label": "最低地平高度",
        "requirement": "≥45°",
        "pass": true
      },
      {
        "code": "MOON_SEP",
        "label": "月球角距",
        "requirement": "≥25°",
        "pass": true
      },
      {
        "code": "SEEING",
        "label": "视宁度上限",
        "requirement": "≤1.3″",
        "pass": true
      }
    ]
  },
  {
    "id": "W-020",
    "date": "2026-12-10",
    "dayIndex": 0,
    "index": 6,
    "startMin": 1236,
    "endMin": 1298,
    "startLabel": "20:36",
    "endLabel": "21:38",
    "durationMin": 62,
    "site": "凤凰岭台站",
    "instrument": "SAT-03 35cm 施密特望远镜",
    "priority": "P2 高优先级",
    "status": "可排",
    "target": {
      "id": "T-0020",
      "name": "猫头鹰星云",
      "catalog": "M97",
      "designation": "NGC 3587",
      "ra": "11h14m48s",
      "dec": "+55°01′09″",
      "mag": 9.8,
      "type": "行星状星云",
      "constellation": "大熊座"
    },
    "constraints": [
      {
        "code": "ALT_MIN",
        "label": "最低地平高度",
        "requirement": "≥50°",
        "pass": true
      },
      {
        "code": "MOON_SEP",
        "label": "月球角距",
        "requirement": "≥35°",
        "pass": true
      },
      {
        "code": "SEEING",
        "label": "视宁度上限",
        "requirement": "≤1.1″",
        "pass": true
      }
    ]
  },
  {
    "id": "W-009",
    "date": "2026-12-10",
    "dayIndex": 0,
    "index": 7,
    "startMin": 1247,
    "endMin": 1316,
    "startLabel": "20:47",
    "endLabel": "21:56",
    "durationMin": 69,
    "site": "凤凰岭台站",
    "instrument": "ALL-SKY 广角监测相机",
    "priority": "P2 高优先级",
    "status": "可排",
    "target": {
      "id": "T-0009",
      "name": "哑铃星云",
      "catalog": "M27",
      "designation": "NGC 6853",
      "ra": "19h59m36s",
      "dec": "+22°43′16″",
      "mag": 7.4,
      "type": "行星状星云",
      "constellation": "狐狸座"
    },
    "constraints": [
      {
        "code": "ALT_MIN",
        "label": "最低地平高度",
        "requirement": "≥45°",
        "pass": true
      },
      {
        "code": "MOON_SEP",
        "label": "月球角距",
        "requirement": "≥40°",
        "pass": true
      },
      {
        "code": "SEEING",
        "label": "视宁度上限",
        "requirement": "≤1.5″",
        "pass": true
      },
      {
        "code": "CLOUD",
        "label": "云量上限",
        "requirement": "≤30%",
        "pass": true
      }
    ]
  },
  {
    "id": "W-019",
    "date": "2026-12-10",
    "dayIndex": 0,
    "index": 8,
    "startMin": 1270,
    "endMin": 1322,
    "startLabel": "21:10",
    "endLabel": "22:02",
    "durationMin": 52,
    "site": "凤凰岭台站",
    "instrument": "SAT-03 35cm 施密特望远镜",
    "priority": "P1 最高优先级",
    "status": "受限",
    "target": {
      "id": "T-0019",
      "name": "风车星系",
      "catalog": "M101",
      "designation": "NGC 5457",
      "ra": "14h03m13s",
      "dec": "+54°20′57″",
      "mag": 7.8,
      "type": "旋涡星系",
      "constellation": "大熊座"
    },
    "constraints": [
      {
        "code": "ALT_MIN",
        "label": "最低地平高度",
        "requirement": "≥45°",
        "pass": true
      },
      {
        "code": "MOON_SEP",
        "label": "月球角距",
        "requirement": "≥30°",
        "pass": true
      },
      {
        "code": "SEEING",
        "label": "视宁度上限",
        "requirement": "≤2.5″",
        "pass": false
      }
    ]
  },
  {
    "id": "W-007",
    "date": "2026-12-10",
    "dayIndex": 0,
    "index": 9,
    "startMin": 1278,
    "endMin": 1334,
    "startLabel": "21:18",
    "endLabel": "22:14",
    "durationMin": 56,
    "site": "凤凰岭台站",
    "instrument": "ALL-SKY 广角监测相机",
    "priority": "P3 常规排队",
    "status": "可排",
    "target": {
      "id": "T-0007",
      "name": "三裂星云",
      "catalog": "M20",
      "designation": "NGC 6514",
      "ra": "18h02m23s",
      "dec": "-23°02′48″",
      "mag": 6.3,
      "type": "发射星云",
      "constellation": "人马座"
    },
    "constraints": [
      {
        "code": "ALT_MIN",
        "label": "最低地平高度",
        "requirement": "≥50°",
        "pass": true
      },
      {
        "code": "MOON_SEP",
        "label": "月球角距",
        "requirement": "≥40°",
        "pass": true
      },
      {
        "code": "SEEING",
        "label": "视宁度上限",
        "requirement": "≤1.2″",
        "pass": true
      }
    ]
  },
  {
    "id": "W-023",
    "date": "2026-12-10",
    "dayIndex": 0,
    "index": 10,
    "startMin": 1281,
    "endMin": 1350,
    "startLabel": "21:21",
    "endLabel": "22:30",
    "durationMin": 69,
    "site": "凤凰岭台站",
    "instrument": "SAT-04 80cm 里奇-克雷蒂安",
    "priority": "P3 常规排队",
    "status": "可排",
    "target": {
      "id": "T-0023",
      "name": "双子座星团",
      "catalog": "M35",
      "designation": "NGC 2168",
      "ra": "06h08m54s",
      "dec": "+24°20′00″",
      "mag": 5.2,
      "type": "疏散星团",
      "constellation": "双子座"
    },
    "constraints": [
      {
        "code": "ALT_MIN",
        "label": "最低地平高度",
        "requirement": "≥50°",
        "pass": true
      },
      {
        "code": "MOON_SEP",
        "label": "月球角距",
        "requirement": "≥35°",
        "pass": true
      },
      {
        "code": "SEEING",
        "label": "视宁度上限",
        "requirement": "≤1.2″",
        "pass": true
      }
    ]
  },
  {
    "id": "W-005",
    "date": "2026-12-10",
    "dayIndex": 0,
    "index": 11,
    "startMin": 1286,
    "endMin": 1319,
    "startLabel": "21:26",
    "endLabel": "21:59",
    "durationMin": 33,
    "site": "凤凰岭台站",
    "instrument": "SAT-01 40cm 折反射望远镜",
    "priority": "P3 常规排队",
    "status": "可排",
    "target": {
      "id": "T-0005",
      "name": "涡状星系",
      "catalog": "M51",
      "designation": "NGC 5194",
      "ra": "13h29m53s",
      "dec": "+47°11′43″",
      "mag": 8.2,
      "type": "旋涡星系",
      "constellation": "猎犬座"
    },
    "constraints": [
      {
        "code": "ALT_MIN",
        "label": "最低地平高度",
        "requirement": "≥35°",
        "pass": true
      },
      {
        "code": "MOON_SEP",
        "label": "月球角距",
        "requirement": "≥35°",
        "pass": true
      },
      {
        "code": "SEEING",
        "label": "视宁度上限",
        "requirement": "≤1.5″",
        "pass": true
      }
    ]
  },
  {
    "id": "W-011",
    "date": "2026-12-10",
    "dayIndex": 0,
    "index": 12,
    "startMin": 1451,
    "endMin": 1505,
    "startLabel": "00:11",
    "endLabel": "01:05",
    "durationMin": 54,
    "site": "凤凰岭台站",
    "instrument": "SAT-02 60cm 卡塞格林望远镜",
    "priority": "P3 常规排队",
    "status": "可排",
    "target": {
      "id": "T-0011",
      "name": "人马座球状星团",
      "catalog": "M22",
      "designation": "NGC 6656",
      "ra": "18h36m24s",
      "dec": "-23°54′17″",
      "mag": 5.1,
      "type": "球状星团",
      "constellation": "人马座"
    },
    "constraints": [
      {
        "code": "ALT_MIN",
        "label": "最低地平高度",
        "requirement": "≥50°",
        "pass": true
      },
      {
        "code": "MOON_SEP",
        "label": "月球角距",
        "requirement": "≥25°",
        "pass": true
      },
      {
        "code": "SEEING",
        "label": "视宁度上限",
        "requirement": "≤1.1″",
        "pass": true
      },
      {
        "code": "CLOUD",
        "label": "云量上限",
        "requirement": "≤10%",
        "pass": true
      }
    ]
  },
  {
    "id": "W-010",
    "date": "2026-12-10",
    "dayIndex": 0,
    "index": 13,
    "startMin": 1502,
    "endMin": 1539,
    "startLabel": "01:02",
    "endLabel": "01:39",
    "durationMin": 37,
    "site": "凤凰岭台站",
    "instrument": "SAT-04 80cm 里奇-克雷蒂安",
    "priority": "P1 最高优先级",
    "status": "可排",
    "target": {
      "id": "T-0010",
      "name": "环状星云",
      "catalog": "M57",
      "designation": "NGC 6720",
      "ra": "18h53m35s",
      "dec": "+33°01′45″",
      "mag": 8.7,
      "type": "行星状星云",
      "constellation": "天琴座"
    },
    "constraints": [
      {
        "code": "ALT_MIN",
        "label": "最低地平高度",
        "requirement": "≥50°",
        "pass": true
      },
      {
        "code": "MOON_SEP",
        "label": "月球角距",
        "requirement": "≥30°",
        "pass": true
      },
      {
        "code": "SEEING",
        "label": "视宁度上限",
        "requirement": "≤1.6″",
        "pass": true
      },
      {
        "code": "CLOUD",
        "label": "云量上限",
        "requirement": "≤10%",
        "pass": true
      }
    ]
  },
  {
    "id": "W-016",
    "date": "2026-12-10",
    "dayIndex": 0,
    "index": 14,
    "startMin": 1502,
    "endMin": 1539,
    "startLabel": "01:02",
    "endLabel": "01:39",
    "durationMin": 37,
    "site": "凤凰岭台站",
    "instrument": "ALL-SKY 广角监测相机",
    "priority": "P3 常规排队",
    "status": "受限",
    "target": {
      "id": "T-0016",
      "name": "波德星系",
      "catalog": "M81",
      "designation": "NGC 3031",
      "ra": "09h55m33s",
      "dec": "+69°03′55″",
      "mag": 6.9,
      "type": "旋涡星系",
      "constellation": "大熊座"
    },
    "constraints": [
      {
        "code": "ALT_MIN",
        "label": "最低地平高度",
        "requirement": "≥35°",
        "pass": true
      },
      {
        "code": "MOON_SEP",
        "label": "月球角距",
        "requirement": "≥15°",
        "pass": false
      },
      {
        "code": "SEEING",
        "label": "视宁度上限",
        "requirement": "≤1.4″",
        "pass": true
      },
      {
        "code": "CLOUD",
        "label": "云量上限",
        "requirement": "≤30%",
        "pass": true
      }
    ]
  },
  {
    "id": "W-004",
    "date": "2026-12-10",
    "dayIndex": 0,
    "index": 15,
    "startMin": 1527,
    "endMin": 1568,
    "startLabel": "01:27",
    "endLabel": "02:08",
    "durationMin": 41,
    "site": "凤凰岭台站",
    "instrument": "SAT-01 40cm 折反射望远镜",
    "priority": "P3 常规排队",
    "status": "可排",
    "target": {
      "id": "T-0004",
      "name": "武仙座大球状星团",
      "catalog": "M13",
      "designation": "NGC 6205",
      "ra": "16h41m41s",
      "dec": "+36°27′37″",
      "mag": 5.6,
      "type": "球状星团",
      "constellation": "武仙座"
    },
    "constraints": [
      {
        "code": "ALT_MIN",
        "label": "最低地平高度",
        "requirement": "≥40°",
        "pass": true
      },
      {
        "code": "MOON_SEP",
        "label": "月球角距",
        "requirement": "≥35°",
        "pass": true
      },
      {
        "code": "SEEING",
        "label": "视宁度上限",
        "requirement": "≤1.0″",
        "pass": true
      },
      {
        "code": "CLOUD",
        "label": "云量上限",
        "requirement": "≤10%",
        "pass": true
      }
    ]
  },
  {
    "id": "W-021",
    "date": "2026-12-10",
    "dayIndex": 0,
    "index": 16,
    "startMin": 1534,
    "endMin": 1571,
    "startLabel": "01:34",
    "endLabel": "02:11",
    "durationMin": 37,
    "site": "凤凰岭台站",
    "instrument": "SAT-04 80cm 里奇-克雷蒂安",
    "priority": "P3 常规排队",
    "status": "受限",
    "target": {
      "id": "T-0021",
      "name": "反射星云",
      "catalog": "M78",
      "designation": "NGC 2068",
      "ra": "05h46m46s",
      "dec": "+00°00′50″",
      "mag": 8.2,
      "type": "反射星云",
      "constellation": "猎户座"
    },
    "constraints": [
      {
        "code": "ALT_MIN",
        "label": "最低地平高度",
        "requirement": "≥50°",
        "pass": true
      },
      {
        "code": "MOON_SEP",
        "label": "月球角距",
        "requirement": "≥40°",
        "pass": true
      },
      {
        "code": "SEEING",
        "label": "视宁度上限",
        "requirement": "≤1.4″",
        "pass": true
      },
      {
        "code": "CLOUD",
        "label": "云量上限",
        "requirement": "≤45%",
        "pass": false
      }
    ]
  },
  {
    "id": "W-014",
    "date": "2026-12-10",
    "dayIndex": 0,
    "index": 17,
    "startMin": 1541,
    "endMin": 1599,
    "startLabel": "01:41",
    "endLabel": "02:39",
    "durationMin": 58,
    "site": "凤凰岭台站",
    "instrument": "SAT-04 80cm 里奇-克雷蒂安",
    "priority": "P3 常规排队",
    "status": "窗口临近",
    "target": {
      "id": "T-0014",
      "name": "象鼻星云",
      "catalog": "IC1396",
      "designation": "IC 1396",
      "ra": "21h40m40s",
      "dec": "+57°30′00″",
      "mag": 3.5,
      "type": "发射星云",
      "constellation": "仙王座"
    },
    "constraints": [
      {
        "code": "ALT_MIN",
        "label": "最低地平高度",
        "requirement": "≥45°",
        "pass": true
      },
      {
        "code": "MOON_SEP",
        "label": "月球角距",
        "requirement": "≥40°",
        "pass": true
      },
      {
        "code": "SEEING",
        "label": "视宁度上限",
        "requirement": "≤1.3″",
        "pass": true
      },
      {
        "code": "CLOUD",
        "label": "云量上限",
        "requirement": "≤10%",
        "pass": true
      }
    ]
  },
  {
    "id": "W-012",
    "date": "2026-12-10",
    "dayIndex": 0,
    "index": 18,
    "startMin": 1565,
    "endMin": 1625,
    "startLabel": "02:05",
    "endLabel": "03:05",
    "durationMin": 60,
    "site": "凤凰岭台站",
    "instrument": "SAT-01 40cm 折反射望远镜",
    "priority": "P1 最高优先级",
    "status": "窗口临近",
    "target": {
      "id": "T-0012",
      "name": "飞马座球状星团",
      "catalog": "M15",
      "designation": "NGC 7078",
      "ra": "21h29m58s",
      "dec": "+12°10′01″",
      "mag": 6.2,
      "type": "球状星团",
      "constellation": "飞马座"
    },
    "constraints": [
      {
        "code": "ALT_MIN",
        "label": "最低地平高度",
        "requirement": "≥40°",
        "pass": true
      },
      {
        "code": "MOON_SEP",
        "label": "月球角距",
        "requirement": "≥25°",
        "pass": true
      },
      {
        "code": "SEEING",
        "label": "视宁度上限",
        "requirement": "≤1.4″",
        "pass": true
      },
      {
        "code": "CLOUD",
        "label": "云量上限",
        "requirement": "≤10%",
        "pass": true
      }
    ]
  },
  {
    "id": "W-015",
    "date": "2026-12-10",
    "dayIndex": 0,
    "index": 19,
    "startMin": 1587,
    "endMin": 1635,
    "startLabel": "02:27",
    "endLabel": "03:15",
    "durationMin": 48,
    "site": "凤凰岭台站",
    "instrument": "ALL-SKY 广角监测相机",
    "priority": "P1 最高优先级",
    "status": "受限",
    "target": {
      "id": "T-0015",
      "name": "三角座星系",
      "catalog": "M33",
      "designation": "NGC 598",
      "ra": "01h33m51s",
      "dec": "+30°39′37″",
      "mag": 5.7,
      "type": "旋涡星系",
      "constellation": "三角座"
    },
    "constraints": [
      {
        "code": "ALT_MIN",
        "label": "最低地平高度",
        "requirement": "≥30°",
        "pass": false
      },
      {
        "code": "MOON_SEP",
        "label": "月球角距",
        "requirement": "≥35°",
        "pass": true
      },
      {
        "code": "SEEING",
        "label": "视宁度上限",
        "requirement": "≤1.0″",
        "pass": true
      },
      {
        "code": "CLOUD",
        "label": "云量上限",
        "requirement": "≤20%",
        "pass": true
      }
    ]
  },
  {
    "id": "W-008",
    "date": "2026-12-10",
    "dayIndex": 0,
    "index": 20,
    "startMin": 1636,
    "endMin": 1686,
    "startLabel": "03:16",
    "endLabel": "04:06",
    "durationMin": 50,
    "site": "凤凰岭台站",
    "instrument": "SAT-02 60cm 卡塞格林望远镜",
    "priority": "P1 最高优先级",
    "status": "窗口临近",
    "target": {
      "id": "T-0008",
      "name": "鹰状星云",
      "catalog": "M16",
      "designation": "NGC 6611",
      "ra": "18h18m48s",
      "dec": "-13°47′00″",
      "mag": 6,
      "type": "发射星云",
      "constellation": "巨蛇座"
    },
    "constraints": [
      {
        "code": "ALT_MIN",
        "label": "最低地平高度",
        "requirement": "≥35°",
        "pass": true
      },
      {
        "code": "MOON_SEP",
        "label": "月球角距",
        "requirement": "≥25°",
        "pass": true
      },
      {
        "code": "SEEING",
        "label": "视宁度上限",
        "requirement": "≤1.6″",
        "pass": true
      },
      {
        "code": "CLOUD",
        "label": "云量上限",
        "requirement": "≤20%",
        "pass": true
      }
    ]
  },
  {
    "id": "W-002",
    "date": "2026-12-10",
    "dayIndex": 0,
    "index": 21,
    "startMin": 1645,
    "endMin": 1702,
    "startLabel": "03:25",
    "endLabel": "04:22",
    "durationMin": 57,
    "site": "凤凰岭台站",
    "instrument": "SAT-04 80cm 里奇-克雷蒂安",
    "priority": "P3 常规排队",
    "status": "窗口临近",
    "target": {
      "id": "T-0002",
      "name": "仙女座大星系",
      "catalog": "M31",
      "designation": "NGC 224",
      "ra": "00h42m44s",
      "dec": "+41°16′09″",
      "mag": 3.6,
      "type": "旋涡星系",
      "constellation": "仙女座"
    },
    "constraints": [
      {
        "code": "ALT_MIN",
        "label": "最低地平高度",
        "requirement": "≥35°",
        "pass": true
      },
      {
        "code": "MOON_SEP",
        "label": "月球角距",
        "requirement": "≥30°",
        "pass": true
      },
      {
        "code": "SEEING",
        "label": "视宁度上限",
        "requirement": "≤1.2″",
        "pass": true
      }
    ]
  },
  {
    "id": "W-013",
    "date": "2026-12-10",
    "dayIndex": 0,
    "index": 22,
    "startMin": 1647,
    "endMin": 1706,
    "startLabel": "03:27",
    "endLabel": "04:26",
    "durationMin": 59,
    "site": "凤凰岭台站",
    "instrument": "SAT-03 35cm 施密特望远镜",
    "priority": "P3 常规排队",
    "status": "可排",
    "target": {
      "id": "T-0013",
      "name": "北美星云",
      "catalog": "NGC7000",
      "designation": "NGC 7000",
      "ra": "20h58m48s",
      "dec": "+44°20′00″",
      "mag": 4.1,
      "type": "发射星云",
      "constellation": "天鹅座"
    },
    "constraints": [
      {
        "code": "ALT_MIN",
        "label": "最低地平高度",
        "requirement": "≥35°",
        "pass": true
      },
      {
        "code": "MOON_SEP",
        "label": "月球角距",
        "requirement": "≥30°",
        "pass": true
      },
      {
        "code": "SEEING",
        "label": "视宁度上限",
        "requirement": "≤1.3″",
        "pass": true
      },
      {
        "code": "CLOUD",
        "label": "云量上限",
        "requirement": "≤30%",
        "pass": true
      }
    ]
  },
  {
    "id": "W-018",
    "date": "2026-12-10",
    "dayIndex": 0,
    "index": 23,
    "startMin": 1647,
    "endMin": 1681,
    "startLabel": "03:27",
    "endLabel": "04:01",
    "durationMin": 34,
    "site": "凤凰岭台站",
    "instrument": "SAT-03 35cm 施密特望远镜",
    "priority": "P3 常规排队",
    "status": "窗口临近",
    "target": {
      "id": "T-0018",
      "name": "草帽星系",
      "catalog": "M104",
      "designation": "NGC 4594",
      "ra": "12h39m59s",
      "dec": "-11°37′23″",
      "mag": 8,
      "type": "旋涡星系",
      "constellation": "室女座"
    },
    "constraints": [
      {
        "code": "ALT_MIN",
        "label": "最低地平高度",
        "requirement": "≥40°",
        "pass": true
      },
      {
        "code": "MOON_SEP",
        "label": "月球角距",
        "requirement": "≥40°",
        "pass": true
      },
      {
        "code": "SEEING",
        "label": "视宁度上限",
        "requirement": "≤1.2″",
        "pass": true
      }
    ]
  },
  {
    "id": "W-006",
    "date": "2026-12-10",
    "dayIndex": 0,
    "index": 24,
    "startMin": 1661,
    "endMin": 1690,
    "startLabel": "03:41",
    "endLabel": "04:10",
    "durationMin": 29,
    "site": "凤凰岭台站",
    "instrument": "SAT-03 35cm 施密特望远镜",
    "priority": "P2 高优先级",
    "status": "可排",
    "target": {
      "id": "T-0006",
      "name": "礁湖星云",
      "catalog": "M8",
      "designation": "NGC 6523",
      "ra": "18h03m37s",
      "dec": "-24°23′12″",
      "mag": 5.8,
      "type": "发射星云",
      "constellation": "人马座"
    },
    "constraints": [
      {
        "code": "ALT_MIN",
        "label": "最低地平高度",
        "requirement": "≥40°",
        "pass": true
      },
      {
        "code": "MOON_SEP",
        "label": "月球角距",
        "requirement": "≥30°",
        "pass": true
      },
      {
        "code": "SEEING",
        "label": "视宁度上限",
        "requirement": "≤1.1″",
        "pass": true
      },
      {
        "code": "CLOUD",
        "label": "云量上限",
        "requirement": "≤20%",
        "pass": true
      }
    ]
  }
];
