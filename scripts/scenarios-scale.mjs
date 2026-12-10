import {
  alert, buildOverview, delivery, iso, longDescription, makeDetails, makeLifts, makeTrails,
  trailEvent, liftEvent
} from "./generator-utils.mjs";

export function buildScaleScenarios() {
  const scenarios = [];

  const baseTrails = makeTrails(60, "TR", 101);
  const baseLifts = makeLifts(12, "TR", 202);
  const baseTrailName = (id) => baseTrails.find((trail) => trail.id === id)?.name ?? id;
  const baseInitialAlerts = [
    alert({ id: "AL-B-001", kind: "closure", severity: "critical", title: "TR-005 阵风封道", description: "松林1号道入口阵风持续超限，已封闭并安排安全员值守。", issuedAt: iso(-35 * 60_000), targetType: "trail", targetId: "TR-005", targetLabel: baseTrailName("TR-005") }),
    alert({ id: "AL-B-002", kind: "closure", severity: "warning", title: "TR-018 雪面异常封道", description: "云杉坡区段发现雪面裂纹，等待压雪与复检。", issuedAt: iso(-22 * 60_000), targetType: "trail", targetId: "TR-018", targetLabel: baseTrailName("TR-018") }),
    alert({ id: "AL-B-003", kind: "closure", severity: "info", title: "TR-009 定时维保", description: "道面维护与标识更换期间暂时不开放。", issuedAt: iso(-18 * 60_000), targetType: "trail", targetId: "TR-009", targetLabel: baseTrailName("TR-009") }),
    alert({ id: "AL-B-004", kind: "closure", severity: "warning", title: "TR-014 低能见度管控", description: "风雪导致能见度不足，按天气管控口径封闭。", issuedAt: iso(-12 * 60_000), targetType: "trail", targetId: "TR-014", targetLabel: baseTrailName("TR-014") }),
    alert({ id: "AL-B-005", kind: "safety", severity: "warning", title: "TR-L03 缆车风速监测", description: "三号缆车塔架风速接近运行阈值，调度员需关注等待曲线与停运风险。", issuedAt: iso(-10 * 60_000), targetType: "lift", targetId: "TR-L03", targetLabel: "云杉坡一号缆车" }),
    alert({ id: "AL-B-006", kind: "safety", severity: "critical", title: "雪峰脊 Z3 雪崩管控", description: "Z3 区域开展人工触发评估，相关雪道按指令管控。", issuedAt: iso(-45 * 60_000), targetType: "zone", targetId: "Z3", targetLabel: "雪峰脊" }),
    alert({ id: "AL-B-007", kind: "closure", severity: "info", title: "TR-010 早前封道已解除", description: "霜冻处理完成，通告收束。", issuedAt: iso(-80 * 60_000), status: "resolved", targetType: "trail", targetId: "TR-010", targetLabel: baseTrailName("TR-010"), resolution: { kind: "reopened", at: iso(-50 * 60_000), actor: "巡检组·韩松", note: "霜冻清除，复测合格。" } }),
    alert({ id: "AL-B-008", kind: "closure", severity: "warning", title: "TR-021 封道通告被撤销", description: "初报疑似防护网松动，现场复核后撤销。", issuedAt: iso(-70 * 60_000), status: "revoked", targetType: "trail", targetId: "TR-021", targetLabel: baseTrailName("TR-021"), resolution: { kind: "revoked", at: iso(-42 * 60_000), actor: "安全员·周岭", note: "防护网固定件完好，原通告撤销。" } }),
    alert({ id: "AL-B-009", kind: "safety", severity: "info", title: "TR-L07 缆车巡检收束", description: "缆车制动巡检完成，曲线恢复正常。", issuedAt: iso(-60 * 60_000), status: "resolved", targetType: "lift", targetId: "TR-L07", targetLabel: "麓溪坪一号缆车", resolution: { kind: "resolved", at: iso(-30 * 60_000), actor: "工程组·陈默", note: "制动与通信测试通过。" } }),
    alert({ id: "AL-B-010", kind: "information", severity: "info", title: "松林谷夜场压雪计划", description: "今日收班后对松林谷区域进行压雪，不影响日间开放口径。", issuedAt: iso(-6 * 60_000), targetType: "zone", targetId: "Z1", targetLabel: "松林谷" })
  ];
  const baseBa001 = alert({ id: "BA-001", kind: "closure", severity: "critical", title: "TR-020 断连期间多次状态变更", description: "TR-020 在断连期间依次变更为封闭、维保和开放；恢复后须与雪道列表逐条对齐。", issuedAt: iso(900), targetType: "trail", targetId: "TR-020", targetLabel: baseTrailName("TR-020") });
  const baseBa001Resolved = { ...baseBa001, version: 2, status: "resolved", issuedAt: iso(4_600), resolution: { kind: "reopened", at: iso(4_600), actor: "巡检组·韩松", note: "TR-020 冰壳处置完成，恢复开放。" } };
  const baseBa002 = alert({ id: "BA-002", kind: "safety", severity: "warning", title: "TR-020 冰壳排查", description: "与 TR-020 状态变更对应的巡检事项，恢复后保留同一卡片内的处置结论。", issuedAt: iso(2_600), targetType: "trail", targetId: "TR-020", targetLabel: baseTrailName("TR-020") });
  const baseBa003 = alert({ id: "BA-003", kind: "closure", severity: "warning", title: "TR-011 倒树封道", description: "树枝侵入雪道，安全员封堵入口并安排清除。", issuedAt: iso(8_600), targetType: "trail", targetId: "TR-011", targetLabel: baseTrailName("TR-011") });
  const baseBa003Resolved = { ...baseBa003, version: 2, status: "resolved", issuedAt: iso(27_000), resolution: { kind: "reopened", at: iso(27_000), actor: "巡检组·林岚", note: "倒伏树枝清除，复核通过。" } };
  const baseLong = alert({ id: "BA-LONG", kind: "safety", severity: "critical", title: "TR-052 超长告警描述边界", description: longDescription("基准 60 条雪道档", 2200), issuedAt: iso(12_000), targetType: "trail", targetId: "TR-052", targetLabel: baseTrailName("TR-052") });
  const baseLongResolved = { ...baseLong, version: 2, status: "resolved", issuedAt: iso(160_000), resolution: { kind: "resolved", at: iso(160_000), actor: "安全主管·顾山", note: "超长记录对应的现场处置已完成并归档。" } };
  const baseBa004 = alert({ id: "BA-004", kind: "closure", severity: "warning", title: "TR-033 低能见度管控", description: "能见度下降，TR-033 转为天气管控。", issuedAt: iso(63_000), targetType: "trail", targetId: "TR-033", targetLabel: baseTrailName("TR-033") });
  const baseBa004Resolved = { ...baseBa004, version: 2, status: "resolved", issuedAt: iso(122_000), resolution: { kind: "reopened", at: iso(122_000), actor: "调度室·许诺", note: "能见度恢复，解除天气管控。" } };
  const baseBa005 = alert({ id: "BA-005", kind: "closure", severity: "warning", title: "TR-052 检修联动封道", description: "缆道检修联动导致 TR-052 暂时封闭，该通告在 180 秒窗口结束时仍可能处于处置中。", issuedAt: iso(152_000), targetType: "trail", targetId: "TR-052", targetLabel: baseTrailName("TR-052") });
  scenarios.push({
    id: "base", label: "基准 60 条", overview: buildOverview("base", 1, baseTrails, baseLifts, baseInitialAlerts),
    details: makeDetails(baseTrails, 102),
    recovery: {
      schemaVersion: 1, scenarioId: "base", fromRevision: 1, revision: 2, serverTime: iso(180_000), horizonMs: 180_000,
      trailEvents: [
        trailEvent("BE-TR-01", 700, "TR-020", "open", "closed", "瞬时阵风 12m/s", "安全员·周岭"),
        trailEvent("BE-TR-02", 2_400, "TR-020", "closed", "maintenance", "发现局部冰壳", "安全员·周岭"),
        trailEvent("BE-TR-03", 4_300, "TR-020", "maintenance", "open", "冰壳处理完成", "巡检组·韩松"),
        trailEvent("BE-TR-04", 8_200, "TR-011", "open", "closed", "倒伏树枝侵入", "巡检组·林岚"),
        trailEvent("BE-TR-05", 26_000, "TR-011", "closed", "open", "障碍清除并复核", "巡检组·林岚"),
        trailEvent("BE-TR-06", 62_000, "TR-033", "open", "weather", "能见度低于 80m", "调度室·许诺"),
        trailEvent("BE-TR-07", 121_000, "TR-033", "weather", "open", "能见度恢复", "调度室·许诺"),
        trailEvent("BE-TR-08", 151_000, "TR-052", "open", "closed", "设备检修联动", "工程组·陈默")
      ],
      liftEvents: [
        liftEvent("BE-LF-01", 1_800, "TR-L04", 18, 801),
        liftEvent("BE-LF-02", 4_200, "TR-L08", 27, 802),
        liftEvent("BE-LF-03", 40_000, "TR-L02", 9, 803),
        liftEvent("BE-LF-04", 130_000, "TR-L11", 31, 804)
      ],
      alertDeliveries: [
        delivery("BE-D-001", 900, baseBa001),
        delivery("BE-D-DUP-001", 1_500, baseBa001),
        delivery("BE-D-002", 2_600, baseBa002),
        delivery("BE-D-003", 4_600, baseBa001Resolved),
        delivery("BE-D-004", 8_600, baseBa003),
        delivery("BE-D-DUP-003", 9_100, baseBa003),
        delivery("BE-D-005", 12_000, baseLong),
        delivery("BE-D-006", 27_000, baseBa003Resolved),
        delivery("BE-D-007", 63_000, baseBa004),
        delivery("BE-D-008", 122_000, baseBa004Resolved),
        delivery("BE-D-009", 152_000, baseBa005),
        delivery("BE-D-010", 160_000, baseLongResolved)
      ]
    }
  });

  const largeTrails = makeTrails(180, "TL", 505);
  const largeLifts = makeLifts(36, "TL", 506);
  const largeTrailName = (id) => largeTrails.find((trail) => trail.id === id)?.name ?? id;
  const selectedLargeIndexes = [4, 17, 30, 43, 56, 69, 82, 95, 108, 121, 134, 147, 160, 173];
  const largeInitialAlerts = largeTrails.filter((_, index) => selectedLargeIndexes.includes(index)).slice(0, 12).map((trail, index) => alert({
    id: `AL-LG-INIT-${String(index + 1).padStart(2, "0")}`,
    kind: index % 3 === 0 ? "closure" : "safety",
    severity: index % 4 === 0 ? "critical" : "warning",
    title: `${trail.id} ${trail.status === "closed" ? "封道管控" : "巡检关注"}`,
    description: `三倍规模档初始告警：${trail.name}归属${trail.zoneName}，状态以初始成功同步快照为准。`,
    issuedAt: iso(-(8 + index * 5) * 60_000),
    status: trail.status === "open" && index % 5 === 0 ? "resolved" : "active",
    targetType: "trail", targetId: trail.id, targetLabel: trail.name,
    ...(trail.status === "open" && index % 5 === 0 ? { resolution: { kind: "resolved", at: iso(-4 * 60_000), actor: "巡检组", note: "事项已收束。" } } : {})
  }));
  const largeLg001 = alert({ id: "LG-001", kind: "closure", severity: "critical", title: "TL-100 三倍档中断变更", description: "约 180 条雪道规模下的同一条确定性变更，用于核对扩容后的同步与渲染性能。", issuedAt: iso(1_200), targetType: "trail", targetId: "TL-100", targetLabel: largeTrailName("TL-100") });
  const largeLg001Resolved = { ...largeLg001, version: 2, status: "resolved", issuedAt: iso(4_400), resolution: { kind: "reopened", at: iso(4_400), actor: "巡检组·扩容验证", note: "三倍规模下复测合格。" } };
  const largeLg002 = alert({ id: "LG-002", kind: "closure", severity: "warning", title: "TL-080 远端雪道封道", description: "用于长中断窗口中的额外变更。", issuedAt: iso(70_200), targetType: "trail", targetId: "TL-080", targetLabel: largeTrailName("TL-080") });
  scenarios.push({
    id: "large", label: "三倍约 180 条", overview: buildOverview("large", 1, largeTrails, largeLifts, largeInitialAlerts),
    details: makeDetails(largeTrails, 507),
    recovery: {
      schemaVersion: 1, scenarioId: "large", fromRevision: 1, revision: 2, serverTime: iso(180_000), horizonMs: 180_000,
      trailEvents: [
        trailEvent("LE-TR-01", 1_000, "TL-100", "open", "closed", "扩容场景阵风", "巡检组·扩容验证"),
        trailEvent("LE-TR-02", 4_200, "TL-100", "closed", "open", "复测合格", "巡检组·扩容验证"),
        trailEvent("LE-TR-03", 70_000, "TL-080", "open", "closed", "远端风险", "巡检组·林岚"),
        trailEvent("LE-TR-04", 150_000, "TL-080", "closed", "open", "风险解除", "巡检组·林岚")
      ],
      liftEvents: [liftEvent("LE-LF-01", 2_000, "TL-L12", 24, 901), liftEvent("LE-LF-02", 80_000, "TL-L29", 16, 902)],
      alertDeliveries: [
        delivery("LE-D-01", 1_200, largeLg001),
        delivery("LE-D-DUP", 1_600, largeLg001),
        delivery("LE-D-02", 4_400, largeLg001Resolved),
        delivery("LE-D-03", 70_200, largeLg002),
        delivery("LE-D-04", 150_200, { ...largeLg002, version: 2, status: "resolved", issuedAt: iso(150_200), resolution: { kind: "reopened", at: iso(150_200), actor: "巡检组·林岚", note: "风险解除。" } })
      ]
    }
  });

  return scenarios;
}
