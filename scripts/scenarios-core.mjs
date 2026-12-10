import {
  alert, buildOverview, delivery, longDescription, makeDetails, makeLifts, makeTrails,
  trailEvent, liftEvent
} from "./generator-utils.mjs";

export function buildCoreScenarios() {
  const scenarios = [];

  scenarios.push({
    id: "empty",
    label: "空看板",
    overview: buildOverview("empty", 1, [], [], []),
    details: [],
    recovery: {
      schemaVersion: 1, scenarioId: "empty", fromRevision: 1, revision: 2,
      serverTime: new Date(Date.parse("2026-12-11T08:00:00+08:00") + 180_000).toISOString(),
      horizonMs: 180_000, trailEvents: [], liftEvents: [], alertDeliveries: []
    }
  });

  const singleTrails = makeTrails(1, "ST", 404, { names: ["孤峰练习道"] });
  const singleLifts = makeLifts(1, "SL", 405);
  const singleOverview = buildOverview("single", 1, singleTrails, singleLifts, [
    alert({
      id: "SN-INIT-1", kind: "information", severity: "info",
      title: "孤峰练习道开园准备完成",
      description: "单雪道场景用于验证只有一条雪道、一条缆车时的列表、详情与曲线确定呈现。",
      issuedAt: new Date(Date.parse("2026-12-11T08:00:00+08:00") - 20 * 60_000).toISOString(),
      targetType: "trail", targetId: "ST-001", targetLabel: "孤峰练习道"
    })
  ]);
  const singleClosure = alert({
    id: "SN-01", kind: "closure", severity: "warning", title: "孤峰练习道临时封闭",
    description: "入口风力短时超过安全阈值，安全员已放置拦截设施并通知缆车暂缓放行。",
    issuedAt: new Date(Date.parse("2026-12-11T08:00:00+08:00") + 1_200).toISOString(),
    targetType: "trail", targetId: "ST-001", targetLabel: "孤峰练习道"
  });
  const singleResolved = {
    ...singleClosure, version: 2, status: "resolved",
    issuedAt: new Date(Date.parse("2026-12-11T08:00:00+08:00") + 3_800).toISOString(),
    resolution: { kind: "reopened", at: new Date(Date.parse("2026-12-11T08:00:00+08:00") + 3_800).toISOString(), actor: "安全员·沈屿", note: "风速回落，入口与雪面复核合格，恢复开放。" }
  };
  scenarios.push({
    id: "single", label: "单雪道", overview: singleOverview, details: makeDetails(singleTrails, 406),
    recovery: {
      schemaVersion: 1, scenarioId: "single", fromRevision: 1, revision: 2,
      serverTime: new Date(Date.parse("2026-12-11T08:00:00+08:00") + 180_000).toISOString(),
      horizonMs: 180_000,
      trailEvents: [
        trailEvent("SE-TR-01", 1_000, "ST-001", "open", "closed", "阵风超限", "安全员·沈屿"),
        trailEvent("SE-TR-02", 3_600, "ST-001", "closed", "open", "风力回落并复测合格", "安全员·沈屿")
      ],
      liftEvents: [],
      alertDeliveries: [
        delivery("SE-D-01", 1_200, singleClosure),
        delivery("SE-D-DUP", 1_800, singleClosure),
        delivery("SE-D-02", 3_800, singleResolved)
      ]
    }
  });

  const edgeTrails = makeTrails(4, "ET", 303, {
    names: ["松林练习道", "断崖二号道", "雪峰专线", "云杉亲子道"],
    statusOverrides: { 2: "closed" }
  });
  const edgeLifts = makeLifts(3, "EL", 304);
  const edgeName = (id) => edgeTrails.find((trail) => trail.id === id)?.name ?? id;
  const edgeOverview = buildOverview("edge", 1, edgeTrails, edgeLifts, [
    alert({
      id: "AE-INIT-1", kind: "closure", severity: "critical", title: "雪峰专线持续封道",
      description: "雪峰脊区段存在雪崩风险，按巡检节奏维持封闭，等待专业评估。",
      issuedAt: new Date(Date.parse("2026-12-11T08:00:00+08:00") - 48 * 60_000).toISOString(),
      targetType: "trail", targetId: "ET-003", targetLabel: edgeName("ET-003")
    }),
    alert({
      id: "AE-INIT-2", kind: "closure", severity: "warning", title: "松林练习道早前封道已收束",
      description: "早前积雪超限通告已经解除，当前口径为开放。",
      issuedAt: new Date(Date.parse("2026-12-11T08:00:00+08:00") - 90 * 60_000).toISOString(),
      status: "resolved", targetType: "trail", targetId: "ET-001", targetLabel: edgeName("ET-001"),
      resolution: { kind: "reopened", at: new Date(Date.parse("2026-12-11T08:00:00+08:00") - 70 * 60_000).toISOString(), actor: "巡检组·林岚", note: "清雪与标识复核完成。" }
    })
  ]);

  const edgeAe001 = alert({
    id: "AE-001", kind: "closure", severity: "critical", title: "断崖二号道多次变化：阵风封道",
    description: "断崖二号道在断连期间依次经历开放、封闭、维保与恢复，本标识承载同一雪道的连续口径。",
    issuedAt: new Date(Date.parse("2026-12-11T08:00:00+08:00") + 900).toISOString(),
    targetType: "trail", targetId: "ET-002", targetLabel: edgeName("ET-002")
  });
  const edgeAe001Resolved = {
    ...edgeAe001, version: 2, status: "resolved",
    issuedAt: new Date(Date.parse("2026-12-11T08:00:00+08:00") + 4_300).toISOString(),
    resolution: { kind: "reopened", at: new Date(Date.parse("2026-12-11T08:00:00+08:00") + 4_300).toISOString(), actor: "巡检组·韩松", note: "冰壳处理完成，断崖二号道复测合格并恢复开放。" }
  };
  const edgeAe002 = alert({
    id: "AE-002", kind: "safety", severity: "warning", title: "断崖二号道冰壳巡检",
    description: "发现局部硬质冰壳，需要压雪处理；该通告与封道状态同属一条处置链。",
    issuedAt: new Date(Date.parse("2026-12-11T08:00:00+08:00") + 2_300).toISOString(),
    targetType: "trail", targetId: "ET-002", targetLabel: edgeName("ET-002")
  });
  const edgeAe002Resolved = {
    ...edgeAe002, version: 2, status: "resolved",
    issuedAt: new Date(Date.parse("2026-12-11T08:00:00+08:00") + 4_500).toISOString(),
    resolution: { kind: "resolved", at: new Date(Date.parse("2026-12-11T08:00:00+08:00") + 4_500).toISOString(), actor: "巡检组·韩松", note: "压雪与复测完成，巡检事项收束。" }
  };
  const edgeAe003 = alert({
    id: "AE-003", kind: "closure", severity: "warning", title: "云杉亲子道倒树风险封道",
    description: "入口附近发现倒伏树枝，安全员先封道并安排清除；后续复核若为误报将明确撤销。",
    issuedAt: new Date(Date.parse("2026-12-11T08:00:00+08:00") + 3_400).toISOString(),
    targetType: "trail", targetId: "ET-004", targetLabel: edgeName("ET-004")
  });
  const edgeAe003Revoked = {
    ...edgeAe003, version: 2, status: "revoked",
    issuedAt: new Date(Date.parse("2026-12-11T08:00:00+08:00") + 4_800).toISOString(),
    resolution: { kind: "revoked", at: new Date(Date.parse("2026-12-11T08:00:00+08:00") + 4_800).toISOString(), actor: "安全员·林岚", note: "现场复核为远处树枝影像误判，云杉亲子道保持开放，原封道通告撤销。" }
  };
  const edgeAe005 = alert({
    id: "AE-005", kind: "closure", severity: "warning", title: "松林练习道积雪超限",
    description: "短时降雪导致入口积雪超过安全阈值，暂停开放并组织清雪。",
    issuedAt: new Date(Date.parse("2026-12-11T08:00:00+08:00") + 8_200).toISOString(),
    targetType: "trail", targetId: "ET-001", targetLabel: edgeName("ET-001")
  });
  const edgeAe005Resolved = {
    ...edgeAe005, version: 2, status: "resolved",
    issuedAt: new Date(Date.parse("2026-12-11T08:00:00+08:00") + 24_200).toISOString(),
    resolution: { kind: "reopened", at: new Date(Date.parse("2026-12-11T08:00:00+08:00") + 24_200).toISOString(), actor: "清雪组·赵朔", note: "清雪完成，入口与道面复测合格。" }
  };
  const edgeLong = alert({
    id: "AE-LONG", kind: "safety", severity: "critical", title: "雪峰专线超长巡检处置记录",
    description: longDescription("雪峰专线断连期间安全巡检", 1900),
    issuedAt: new Date(Date.parse("2026-12-11T08:00:00+08:00") + 15_000).toISOString(),
    targetType: "trail", targetId: "ET-003", targetLabel: edgeName("ET-003")
  });
  const edgeLongResolved = {
    ...edgeLong, version: 2, status: "resolved",
    issuedAt: new Date(Date.parse("2026-12-11T08:00:00+08:00") + 160_000).toISOString(),
    resolution: { kind: "resolved", at: new Date(Date.parse("2026-12-11T08:00:00+08:00") + 160_000).toISOString(), actor: "安全主管·顾山", note: "专业评估与处置完成，超长巡检记录作为收束依据留存。" }
  };
  const edgeAe006 = alert({
    id: "AE-006", kind: "closure", severity: "critical", title: "雪峰专线加固封道通告",
    description: "雪崩风险区段需要加固拦护设施，继续封闭；该标识在恢复流中可能因重试重复出现。",
    issuedAt: new Date(Date.parse("2026-12-11T08:00:00+08:00") + 90_500).toISOString(),
    targetType: "trail", targetId: "ET-003", targetLabel: edgeName("ET-003")
  });
  const edgeAe006Resolved = {
    ...edgeAe006, version: 2, status: "resolved",
    issuedAt: new Date(Date.parse("2026-12-11T08:00:00+08:00") + 171_000).toISOString(),
    resolution: { kind: "reopened", at: new Date(Date.parse("2026-12-11T08:00:00+08:00") + 171_000).toISOString(), actor: "安全主管·顾山", note: "加固与评估完成，雪峰专线恢复开放。" }
  };

  scenarios.push({
    id: "edge", label: "边界全集", overview: edgeOverview, details: makeDetails(edgeTrails, 305),
    recovery: {
      schemaVersion: 1, scenarioId: "edge", fromRevision: 1, revision: 2,
      serverTime: new Date(Date.parse("2026-12-11T08:00:00+08:00") + 180_000).toISOString(),
      horizonMs: 180_000,
      trailEvents: [
        trailEvent("EE-TR-01", 700, "ET-002", "open", "closed", "阵风超过阈值", "安全员·周岭"),
        trailEvent("EE-TR-02", 2_100, "ET-002", "closed", "maintenance", "发现局部冰壳", "安全员·周岭"),
        trailEvent("EE-TR-03", 4_100, "ET-002", "maintenance", "open", "冰壳处理并复测合格", "巡检组·韩松"),
        trailEvent("EE-TR-04", 3_200, "ET-004", "open", "closed", "倒伏树枝风险", "巡检组·林岚"),
        trailEvent("EE-TR-05", 4_600, "ET-004", "closed", "open", "误报排除", "巡检组·林岚"),
        trailEvent("EE-TR-06", 8_000, "ET-001", "open", "closed", "短时积雪超限", "清雪组·赵朔"),
        trailEvent("EE-TR-07", 24_000, "ET-001", "closed", "open", "清雪完成", "清雪组·赵朔"),
        trailEvent("EE-TR-08", 170_000, "ET-003", "closed", "open", "风险评估与加固完成", "安全主管·顾山")
      ],
      liftEvents: [liftEvent("EE-LF-01", 4_200, "EL-L02", 21, 701), liftEvent("EE-LF-02", 45_000, "EL-L01", 12, 702)],
      alertDeliveries: [
        delivery("EE-D-001", 900, edgeAe001),
        delivery("EE-D-DUP-001", 1_300, edgeAe001),
        delivery("EE-D-002", 2_300, edgeAe002),
        delivery("EE-D-003", 3_400, edgeAe003),
        delivery("EE-D-DUP-003", 3_700, edgeAe003),
        delivery("EE-D-004", 4_300, edgeAe001Resolved),
        delivery("EE-D-005", 4_500, edgeAe002Resolved),
        delivery("EE-D-006", 4_800, edgeAe003Revoked),
        delivery("EE-D-007", 8_200, edgeAe005),
        delivery("EE-D-008", 15_000, edgeLong),
        delivery("EE-D-009", 24_200, edgeAe005Resolved),
        delivery("EE-D-010", 90_500, edgeAe006),
        delivery("EE-D-DUP-006", 91_500, edgeAe006),
        delivery("EE-D-011", 160_000, edgeLongResolved),
        delivery("EE-D-012", 171_000, edgeAe006Resolved)
      ]
    }
  });

  return scenarios;
}
