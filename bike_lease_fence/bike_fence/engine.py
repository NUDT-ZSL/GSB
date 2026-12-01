"""租约状态机 + 栅栏令牌发放 + 请求裁决引擎。

推进规则（全部基于整数逻辑时刻，不读外部时钟）：

* 时间线由输入事件时刻与租约到期时刻（``授予/续约时刻 + 声明租约时长``）
  共同驱动；同一逻辑时刻先处理到期迁移，再按 ``(time, seq)`` 稳定顺序
  处理事件。
* 每个站点维护严格递增的令牌计数器；每次授予/续约发放一个 GRANT/RENEW
  令牌；主属终端变更（移交）时先冻结旧主当前令牌，再分配一个 BARRIER
  （取值 = 当前最大发放值 + 1），随后向新主发放 GRANT 令牌。
* 写入/配置请求裁决：站点存在主属且 ``请求令牌 >= 当前主属令牌`` 放行，
  否则拒绝（``STALE_TOKEN`` / ``NO_OWNER``）。
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass, field
from typing import Any

from .model import (
    Event,
    EventType,
    LeaseState,
    RejectReason,
    ScenarioBundle,
    Verdict,
)


@dataclass
class LeaseRuntime:
    lease_id: str
    site_id: str
    terminal_id: str
    version: int
    state: str
    granted_at: int
    expires_at: int
    ttl: int
    grant_token: int
    latest_token: int
    grant_seq: int
    effective_seq: int
    timer_epoch: int = 0


@dataclass
class SiteRuntime:
    site_id: str
    counter: int = 0
    ledger_seq: int = 0
    next_version: int = 1
    owner: str | None = None
    owner_token: int | None = None
    owner_version: int | None = None
    last_owner: str | None = None
    last_token: int | None = None
    last_version: int | None = None
    last_exit_reason: str | None = None
    link_online: dict[str, bool] = field(default_factory=dict)


@dataclass
class EngineResult:
    bundle: ScenarioBundle
    trace: list[dict[str, Any]]
    ledger: list[dict[str, Any]]
    requests: list[dict[str, Any]]
    adjudications: list[dict[str, Any]]
    ownership_versions: list[dict[str, Any]]
    handovers: list[dict[str, Any]]
    vehicle_history: list[dict[str, Any]]
    site_counts: dict[str, int]
    site_configs: dict[tuple[str, str], dict[str, Any]]
    leases: list[LeaseRuntime]

    def adjudication_by_seq(self) -> dict[int, dict[str, Any]]:
        return {row["request_seq"]: row for row in self.adjudications}

    def request_by_seq(self) -> dict[int, dict[str, Any]]:
        return {row["seq"]: row for row in self.requests}

    def tokens_for_terminal(self, terminal_id: str) -> list[int]:
        return [
            row["token"]
            for row in self.ledger
            if row["kind"] in ("GRANT", "RENEW")
            and row["holder_terminal"] == terminal_id
        ]

    def issuance_for_site(self, site_id: str) -> list[dict[str, Any]]:
        return [
            row
            for row in self.ledger
            if row["site_id"] == site_id and row["kind"] in ("GRANT", "RENEW")
        ]


class LeaseFenceEngine:
    def __init__(self, bundle: ScenarioBundle) -> None:
        self.bundle = bundle
        self.declarations = bundle.declarations_by_terminal()
        self.sites: dict[str, SiteRuntime] = {
            site_id: SiteRuntime(site_id) for site_id in bundle.site_ids()
        }
        self.leases: dict[str, LeaseRuntime] = {}
        self.terminal_leases: dict[str, list[LeaseRuntime]] = {}
        self.terminal_episode: dict[str, int] = {}
        self.terminal_state: dict[str, str] = {}
        self.version_index: dict[tuple[str, int], dict[str, Any]] = {}
        self.trace: list[dict[str, Any]] = []
        self.ledger: list[dict[str, Any]] = []
        self.requests: list[dict[str, Any]] = []
        self.adjudications: list[dict[str, Any]] = []
        self.ownership_versions: list[dict[str, Any]] = []
        self.handovers: list[dict[str, Any]] = []
        self.vehicle_history: list[dict[str, Any]] = []
        self.site_counts: dict[str, int] = {
            site_id: 0 for site_id in bundle.site_ids()
        }
        self.site_configs: dict[tuple[str, str], dict[str, Any]] = {}
        self.timer_heap: list[tuple[int, str, int]] = []

    # ------------------------------------------------------------------ ledger
    def _allocate(
        self,
        site_id: str,
        kind: str,
        holder: str | None,
        time: int,
        event_seq: int | None,
        reason: str,
        detail: str = "",
    ) -> int:
        site = self.sites[site_id]
        site.counter += 1
        site.ledger_seq += 1
        token = site.counter
        self.ledger.append(
            {
                "site_id": site_id,
                "ledger_order": site.ledger_seq,
                "token": token,
                "kind": kind,
                "holder_terminal": holder,
                "time": time,
                "event_seq": event_seq,
                "reason": reason,
                "detail": detail,
            }
        )
        return token

    def _record_marker(
        self,
        site_id: str,
        kind: str,
        token: int,
        holder: str | None,
        time: int,
        event_seq: int | None,
        reason: str,
        detail: str = "",
    ) -> None:
        """记录不消耗令牌计数的台账标记（如 FREEZE 复用既有冻结令牌值）。"""
        site = self.sites[site_id]
        site.ledger_seq += 1
        self.ledger.append(
            {
                "site_id": site_id,
                "ledger_order": site.ledger_seq,
                "token": token,
                "kind": kind,
                "holder_terminal": holder,
                "time": time,
                "event_seq": event_seq,
                "reason": reason,
                "detail": detail,
            }
        )

    def _max_issued_token(self, site_id: str) -> int:
        values = [
            row["token"]
            for row in self.ledger
            if row["site_id"] == site_id and row["kind"] in ("GRANT", "RENEW")
        ]
        return max(values, default=0)

    # ------------------------------------------------------------------ trace
    def _trace(
        self,
        site_id: str,
        terminal_id: str,
        time: int,
        event_seq: int | None,
        trace_kind: str,
        transition: str,
        from_state: str,
        to_state: str,
        event_type: str,
        basis: str,
        token: int | None = None,
        detail: str = "",
    ) -> None:
        self.trace.append(
            {
                "site_id": site_id,
                "terminal_id": terminal_id,
                "time": time,
                "event_seq": event_seq,
                "trace_kind": trace_kind,
                "transition": transition,
                "from_state": from_state,
                "to_state": to_state,
                "event_type": event_type,
                "basis": basis,
                "token": token,
                "detail": detail,
            }
        )

    # ------------------------------------------------------------------ timers
    def _schedule_expiry(self, lease: LeaseRuntime) -> None:
        lease.timer_epoch += 1
        heapq.heappush(
            self.timer_heap,
            (lease.expires_at, lease.lease_id, lease.timer_epoch),
        )

    def _expire_due(self, now: int) -> None:
        while self.timer_heap and self.timer_heap[0][0] <= now:
            expires_at, lease_id, epoch = heapq.heappop(self.timer_heap)
            lease = self.leases.get(lease_id)
            if lease is None:
                continue
            if lease.timer_epoch != epoch or lease.expires_at != expires_at:
                continue
            if lease.state != LeaseState.ACTIVE:
                continue
            self._expire_lease(lease, now)

    def _expire_lease(self, lease: LeaseRuntime, now: int) -> None:
        lease.state = LeaseState.EXPIRED
        self.terminal_state[lease.terminal_id] = LeaseState.EXPIRED
        site = self.sites[lease.site_id]
        basis = (
            f"到期判定仅依据声明租约时长 {lease.ttl} 与授予时刻 "
            f"{lease.granted_at}（末次续约事件 seq#{lease.effective_seq}）："
            f"到期时刻 = {lease.expires_at}，逻辑时刻 {now} 到期触发"
        )
        self._trace(
            lease.site_id,
            lease.terminal_id,
            now,
            lease.effective_seq,
            "LEASE",
            "EXPIRE",
            LeaseState.ACTIVE,
            LeaseState.EXPIRED,
            "LEASE_EXPIRY",
            basis,
            token=lease.latest_token,
            detail=f"lease_id={lease.lease_id}；version=v{lease.version}",
        )
        if site.owner == lease.terminal_id and site.owner_version == lease.version:
            version_row = self.version_index[(lease.site_id, lease.version)]
            version_row["superseded_at"] = now
            site.owner = None
            site.owner_token = None
            site.owner_version = None
            site.last_owner = lease.terminal_id
            site.last_token = lease.latest_token
            site.last_version = lease.version
            site.last_exit_reason = LeaseState.EXPIRED

    # ------------------------------------------------------------- ownership
    def _new_lease(
        self,
        site_id: str,
        terminal_id: str,
        version: int,
        time: int,
        event_seq: int,
        token: int,
    ) -> LeaseRuntime:
        declaration = self.declarations[terminal_id]
        self.terminal_episode[terminal_id] = (
            self.terminal_episode.get(terminal_id, 0) + 1
        )
        episode = self.terminal_episode[terminal_id]
        lease = LeaseRuntime(
            lease_id=f"{site_id}-{terminal_id}-L{episode}",
            site_id=site_id,
            terminal_id=terminal_id,
            version=version,
            state=LeaseState.ACTIVE,
            granted_at=time,
            expires_at=time + declaration.lease_ttl,
            ttl=declaration.lease_ttl,
            grant_token=token,
            latest_token=token,
            grant_seq=event_seq,
            effective_seq=event_seq,
        )
        self.leases[lease.lease_id] = lease
        self.terminal_leases.setdefault(terminal_id, []).append(lease)
        self.terminal_state[terminal_id] = LeaseState.ACTIVE
        self._schedule_expiry(lease)
        return lease

    def _add_version(
        self,
        site: SiteRuntime,
        terminal_id: str,
        version: int,
        token: int,
        time: int,
        expires_at: int,
        handover_from: str | None,
        handover_reason: str,
        basis: str,
        event_seq: int,
    ) -> dict[str, Any]:
        row = {
            "site_id": site.site_id,
            "version": version,
            "terminal_id": terminal_id,
            "token": token,
            "granted_at": time,
            "expires_at": expires_at,
            "superseded_at": None,
            "handover_from": handover_from,
            "handover_reason": handover_reason,
            "basis": basis,
            "event_seq": event_seq,
            "latest_token": token,
            "latest_token_at": time,
        }
        self.ownership_versions.append(row)
        self.version_index[(site.site_id, version)] = row
        return row

    def _grant_fresh(
        self, event: Event, reason: str, basis: str
    ) -> None:
        site = self.sites[event.site_id]
        terminal_id = event.terminal_id
        version = site.next_version
        site.next_version += 1
        previous_state = self.terminal_state.get(terminal_id, LeaseState.IDLE)
        token = self._allocate(
            event.site_id,
            "GRANT",
            terminal_id,
            event.time,
            event.seq,
            reason,
            detail=basis,
        )
        lease = self._new_lease(
            event.site_id, terminal_id, version, event.time, event.seq, token
        )
        self._add_version(
            site,
            terminal_id,
            version,
            token,
            event.time,
            lease.expires_at,
            handover_from=None,
            handover_reason=reason,
            basis=basis,
            event_seq=event.seq,
        )
        self._trace(
            event.site_id,
            terminal_id,
            event.time,
            event.seq,
            "LEASE",
            "GRANT",
            previous_state,
            LeaseState.ACTIVE,
            EventType.LEASE_APPLY,
            basis,
            token=token,
            detail=f"lease_id={lease.lease_id}；到期时刻 {lease.expires_at}",
        )
        site.owner = terminal_id
        site.owner_token = token
        site.owner_version = version
        site.last_owner = terminal_id
        site.last_token = token
        site.last_version = version
        site.last_exit_reason = None

    def _perform_handover(
        self,
        event: Event,
        from_terminal: str,
        from_token: int,
        from_version: int | None,
        reason: str,
        basis_chain: list[str],
    ) -> None:
        site = self.sites[event.site_id]
        to_terminal = event.terminal_id
        now = event.time
        previous_state = self.terminal_state.get(to_terminal, LeaseState.IDLE)

        self._record_marker(
            event.site_id,
            "FREEZE",
            from_token,
            from_terminal,
            now,
            event.seq,
            "FREEZE_OLD_TOKEN",
            detail=f"移交前冻结旧主 {from_terminal} 当前令牌 {from_token}",
        )
        if from_version is not None:
            old_row = self.version_index.get((event.site_id, from_version))
            if old_row is not None and old_row["superseded_at"] is None:
                old_row["superseded_at"] = now

        old_lease = self._active_lease(from_terminal)
        if old_lease is not None:
            if reason == "priority_preempt":
                old_lease.state = LeaseState.REVOKED
                self.terminal_state[from_terminal] = LeaseState.REVOKED
                self._trace(
                    event.site_id,
                    from_terminal,
                    now,
                    event.seq,
                    "LEASE",
                    "REVOKE",
                    LeaseState.ACTIVE,
                    LeaseState.REVOKED,
                    EventType.LEASE_APPLY,
                    basis_chain[-1] if basis_chain else "高优先级终端抢占",
                    token=from_token,
                    detail=f"lease_id={old_lease.lease_id} 被优先级抢占终止",
                )
            else:
                old_lease.state = LeaseState.EXPIRED
                self.terminal_state[from_terminal] = LeaseState.EXPIRED

        max_issued = self._max_issued_token(event.site_id)
        barrier_token = self._allocate(
            event.site_id,
            "BARRIER",
            None,
            now,
            event.seq,
            "HANDOVER_BARRIER",
            detail=(
                f"主属移交 {from_terminal}->{to_terminal}：冻结旧令牌 "
                f"{from_token}；本次 BARRIER 把计数提升到 "
                f"{max_issued + 1}（不小于当前最大发放值 {max_issued} + 1），"
                "随后新主 GRANT 令牌在其之后继续严格递增"
            ),
        )

        version = site.next_version
        site.next_version += 1
        new_token = self._allocate(
            event.site_id,
            "GRANT",
            to_terminal,
            now,
            event.seq,
            "HANDOVER_GRANT",
            detail=f"移交后向新主 {to_terminal} 发放首令牌",
        )
        lease = self._new_lease(
            event.site_id, to_terminal, version, now, event.seq, new_token
        )
        basis = "；".join(basis_chain)
        self._add_version(
            site,
            to_terminal,
            version,
            new_token,
            now,
            lease.expires_at,
            handover_from=from_terminal,
            handover_reason=reason,
            basis=basis,
            event_seq=event.seq,
        )
        self._trace(
            event.site_id,
            to_terminal,
            now,
            event.seq,
            "LEASE",
            "GRANT",
            previous_state,
            LeaseState.ACTIVE,
            EventType.LEASE_APPLY,
            basis,
            token=new_token,
            detail=(
                f"移交版本 v{version}；barrier={barrier_token}；"
                f"新主首令牌={new_token}；到期 {lease.expires_at}"
            ),
        )

        site.owner = to_terminal
        site.owner_token = new_token
        site.owner_version = version
        site.last_owner = to_terminal
        site.last_token = new_token
        site.last_version = version
        site.last_exit_reason = None

        self.handovers.append(
            {
                "site_id": event.site_id,
                "version": version,
                "time": now,
                "event_seq": event.seq,
                "from_terminal": from_terminal,
                "from_token": from_token,
                "from_version": from_version,
                "to_terminal": to_terminal,
                "to_token": new_token,
                "barrier_token": barrier_token,
                "max_issued_before": max_issued,
                "reason": reason,
                "basis": basis_chain,
                "inflight_blocked": [],
                "effective_after": [],
            }
        )

    def _active_lease(self, terminal_id: str) -> LeaseRuntime | None:
        leases = self.terminal_leases.get(terminal_id, [])
        for lease in reversed(leases):
            if lease.state == LeaseState.ACTIVE:
                return lease
        return None

    # ------------------------------------------------------------- events
    def _handle_apply(self, event: Event) -> None:
        site = self.sites[event.site_id]
        terminal_id = event.terminal_id
        declaration = self.declarations[terminal_id]

        if self._active_lease(terminal_id) is not None:
            self._trace(
                event.site_id, terminal_id, event.time, event.seq,
                "LEASE", "APPLY_DUPLICATE", LeaseState.ACTIVE, LeaseState.ACTIVE,
                EventType.LEASE_APPLY,
                f"终端 {terminal_id} 已有 ACTIVE 租约，重复申请不重复发放令牌",
            )
            return

        if site.owner is not None:
            owner_decl = self.declarations[site.owner]
            if declaration.priority > owner_decl.priority:
                chain = [
                    f"申请 #{event.seq} @t{event.time}：{terminal_id}"
                    f"（优先级 {declaration.priority}，租约 {declaration.lease_ttl}）申请站点 {event.site_id}",
                    f"在任主属 {site.owner}（优先级 {owner_decl.priority}，"
                    f"当前令牌 {site.owner_token}，版本 v{site.owner_version}）",
                    f"优先级比较 {declaration.priority} > {owner_decl.priority}："
                    "触发优先级抢占式移交，旧租约在该逻辑时刻终止",
                ]
                self._perform_handover(
                    event,
                    site.owner,
                    site.owner_token or 0,
                    site.owner_version,
                    "priority_preempt",
                    chain,
                )
                return
            self._trace(
                event.site_id, terminal_id, event.time, event.seq,
                "LEASE", "APPLY_DENIED",
                self.terminal_state.get(terminal_id, LeaseState.IDLE),
                self.terminal_state.get(terminal_id, LeaseState.IDLE),
                EventType.LEASE_APPLY,
                f"申请被拒：{terminal_id} 优先级 {declaration.priority} "
                f"不高于在任主属 {site.owner} 优先级 {owner_decl.priority}；"
                "租约主属维持不变，不发放令牌",
            )
            return

        if site.last_owner is not None and site.last_owner != terminal_id:
            exit_text = {
                LeaseState.EXPIRED: "旧主租约已按时长到期",
                LeaseState.RELEASED: "旧主已主动释放",
                LeaseState.REVOKED: "旧主已被抢占终止",
            }.get(site.last_exit_reason, "旧主租约已结束")
            chain = [
                f"申请 #{event.seq} @t{event.time}：{terminal_id}"
                f"（优先级 {declaration.priority}，租约 {declaration.lease_ttl}）申请站点 {event.site_id}",
                f"上一任主属 {site.last_owner}（版本 v{site.last_version}，"
                f"末次令牌 {site.last_token}）：{exit_text}，站点当前无主",
                "进入主属移交流程：冻结旧令牌 → BARRIER 提升计数 → 向新主发放令牌",
            ]
            self._perform_handover(
                event,
                site.last_owner,
                site.last_token or 0,
                site.last_version,
                f"takeover_after_{site.last_exit_reason.lower()}"
                if site.last_exit_reason
                else "takeover",
                chain,
            )
            return

        reason = (
            "same_terminal_regrant"
            if site.last_owner == terminal_id
            else "initial_grant"
        )
        basis = (
            f"申请 #{event.seq} @t{event.time}：终端 {terminal_id} 声明租约时长 "
            f"{declaration.lease_ttl}、优先级 {declaration.priority}；"
            + (
                "该终端租约结束后重新申请，按新租约授予并发放新令牌"
                if reason == "same_terminal_regrant"
                else "站点尚无主属，首次授予租约并发放栅栏令牌"
            )
            + f"；到期时刻 = {event.time} + {declaration.lease_ttl}"
            f" = {event.time + declaration.lease_ttl}"
        )
        self._grant_fresh(event, reason, basis)

    def _handle_renew(self, event: Event) -> None:
        site = self.sites[event.site_id]
        terminal_id = event.terminal_id
        lease = self._active_lease(terminal_id)
        if lease is not None and site.owner == terminal_id and (
            site.owner_version == lease.version
        ):
            declaration = self.declarations[terminal_id]
            old_expires = lease.expires_at
            new_expires = event.time + declaration.lease_ttl
            token = self._allocate(
                event.site_id,
                "RENEW",
                terminal_id,
                event.time,
                event.seq,
                "LEASE_RENEW",
                detail=f"续约发放新栅栏令牌；到期 {old_expires} -> {new_expires}",
            )
            lease.expires_at = new_expires
            lease.latest_token = token
            lease.effective_seq = event.seq
            self._schedule_expiry(lease)
            site.owner_token = token
            version_row = self.version_index[(event.site_id, lease.version)]
            version_row["latest_token"] = token
            version_row["latest_token_at"] = event.time
            self._trace(
                event.site_id,
                terminal_id,
                event.time,
                event.seq,
                "LEASE",
                "RENEW",
                LeaseState.ACTIVE,
                LeaseState.ACTIVE,
                EventType.LEASE_RENEW,
                f"续约成立 @seq{event.seq} t{event.time}：租约时长 "
                f"{declaration.lease_ttl}，到期时刻 {old_expires} -> "
                f"{new_expires}；发放新栅栏令牌 {token}，旧令牌随即被栅栏"
                "比较规则降级",
                token=token,
                detail=f"lease_id={lease.lease_id}",
            )
            return

        if lease is None:
            state = self.terminal_state.get(terminal_id, LeaseState.IDLE)
            reason_text = f"终端无 ACTIVE 租约（当前状态 {state}），续约无效，不发放令牌"
            transition = "RENEW_DENIED_NO_LEASE"
        elif lease.state == LeaseState.EXPIRED:
            reason_text = (
                f"续约被拒：租约已于时刻 {lease.expires_at} 按时长到期"
                f"（授予 t{lease.granted_at}+ttl {lease.ttl}），错过续约窗口"
            )
            transition = "RENEW_DENIED_EXPIRED"
        elif site.owner != terminal_id:
            reason_text = (
                f"续约被拒：{terminal_id} 已不是站点 {event.site_id} 当前主属"
                f"（当前主属 {site.owner}，令牌 {site.owner_token}）"
            )
            transition = "RENEW_DENIED_NOT_OWNER"
        else:
            reason_text = "续约被拒：租约状态不满足续约条件"
            transition = "RENEW_DENIED"
        self._trace(
            event.site_id, terminal_id, event.time, event.seq,
            "LEASE", transition,
            self.terminal_state.get(terminal_id, LeaseState.IDLE),
            self.terminal_state.get(terminal_id, LeaseState.IDLE),
            EventType.LEASE_RENEW, reason_text,
        )

    def _handle_release(self, event: Event) -> None:
        site = self.sites[event.site_id]
        terminal_id = event.terminal_id
        lease = self._active_lease(terminal_id)
        if lease is not None and site.owner == terminal_id:
            lease.state = LeaseState.RELEASED
            self.terminal_state[terminal_id] = LeaseState.RELEASED
            version_row = self.version_index[(event.site_id, lease.version)]
            version_row["superseded_at"] = event.time
            self._trace(
                event.site_id, terminal_id, event.time, event.seq,
                "LEASE", "RELEASE", LeaseState.ACTIVE, LeaseState.RELEASED,
                EventType.LEASE_RELEASE,
                f"终端 {terminal_id} @seq{event.seq} t{event.time} 主动释放租约"
                f"（lease_id={lease.lease_id}）；归属版本 v{lease.version} 关闭",
                token=lease.latest_token,
            )
            site.owner = None
            site.owner_token = None
            site.owner_version = None
            site.last_owner = terminal_id
            site.last_token = lease.latest_token
            site.last_version = lease.version
            site.last_exit_reason = LeaseState.RELEASED
            return
        self._trace(
            event.site_id, terminal_id, event.time, event.seq,
            "LEASE", "RELEASE_IGNORED",
            self.terminal_state.get(terminal_id, LeaseState.IDLE),
            self.terminal_state.get(terminal_id, LeaseState.IDLE),
            EventType.LEASE_RELEASE,
            f"释放请求被忽略：{terminal_id} 无在任 ACTIVE 租约",
        )

    def _handle_link(self, event: Event) -> None:
        site = self.sites[event.site_id]
        terminal_id = event.terminal_id
        was_online = site.link_online.get(terminal_id, True)
        if event.etype == EventType.LINK_LOST:
            to_online = False
            transition = "LINK_LOST"
            basis = f"链路失联事件 @seq{event.seq} t{event.time}：终端离线，" \
                    "租约状态不因此立即改变，但续约窗口可能因离线错过"
        else:
            to_online = True
            transition = "LINK_RECONNECT"
            basis = f"链路重连事件 @seq{event.seq} t{event.time}：终端恢复在线，" \
                    "租约是否仍有效完全由到期时刻判定"
        site.link_online[terminal_id] = to_online
        self._trace(
            event.site_id, terminal_id, event.time, event.seq,
            "LINK", transition,
            "ONLINE" if was_online else "OFFLINE",
            "ONLINE" if to_online else "OFFLINE",
            event.etype,
            basis,
        )

    def _ownership_lineage(self, site_id: str, at_time: int) -> list[str]:
        lines = []
        for row in self.ownership_versions:
            if row["site_id"] != site_id:
                continue
            end = row["superseded_at"]
            interval = f"t{row['granted_at']}~{end if end is not None else '至今'}"
            lines.append(
                f"版本 v{row['version']}：{row['terminal_id']} 持令牌 "
                f"{row['token']}（续约后最新 {row['latest_token']}），"
                f"有效期 {interval}"
                + (f"，移交自 {row['handover_from']}" if row["handover_from"] else "")
            )
        return lines

    def _handle_write(self, event: Event) -> None:
        site = self.sites[event.site_id]
        request_row = {
            "seq": event.seq,
            "time": event.time,
            "site_id": event.site_id,
            "terminal_id": event.terminal_id,
            "kind": event.etype,
            "token": event.token,
            "sent_at": event.sent_at,
            "payload": event.payload,
            "tags": list(event.tags),
            "note": event.note,
        }
        self.requests.append(request_row)

        count_before = self.site_counts[event.site_id]
        chain: list[str] = [
            f"请求 #{event.seq} @逻辑时刻 t{event.time}：终端 "
            f"{event.terminal_id} 提交 {event.etype}，携带栅栏令牌 "
            f"{event.token}"
            + (f"，发送时刻 t{event.sent_at}" if event.sent_at is not None else ""),
        ]

        if site.owner is None or site.owner_token is None:
            verdict = Verdict.REJECT
            reason = RejectReason.NO_OWNER
            current_owner = None
            current_token = None
            count_after = count_before
            chain.append(
                f"站点 {event.site_id} 当前无主属（租约均已到期/释放/终止），"
                "任何携带令牌都没有可比对的当前主属令牌 → 拒绝"
            )
        elif event.token is None:
            verdict = Verdict.REJECT
            reason = RejectReason.STALE_TOKEN
            current_owner = site.owner
            current_token = site.owner_token
            count_after = count_before
            chain.append("请求未携带栅栏令牌 → 拒绝")
        elif event.token < site.owner_token:
            verdict = Verdict.REJECT
            reason = RejectReason.STALE_TOKEN
            current_owner = site.owner
            current_token = site.owner_token
            count_after = count_before
            chain.append(
                f"当前主属为 {site.owner}（归属版本 v{site.owner_version}），"
                f"当前主属令牌 = {site.owner_token}"
            )
            chain.append(
                f"栅栏比较：携带令牌 {event.token} < 当前令牌 "
                f"{site.owner_token} → 判定为旧主过期写入，拒绝且不更新车辆数"
            )
            chain.extend(f"归属轨迹：{line}" for line in self._ownership_lineage(
                event.site_id, event.time))
            latest_handover = [
                h for h in self.handovers if h["site_id"] == event.site_id
                and h["time"] <= event.time
            ]
            if latest_handover:
                handover = latest_handover[-1]
                chain.append(
                    f"最近移交 @t{handover['time']}（seq#{handover['event_seq']}）："
                    f"{handover['from_terminal']} 令牌 {handover['from_token']} "
                    f"冻结，BARRIER={handover['barrier_token']}，"
                    f"{handover['to_terminal']} 新令牌 {handover['to_token']}"
                )
        else:
            verdict = Verdict.ALLOW
            reason = "FENCE_OK"
            current_owner = site.owner
            current_token = site.owner_token
            chain.append(
                f"当前主属为 {site.owner}（版本 v{site.owner_version}），"
                f"当前主属令牌 = {site.owner_token}"
            )
            chain.append(
                f"栅栏比较：携带令牌 {event.token} >= 当前令牌 "
                f"{site.owner_token} → 放行"
                + ("（恰相等，命中令牌等值边界）"
                   if event.token == site.owner_token else "")
            )

            if event.etype == EventType.VEHICLE_WRITE:
                new_count = int(event.payload.get("bike_count", count_before))
                count_after = new_count
                self.site_counts[event.site_id] = new_count
                chain.append(
                    f"应用车辆数写入：{count_before} → {new_count}"
                )
            else:
                count_after = count_before
                for key, value in event.payload.items():
                    self.site_configs[(event.site_id, key)] = {
                        "site_id": event.site_id,
                        "config_key": key,
                        "config_value": value,
                        "updated_at": event.time,
                        "request_seq": event.seq,
                        "token": event.token,
                    }
                chain.append(
                    "应用配置更新："
                    + ", ".join(f"{k}={v!r}" for k, v in event.payload.items())
                )

        self.adjudications.append(
            {
                "request_seq": event.seq,
                "site_id": event.site_id,
                "time": event.time,
                "writer_terminal": event.terminal_id,
                "request_kind": event.etype,
                "carried_token": event.token,
                "sent_at": event.sent_at,
                "verdict": verdict,
                "reason_code": reason,
                "current_owner": current_owner,
                "current_token": current_token,
                "basis_chain": chain,
                "count_before": count_before,
                "count_after": count_after,
                "applied": verdict == Verdict.ALLOW,
                "tags": list(event.tags),
                "note": event.note,
            }
        )
        if event.etype == EventType.VEHICLE_WRITE:
            self.vehicle_history.append(
                {
                    "site_id": event.site_id,
                    "request_seq": event.seq,
                    "time": event.time,
                    "terminal_id": event.terminal_id,
                    "token": event.token,
                    "verdict": verdict,
                    "count_before": count_before,
                    "count_after": count_after,
                    "payload_count": int(event.payload.get("bike_count", -1)),
                }
            )

    # ------------------------------------------------------------------ run
    def _fill_inflight_disposition(self) -> None:
        requests_by_seq = {row["seq"]: row for row in self.requests}
        verdict_by_seq = {row["request_seq"]: row for row in self.adjudications}
        for handover in self.handovers:
            site_id = handover["site_id"]
            h_time = handover["time"]
            next_handover_time = None
            for other in self.handovers:
                if other["site_id"] == site_id and other["time"] > h_time:
                    next_handover_time = other["time"]
                    break
            blocked: list[dict[str, Any]] = []
            effective: list[dict[str, Any]] = []
            for request in self.requests:
                if request["site_id"] != site_id:
                    continue
                sent_at = request["sent_at"]
                if (
                    sent_at is not None
                    and sent_at <= h_time < request["time"]
                ):
                    verdict = verdict_by_seq[request["seq"]]
                    blocked.append(
                        {
                            "request_seq": request["seq"],
                            "terminal_id": request["terminal_id"],
                            "kind": request["kind"],
                            "carried_token": request["token"],
                            "sent_at": sent_at,
                            "processed_at": request["time"],
                            "verdict": verdict["verdict"],
                            "reason_code": verdict["reason_code"],
                        }
                    )
                if (
                    request["terminal_id"] == handover["to_terminal"]
                    and request["time"] >= h_time
                    and (next_handover_time is None
                         or request["time"] < next_handover_time)
                ):
                    verdict = verdict_by_seq[request["seq"]]
                    if verdict["verdict"] == Verdict.ALLOW:
                        effective.append(
                            {
                                "request_seq": request["seq"],
                                "terminal_id": request["terminal_id"],
                                "kind": request["kind"],
                                "carried_token": request["token"],
                                "processed_at": request["time"],
                                "effect": (
                                    f"车辆数={request['payload'].get('bike_count')}"
                                    if request["kind"] == EventType.VEHICLE_WRITE
                                    else f"配置={request['payload']}"
                                ),
                            }
                        )
            handover["inflight_blocked"] = sorted(
                blocked, key=lambda row: row["request_seq"]
            )
            handover["effective_after"] = sorted(
                effective, key=lambda row: row["request_seq"]
            )

    def run(self) -> EngineResult:
        events = self.bundle.sorted_events()
        index = 0
        while index < len(events) or self.timer_heap:
            next_event_time = (
                events[index].time if index < len(events) else None
            )
            next_expiry_time = (
                self.timer_heap[0][0] if self.timer_heap else None
            )
            candidates = [
                t for t in (next_event_time, next_expiry_time) if t is not None
            ]
            if not candidates:
                break
            now = min(candidates)
            self._expire_due(now)
            while index < len(events) and events[index].time <= now:
                event = events[index]
                index += 1
                self._dispatch(event)

        self._fill_inflight_disposition()
        return EngineResult(
            bundle=self.bundle,
            trace=self.trace,
            ledger=self.ledger,
            requests=self.requests,
            adjudications=self.adjudications,
            ownership_versions=self.ownership_versions,
            handovers=self.handovers,
            vehicle_history=self.vehicle_history,
            site_counts=dict(self.site_counts),
            site_configs=dict(self.site_configs),
            leases=list(self.leases.values()),
        )

    def _dispatch(self, event: Event) -> None:
        if event.etype == EventType.LEASE_APPLY:
            self._handle_apply(event)
        elif event.etype == EventType.LEASE_RENEW:
            self._handle_renew(event)
        elif event.etype == EventType.LEASE_RELEASE:
            self._handle_release(event)
        elif event.etype in (EventType.LINK_LOST, EventType.LINK_RECONNECT):
            self._handle_link(event)
        elif event.etype in (EventType.VEHICLE_WRITE, EventType.CONFIG_UPDATE):
            self._handle_write(event)
        else:  # pragma: no cover - 生成器保证不出现
            raise ValueError(f"未知事件类型: {event.etype}")


def run_engine(bundle: ScenarioBundle) -> EngineResult:
    return LeaseFenceEngine(bundle).run()
