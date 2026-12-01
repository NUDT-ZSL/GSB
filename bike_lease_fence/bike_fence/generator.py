"""按固定种子生成可复现的站点租约与栅栏写入事件流样本。

六个站点分别承载验收要求的场景原型：

- S01 滨江站：多终端优先级竞争、同点抢占式移交、等值令牌放行、旧主配置被拦；
- S02 中心站：核心争议——旧主离线错过续约、重连后携过期令牌迟写、
  新主已在新令牌下写入、旧主重新获租后首个越界请求放行；
- S03 东湖站：失联窗口内移交 barrier 提升计数、配置更新同样受栅栏约束、
  平等优先级竞争被拒、反向接管；
- S04 西站：同一逻辑时刻到期 + 重申请 + 高优先级抢占，严格按事件序号排序；
- S05 北站：同一终端连续续约令牌链、主动释放、同终端再获租、被高优先级接管；
- S06 南站：种子随机背景流量、无主窗口写入被拒、等值边界与额外续约链。

生成器内部的 ``TokenPlan`` 仅用于给写入请求赋携带令牌，其分配次序与
引擎规格一致；引擎与独立审计仍各自实现裁决，不依赖本规划器。
"""

from __future__ import annotations

import random

from . import DEFAULT_SEED
from .model import Declaration, Event, EventType, ScenarioBundle


TAG_COMPETITION = "multi_terminal_competition"
TAG_SAME_TICK_RACE = "same_tick_seq_order"
TAG_LINK_FLAP = "lost_reconnect"
TAG_STALE_WRITE = "narrative_stale_write"
TAG_NEW_OWNER_WRITE = "narrative_new_owner_write"
TAG_FIRST_CROSS = "first_crossing_allow"
TAG_EQUAL_TOKEN = "token_equals_current"
TAG_BARRIER_BUMP = "counter_bumped_during_disconnect"
TAG_CONFIG_FENCE = "config_update_fenced"
TAG_RELEASE = "explicit_release"
TAG_RENEW_CHAIN = "continuous_renew_chain"
TAG_NO_OWNER = "write_without_owner"
TAG_INFLIGHT = "inflight_across_handover"
TAG_PRIORITY_DENY = "priority_application_denied"
TAG_LATE_RENEW_DENY = "late_renewal_denied"

COVERAGE_TAGS = [
    TAG_COMPETITION,
    TAG_SAME_TICK_RACE,
    TAG_LINK_FLAP,
    TAG_STALE_WRITE,
    TAG_NEW_OWNER_WRITE,
    TAG_FIRST_CROSS,
    TAG_EQUAL_TOKEN,
    TAG_BARRIER_BUMP,
    TAG_CONFIG_FENCE,
    TAG_RELEASE,
    TAG_RENEW_CHAIN,
    TAG_NO_OWNER,
    TAG_INFLIGHT,
    TAG_PRIORITY_DENY,
    TAG_LATE_RENEW_DENY,
]


class TokenPlan:
    """按引擎令牌规格维护单站点计数，仅用于生成请求携带值。"""

    def __init__(self) -> None:
        self.counter = 0

    def alloc(self) -> int:
        self.counter += 1
        return self.counter

    def grant(self) -> int:
        return self.alloc()

    def renew(self) -> int:
        return self.alloc()

    def handover(self) -> tuple[int, int]:
        barrier_token = self.alloc()
        new_owner_token = self.alloc()
        return barrier_token, new_owner_token


class ScriptBuilder:
    def __init__(self, seed: int) -> None:
        self.seed = seed
        self.rng = random.Random(seed)
        self.declarations: list[Declaration] = []
        self.events: list[Event] = []
        self.plans: dict[str, TokenPlan] = {}
        self.anchors: dict[str, int] = {}

    def declare(
        self,
        terminal_id: str,
        site_id: str,
        lease_ttl: int,
        priority: int,
        terminal_name: str = "",
    ) -> None:
        self.declarations.append(
            Declaration(terminal_id, site_id, lease_ttl, priority, terminal_name)
        )
        self.plans.setdefault(site_id, TokenPlan())

    def plan(self, site_id: str) -> TokenPlan:
        return self.plans[site_id]

    def add(
        self,
        time: int,
        site_id: str,
        terminal_id: str,
        etype: str,
        token: int | None = None,
        sent_at: int | None = None,
        payload: dict | None = None,
        tags: list[str] | None = None,
        note: str = "",
        anchor: str | None = None,
    ) -> Event:
        event = Event(
            seq=len(self.events) + 1,
            time=time,
            site_id=site_id,
            terminal_id=terminal_id,
            etype=etype,
            token=token,
            sent_at=sent_at,
            payload=payload or {},
            tags=list(tags or []),
            note=note,
        )
        self.events.append(event)
        if anchor is not None:
            self.anchors[anchor] = event.seq
        return event


def _build_s01(builder: ScriptBuilder) -> None:
    """S01 滨江站：多终端竞争、优先级抢占、等值放行、配置被拦。"""
    site = "S01"
    builder.declare("T01-A", site, 5, 1, "滨江A终端(低优先级)")
    builder.declare("T01-B", site, 5, 2, "滨江B终端(中优先级)")
    builder.declare("T01-C", site, 10, 3, "滨江C终端(高优先级)")

    tok_a1 = builder.plan(site).grant()
    builder.add(1, site, "T01-A", EventType.LEASE_APPLY,
                note="A 首次申请并获授", anchor="s01_apply_a")

    _, tok_b1 = builder.plan(site).handover()
    builder.add(2, site, "T01-B", EventType.LEASE_APPLY,
                tags=[TAG_COMPETITION],
                note="B 优先级高于在任 A，触发抢占式移交",
                anchor="s01_handover_a_b")

    tok_b2 = builder.plan(site).renew()
    builder.add(3, site, "T01-B", EventType.LEASE_RENEW,
                note="B 续约，租约延长至逻辑时刻 8")

    builder.add(4, site, "T01-B", EventType.VEHICLE_WRITE, token=tok_b2,
                payload={"bike_count": 20},
                tags=[TAG_EQUAL_TOKEN, TAG_NEW_OWNER_WRITE],
                note="携带与当前主属令牌相等的值，栅栏放行")

    builder.add(5, site, "T01-A", EventType.VEHICLE_WRITE, token=tok_a1,
                sent_at=2, payload={"bike_count": 9},
                tags=[TAG_STALE_WRITE, TAG_INFLIGHT],
                note="A 被抢占前发出的旧令牌迟写，移交后到达")

    builder.add(6, site, "T01-A", EventType.CONFIG_UPDATE, token=tok_a1,
                payload={"battery_swap_interval_h": 24},
                tags=[TAG_CONFIG_FENCE],
                note="旧主配置更新同样被栅栏拒绝")

    # t=8：B 续约后的租约到期（引擎按 grant/renew 时刻 + ttl 判定）。
    _, tok_c1 = builder.plan(site).handover()
    builder.add(9, site, "T01-C", EventType.LEASE_APPLY,
                tags=[TAG_COMPETITION],
                note="B 到期后 C 申请，成为新主属",
                anchor="s01_handover_b_c")

    builder.add(10, site, "T01-C", EventType.VEHICLE_WRITE, token=tok_c1,
                payload={"bike_count": 18},
                tags=[TAG_NEW_OWNER_WRITE],
                note="C 新令牌下写入车辆数 18")

    builder.add(11, site, "T01-B", EventType.VEHICLE_WRITE, token=tok_b2,
                sent_at=8, payload={"bike_count": 6},
                tags=[TAG_STALE_WRITE, TAG_INFLIGHT],
                note="B 到期/移交窗口发出的旧令牌写入")

    builder.add(12, site, "T01-B", EventType.CONFIG_UPDATE, token=tok_b2,
                payload={"station_open": True},
                tags=[TAG_CONFIG_FENCE])

    builder.add(13, site, "T01-C", EventType.VEHICLE_WRITE, token=tok_c1,
                payload={"bike_count": 17},
                tags=[TAG_EQUAL_TOKEN],
                note="再次携带恰等于当前令牌的值，放行")

    builder.add(14, site, "T01-A", EventType.LINK_LOST,
                note="A 终端巡检短暂离线")
    builder.add(15, site, "T01-A", EventType.LINK_RECONNECT,
                note="A 链路恢复")
    builder.add(16, site, "T01-A", EventType.LEASE_APPLY,
                tags=[TAG_PRIORITY_DENY],
                note="A 重新申请，但优先级低于在任 C，被拒")
    builder.add(17, site, "T01-B", EventType.LEASE_APPLY,
                tags=[TAG_PRIORITY_DENY],
                note="B 申请，优先级仍低于 C，被拒")


def _build_s02(builder: ScriptBuilder) -> None:
    """S02 中心站：旧主失联错过续约 → 重连迟写 → 新主接管 → 再获租。"""
    site = "S02"
    old, new = "T02-OLD", "T02-NEW"
    builder.declare(old, site, 6, 2, "中心站旧终端(失联)")
    builder.declare(new, site, 8, 3, "中心站新终端(接管)")

    tok_old1 = builder.plan(site).grant()
    builder.add(1, site, old, EventType.LEASE_APPLY,
                note="旧主首次获授令牌 1", anchor="s02_old_grant")

    tok_old2 = builder.plan(site).renew()
    builder.add(2, site, old, EventType.LEASE_RENEW,
                tags=[TAG_RENEW_CHAIN],
                note="旧主续约，令牌轮换为 2，到期时刻 8")

    builder.add(3, site, old, EventType.LINK_LOST,
                tags=[TAG_LINK_FLAP], note="巡检中离线，续约窗口错过")

    # t=8 旧租约到期（无续约事件），引擎自动判定 EXPIRED。
    builder.add(9, site, old, EventType.LINK_RECONNECT,
                tags=[TAG_LINK_FLAP], note="终端恢复连接，仍自认为主属")

    _, tok_new1 = builder.plan(site).handover()
    builder.add(10, site, new, EventType.LEASE_APPLY,
                tags=[TAG_COMPETITION],
                note="调度侧将站点交给 NEW：冻结旧令牌 2，barrier 提升计数，"
                     "NEW 获新令牌",
                anchor="s02_handover_old_new")

    builder.add(11, site, new, EventType.VEHICLE_WRITE, token=tok_new1,
                payload={"bike_count": 12},
                tags=[TAG_NEW_OWNER_WRITE, TAG_EQUAL_TOKEN],
                note="新主在新令牌下写入权威车辆数 12",
                anchor="s02_new_anchor_write")

    builder.add(12, site, old, EventType.VEHICLE_WRITE, token=tok_old2,
                sent_at=9, payload={"bike_count": 7},
                tags=[TAG_STALE_WRITE, TAG_INFLIGHT],
                note="旧主重连后携过期令牌 2 上报 7 辆（试图覆盖 12）",
                anchor="s02_stale_write")

    builder.add(13, site, old, EventType.VEHICLE_WRITE, token=tok_old2,
                sent_at=12, payload={"bike_count": 8},
                tags=[TAG_STALE_WRITE],
                note="旧主重试同一张过期令牌，继续被拦")

    builder.add(14, site, old, EventType.CONFIG_UPDATE, token=tok_old2,
                payload={"bike_capacity": 24},
                tags=[TAG_CONFIG_FENCE, TAG_STALE_WRITE],
                note="旧主过期配置更新被拒")

    # t=18 NEW 租约到期（10+8）。
    _, tok_old3 = builder.plan(site).handover()
    builder.add(19, site, old, EventType.LEASE_APPLY,
                note="旧主重新申请并赢回主属，获得移交后首令牌",
                anchor="s02_handover_new_old")

    builder.add(20, site, old, EventType.VEHICLE_WRITE, token=tok_old3,
                payload={"bike_count": 9},
                tags=[TAG_FIRST_CROSS, TAG_NEW_OWNER_WRITE],
                note="首个令牌不低于当前主属令牌而应放行的旧主请求",
                anchor="s02_first_crossing")

    builder.add(21, site, old, EventType.VEHICLE_WRITE, token=tok_old3,
                payload={"bike_count": 8},
                tags=[TAG_EQUAL_TOKEN],
                note="恰等于当前令牌，边界放行")

    builder.add(22, site, new, EventType.VEHICLE_WRITE, token=tok_new1,
                sent_at=18, payload={"bike_count": 5},
                tags=[TAG_STALE_WRITE, TAG_INFLIGHT],
                note="NEW 失去主属后携旧令牌迟写，反向被栅栏拒绝")


def _build_s03(builder: ScriptBuilder) -> None:
    """S03 东湖站：失联期间计数被 barrier 提升、配置栅栏、反向接管。"""
    site = "S03"
    mid, nxt = "T03-M", "T03-N"
    builder.declare(mid, site, 3, 2, "东湖M终端(短租约)")
    builder.declare(nxt, site, 6, 2, "东湖N终端(同优先级)")

    tok_m1 = builder.plan(site).grant()
    builder.add(1, site, mid, EventType.LEASE_APPLY, note="M 获授令牌 1")
    builder.add(2, site, mid, EventType.VEHICLE_WRITE, token=tok_m1,
                payload={"bike_count": 30}, tags=[TAG_NEW_OWNER_WRITE])
    builder.add(3, site, mid, EventType.LINK_LOST,
                tags=[TAG_LINK_FLAP], note="M 失联")

    # t=4 M 短租约到期（1+3）。
    barrier, tok_n1 = builder.plan(site).handover()
    builder.add(5, site, nxt, EventType.LEASE_APPLY,
                tags=[TAG_BARRIER_BUMP, TAG_COMPETITION],
                note=f"M 失联窗口内移交：冻结令牌 {tok_m1}，barrier 把计数"
                     f"提升到 {barrier}（=最大发放值+1），N 获令牌 {tok_n1}",
                anchor="s03_handover_m_n")

    builder.add(6, site, nxt, EventType.CONFIG_UPDATE, token=tok_n1,
                payload={"max_bikes": 40, "dispatch_interval_min": 5},
                tags=[TAG_CONFIG_FENCE, TAG_NEW_OWNER_WRITE],
                note="新主配置更新生效")

    builder.add(7, site, mid, EventType.VEHICLE_WRITE, token=tok_m1,
                sent_at=3, payload={"bike_count": 15},
                tags=[TAG_STALE_WRITE, TAG_INFLIGHT, TAG_BARRIER_BUMP],
                note="M 失联前发出的写入跨过移交时刻，携令牌 1 被拒")

    builder.add(8, site, mid, EventType.CONFIG_UPDATE, token=tok_m1,
                payload={"max_bikes": 20},
                tags=[TAG_CONFIG_FENCE, TAG_STALE_WRITE],
                note="旧主试图把容量配置改回 20，被拒；配置保持 40")

    tok_n2 = builder.plan(site).renew()
    builder.add(9, site, nxt, EventType.LEASE_RENEW,
                tags=[TAG_RENEW_CHAIN], note="N 续约，令牌轮换为 4，到期 15")

    builder.add(10, site, nxt, EventType.VEHICLE_WRITE, token=tok_n2,
                payload={"bike_count": 28}, tags=[TAG_EQUAL_TOKEN],
                note="等值当前令牌 4，放行")

    builder.add(11, site, mid, EventType.LINK_RECONNECT,
                tags=[TAG_LINK_FLAP], note="M 重连")
    builder.add(12, site, mid, EventType.LEASE_APPLY,
                tags=[TAG_PRIORITY_DENY],
                note="同优先级下在任 N 不被抢占，M 申请被拒")
    builder.add(13, site, mid, EventType.VEHICLE_WRITE, token=tok_m1,
                payload={"bike_count": 12}, tags=[TAG_STALE_WRITE])

    # t=15 N 续约租约到期（9+6）。
    _, tok_m2 = builder.plan(site).handover()
    builder.add(16, site, mid, EventType.LEASE_APPLY,
                note="M 到期窗口后接管回站点", anchor="s03_handover_n_m")
    builder.add(17, site, mid, EventType.VEHICLE_WRITE, token=tok_m2,
                payload={"bike_count": 25}, tags=[TAG_NEW_OWNER_WRITE])
    builder.add(18, site, nxt, EventType.VEHICLE_WRITE, token=tok_n2,
                sent_at=15, payload={"bike_count": 10},
                tags=[TAG_STALE_WRITE, TAG_INFLIGHT])


def _build_s04(builder: ScriptBuilder) -> None:
    """S04 西站：同一逻辑时刻到期/重申请/抢占，严格按 seq 稳定排序。"""
    site = "S04"
    x, y = "T04-X", "T04-Y"
    builder.declare(x, site, 4, 1, "西站X终端(低优先级)")
    builder.declare(y, site, 4, 2, "西站Y终端(高优先级)")

    tok_x1 = builder.plan(site).grant()
    builder.add(1, site, x, EventType.LEASE_APPLY, note="X 获授令牌 1，到期 5")
    builder.add(3, site, x, EventType.LINK_LOST, tags=[TAG_LINK_FLAP])

    # t=5 同一逻辑时刻：先处理 X 到期，再按 seq 处理两条申请。
    tok_x2 = builder.plan(site).grant()
    builder.add(5, site, x, EventType.LEASE_APPLY,
                tags=[TAG_SAME_TICK_RACE],
                note="时刻 5：X 旧租约到期后同刻重新申请（seq 在前），"
                     "获新令牌 2")

    _, tok_y1 = builder.plan(site).handover()
    builder.add(5, site, y, EventType.LEASE_APPLY,
                tags=[TAG_SAME_TICK_RACE, TAG_COMPETITION],
                note="同一时刻 seq 在后的 Y 以更高优先级抢占：冻结令牌 2，"
                     "barrier=3，Y 获令牌 4")

    builder.add(6, site, y, EventType.VEHICLE_WRITE, token=tok_y1,
                payload={"bike_count": 15}, tags=[TAG_EQUAL_TOKEN],
                note="Y 等值令牌放行")
    builder.add(7, site, x, EventType.VEHICLE_WRITE, token=tok_x2,
                sent_at=5, payload={"bike_count": 4},
                tags=[TAG_STALE_WRITE, TAG_SAME_TICK_RACE, TAG_INFLIGHT],
                note="X 同刻刚拿到的令牌 2 随即被抢占栅栏，迟写被拒")
    builder.add(8, site, y, EventType.CONFIG_UPDATE, token=tok_y1,
                payload={"station_label": "西站"}, tags=[TAG_CONFIG_FENCE])
    builder.add(10, site, x, EventType.VEHICLE_WRITE, token=tok_x1,
                payload={"bike_count": 2}, tags=[TAG_STALE_WRITE])

    # t=9 Y 租约到期（5+4）。
    builder.add(11, site, y, EventType.LEASE_RENEW,
                tags=[TAG_LATE_RENEW_DENY],
                note="Y 在租约到期后才发续约，续约被拒，不发放新令牌")


def _build_s05(builder: ScriptBuilder) -> None:
    """S05 北站：连续续约令牌链、主动释放、同终端再获租、被接管。"""
    site = "S05"
    p, q = "T05-P", "T05-Q"
    builder.declare(p, site, 10, 1, "北站P终端")
    builder.declare(q, site, 6, 2, "北站Q终端(高优先级)")

    tok_p1 = builder.plan(site).grant()
    builder.add(1, site, p, EventType.LEASE_APPLY, note="P 首次获授令牌 1")
    tok_p2 = builder.plan(site).renew()
    builder.add(4, site, p, EventType.LEASE_RENEW, tags=[TAG_RENEW_CHAIN],
                note="P 连续续约，令牌 2，到期 14")
    tok_p3 = builder.plan(site).renew()
    builder.add(7, site, p, EventType.LEASE_RENEW, tags=[TAG_RENEW_CHAIN],
                note="P 再次续约，令牌 3，到期 17")
    builder.add(9, site, p, EventType.VEHICLE_WRITE, token=tok_p3,
                payload={"bike_count": 22}, tags=[TAG_EQUAL_TOKEN])

    builder.add(10, site, p, EventType.LEASE_RELEASE, tags=[TAG_RELEASE],
                note="P 主动释放租约，归属版本关闭")

    tok_p4 = builder.plan(site).grant()
    builder.add(11, site, p, EventType.LEASE_APPLY, tags=[TAG_RELEASE],
                note="P 释放后重新申请，同终端新租约获令牌 4")
    builder.add(12, site, p, EventType.VEHICLE_WRITE, token=tok_p4,
                payload={"bike_count": 21}, tags=[TAG_NEW_OWNER_WRITE])

    _, tok_q1 = builder.plan(site).handover()
    builder.add(13, site, q, EventType.LEASE_APPLY,
                tags=[TAG_COMPETITION],
                note="Q 优先级更高，抢占 P：冻结令牌 4，barrier=5，Q 获 6")

    tok_q2 = builder.plan(site).renew()
    builder.add(14, site, q, EventType.LEASE_RENEW,
                tags=[TAG_RENEW_CHAIN], note="Q 续约获令牌 7，到期 20")
    builder.add(15, site, q, EventType.VEHICLE_WRITE, token=tok_q2,
                payload={"bike_count": 19}, tags=[TAG_EQUAL_TOKEN])
    builder.add(16, site, p, EventType.VEHICLE_WRITE, token=tok_p4,
                sent_at=12, payload={"bike_count": 11},
                tags=[TAG_STALE_WRITE, TAG_INFLIGHT])
    builder.add(17, site, q, EventType.CONFIG_UPDATE, token=tok_q2,
                payload={"night_service": True}, tags=[TAG_CONFIG_FENCE])
    builder.add(18, site, p, EventType.VEHICLE_WRITE, token=tok_p3,
                payload={"bike_count": 13}, tags=[TAG_STALE_WRITE])


def _build_s06(builder: ScriptBuilder) -> None:
    """S06 南站：种子随机背景流量、无主写入、等值边界与可选续约链。"""
    site = "S06"
    r1, r2 = "T06-R1", "T06-R2"
    builder.declare(r1, site, 5, 1, "南站R1终端")
    builder.declare(r2, site, 8, 2, "南站R2终端")

    tok_r11 = builder.plan(site).grant()
    builder.add(1, site, r1, EventType.LEASE_APPLY, note="R1 获授令牌 1")
    tok_r12 = builder.plan(site).renew()
    builder.add(3, site, r1, EventType.LEASE_RENEW,
                tags=[TAG_RENEW_CHAIN], note="R1 续约令牌 2，到期 8")
    count_a = builder.rng.randint(12, 30)
    builder.add(4, site, r1, EventType.VEHICLE_WRITE, token=tok_r12,
                payload={"bike_count": count_a}, tags=[TAG_EQUAL_TOKEN])
    builder.add(5, site, r1, EventType.LINK_LOST, tags=[TAG_LINK_FLAP])

    builder.add(9, site, r1, EventType.VEHICLE_WRITE, token=tok_r12,
                payload={"bike_count": builder.rng.randint(1, 10)},
                tags=[TAG_NO_OWNER, TAG_STALE_WRITE],
                note="R1 租约已到期且站点无主，写入因 NO_OWNER 被拒")

    _, tok_r21 = builder.plan(site).handover()
    builder.add(10, site, r2, EventType.LEASE_APPLY,
                tags=[TAG_COMPETITION, TAG_BARRIER_BUMP],
                note="R1 到期后 R2 接管：barrier=3，R2 获令牌 4")
    capacity = builder.rng.randint(30, 60)
    interval = builder.rng.choice([5, 10, 15])
    builder.add(11, site, r2, EventType.CONFIG_UPDATE, token=tok_r21,
                payload={"max_bikes": capacity,
                        "dispatch_interval_min": interval},
                tags=[TAG_CONFIG_FENCE])
    builder.add(12, site, r2, EventType.VEHICLE_WRITE, token=tok_r21,
                payload={"bike_count": builder.rng.randint(10, 25)},
                tags=[TAG_EQUAL_TOKEN, TAG_NEW_OWNER_WRITE])
    builder.add(13, site, r1, EventType.VEHICLE_WRITE, token=tok_r12,
                sent_at=5, payload={"bike_count": builder.rng.randint(1, 9)},
                tags=[TAG_STALE_WRITE, TAG_INFLIGHT])
    builder.add(14, site, r1, EventType.LINK_RECONNECT, tags=[TAG_LINK_FLAP])
    builder.add(15, site, r2, EventType.VEHICLE_WRITE, token=tok_r21,
                payload={"bike_count": builder.rng.randint(10, 25)},
                tags=[TAG_NEW_OWNER_WRITE])

    extra_renew = builder.rng.random() < 0.7
    if extra_renew:
        tok_r22 = builder.plan(site).renew()
        builder.add(16, site, r2, EventType.LEASE_RENEW,
                    tags=[TAG_RENEW_CHAIN], note="种子决定的额外续约")
        builder.add(17, site, r2, EventType.VEHICLE_WRITE, token=tok_r22,
                    payload={"bike_count": builder.rng.randint(10, 25)},
                    tags=[TAG_EQUAL_TOKEN])
        builder.add(18, site, r1, EventType.CONFIG_UPDATE, token=tok_r12,
                    payload={"max_bikes": 10}, tags=[TAG_CONFIG_FENCE,
                                                   TAG_STALE_WRITE])
    else:
        builder.add(16, site, r1, EventType.CONFIG_UPDATE, token=tok_r12,
                    payload={"max_bikes": 10},
                    tags=[TAG_CONFIG_FENCE, TAG_STALE_WRITE])
        builder.add(17, site, r2, EventType.VEHICLE_WRITE, token=tok_r21,
                    payload={"bike_count": builder.rng.randint(10, 25)},
                    tags=[TAG_EQUAL_TOKEN])


def generate_stream(seed: int = DEFAULT_SEED) -> ScenarioBundle:
    """生成完整场景包；相同 ``seed`` 必然得到相同的序号、时刻与载荷。"""
    builder = ScriptBuilder(seed)
    _build_s01(builder)
    _build_s02(builder)
    _build_s03(builder)
    _build_s04(builder)
    _build_s05(builder)
    _build_s06(builder)

    site_names = {
        "S01": "滨江站(多终端竞争)",
        "S02": "中心站(旧主迟写争议)",
        "S03": "东湖站(失联计数提升)",
        "S04": "西站(同刻序号竞争)",
        "S05": "北站(续约链与释放)",
        "S06": "南站(种子随机背景)",
    }
    used_tags = sorted({tag for event in builder.events for tag in event.tags})
    meta = {
        "generator": "bike_lease_fence.generator",
        "seed": seed,
        "site_names": site_names,
        "coverage_tags": COVERAGE_TAGS,
        "used_tags": used_tags,
        "anchors": dict(builder.anchors),
        "event_count": len(builder.events),
        "declaration_count": len(builder.declarations),
        "time_span": [min(e.time for e in builder.events),
                      max(e.time for e in builder.events)],
    }
    return ScenarioBundle(
        seed=seed,
        declarations=builder.declarations,
        events=builder.events,
        meta=meta,
    )
