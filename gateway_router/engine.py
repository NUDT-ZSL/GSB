from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .models import (
    ATTR_BACKEND_DISABLED,
    ATTR_CERT_EXPIRED,
    ATTR_MALFORMED,
    ATTR_MAPPING_MISSING,
    ATTRIBUTION_PRIORITY,
    BACKEND_DISABLED,
    CERT_DISABLED,
    CERT_EXPIRED,
    CERT_NONE,
    CERT_NOT_YET_VALID,
    ConnectionDecision,
    MAPPING_MISSING,
    NO_USABLE_CERTIFICATE,
    PARSE_REJECTED,
    ROUTE_OK,
    ROUTE_REJECTED,
    AggregateBucket,
    AggregateLedger,
    BackendState,
    Certificate,
    HandshakeEvent,
    LedgerEntry,
    ParseResult,
    RouteChange,
    SNIMapping,
    UpdateResult,
)
from .tls import parse_client_hello_hex

UNKNOWN_SNI_KEY = "<unknown>"
UNMAPPED_BACKEND_KEY = "<unmapped>"


@dataclass(frozen=True)
class RoutingSnapshot:
    mapping_version: int
    mappings: Mapping[str, SNIMapping]
    backend_states: Mapping[str, BackendState]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "mapping_version": self.mapping_version,
            "mappings": {
                sni: mapping.to_dict() for sni, mapping in self.mappings.items()
            },
            "backend_states": {
                backend: state.enabled
                for backend, state in self.backend_states.items()
            },
        }


@dataclass(frozen=True)
class ConsistencyDifference:
    connection_id: int
    field: str
    incremental_value: Any
    full_recompute_value: Any

    def to_dict(self) -> Dict[str, Any]:
        return {
            "connection_id": self.connection_id,
            "field": self.field,
            "incremental_value": self.incremental_value,
            "full_recompute_value": self.full_recompute_value,
        }


def _coerce_mapping(sni: str, value: Any) -> SNIMapping:
    if isinstance(value, SNIMapping):
        if value.sni != sni:
            return SNIMapping(sni, value.backend, value.certificates)
        return value
    if isinstance(value, Mapping):
        return SNIMapping.from_mapping(sni, value)
    raise TypeError(f"unsupported mapping value for {sni!r}: {value!r}")


def _ordered_categories(categories: Iterable[str]) -> Tuple[str, ...]:
    present = set(categories)
    return tuple(category for category in ATTRIBUTION_PRIORITY if category in present)


def _select_certificate(
    certificates: Sequence[Certificate], logical_time: float
) -> Tuple[Optional[Certificate], Tuple[str, ...]]:
    usable = [
        certificate
        for certificate in certificates
        if certificate.enabled and certificate.contains(logical_time)
    ]
    reasons: List[str] = []
    if not certificates:
        reasons.append(CERT_NONE)
    for certificate in certificates:
        inside = certificate.contains(logical_time)
        if not certificate.enabled:
            reasons.append(CERT_DISABLED)
        if logical_time < certificate.valid_from:
            reasons.append(CERT_NOT_YET_VALID)
        elif logical_time > certificate.valid_until:
            reasons.append(CERT_EXPIRED)
        elif not inside and certificate.enabled:
            reasons.append(CERT_EXPIRED)

    if not usable:
        return None, tuple(dict.fromkeys(reasons or [CERT_NONE]))
    # A valid configuration has exactly one usable certificate. If a handover
    # makes two certificates valid at an inclusive boundary, choose the most
    # recently issued one deterministically and expose the fact in decision
    # details.
    selected = sorted(
        usable, key=lambda item: (item.valid_from, item.fingerprint), reverse=True
    )[0]
    return selected, tuple(dict.fromkeys(reasons))


class GatewayRouter:
    """Incremental ClientHello parser, router, ledger, and aggregator."""

    def __init__(
        self,
        events: Iterable[HandshakeEvent | Mapping[str, Any]],
        mappings: Mapping[str, SNIMapping | Mapping[str, Any]],
        backend_states: Optional[
            Mapping[str, BackendState | bool | Mapping[str, Any]]
        ] = None,
        mapping_version: int = 1,
    ) -> None:
        coerced_events = [
            event
            if isinstance(event, HandshakeEvent)
            else HandshakeEvent.from_mapping(event)
            for event in events
        ]
        ids = [event.connection_id for event in coerced_events]
        if len(ids) != len(set(ids)):
            raise ValueError("handshake connection_id values must be unique")
        self._events: Tuple[HandshakeEvent, ...] = tuple(
            sorted(coerced_events, key=lambda event: (event.arrival_time, event.connection_id))
        )
        self._event_by_connection = {
            event.connection_id: event for event in self._events
        }
        self._mappings: Dict[str, SNIMapping] = {
            sni: _coerce_mapping(sni, mapping)
            for sni, mapping in mappings.items()
        }
        self._backend_states: Dict[str, BackendState] = {}
        for backend, state in (backend_states or {}).items():
            self._backend_states[backend] = BackendState.coerce(backend, state)
        self._mapping_version = int(mapping_version)
        self._parse_results: Dict[int, ParseResult] = {}
        self._decisions: Dict[int, ConnectionDecision] = {}
        self._ledger_current: Dict[int, LedgerEntry] = {}
        self._ledger_history: List[LedgerEntry] = []
        self._connection_revision: Dict[int, int] = {}
        self._revision = 0

        for event in self._events:
            parsed = parse_client_hello_hex(
                event.client_hello_hex,
                connection_id=event.connection_id,
                arrival_time=event.arrival_time,
            )
            self._parse_results[event.connection_id] = parsed
            decision = self._adjudicate(
                event, parsed, mapping_version=self._mapping_version
            )
            self._store_decision(decision, record_ledger=True)

    @property
    def events(self) -> Tuple[HandshakeEvent, ...]:
        return self._events

    @property
    def parse_results(self) -> Mapping[int, ParseResult]:
        return dict(self._parse_results)

    @property
    def decisions(self) -> Mapping[int, ConnectionDecision]:
        return dict(self._decisions)

    @property
    def mapping_version(self) -> int:
        return self._mapping_version

    @property
    def mappings(self) -> Mapping[str, SNIMapping]:
        return dict(self._mappings)

    @property
    def backend_states(self) -> Mapping[str, BackendState]:
        return dict(self._backend_states)

    def snapshot(self) -> RoutingSnapshot:
        return RoutingSnapshot(
            mapping_version=self._mapping_version,
            mappings=dict(self._mappings),
            backend_states=dict(self._backend_states),
        )

    def decision_for(self, connection_id: int) -> ConnectionDecision:
        return self._decisions[int(connection_id)]

    def ledger_entry(self, connection_id: int) -> LedgerEntry:
        return self._ledger_current[int(connection_id)]

    def ledger_history(
        self,
        connection_id: Optional[int] = None,
        sni: Optional[str] = None,
    ) -> Tuple[LedgerEntry, ...]:
        entries: Iterable[LedgerEntry] = self._ledger_history
        if connection_id is not None:
            connection_id = int(connection_id)
            entries = (
                entry
                for entry in entries
                if entry.connection_id == connection_id
            )
        if sni is not None:
            entries = (entry for entry in entries if entry.sni == sni)
        return tuple(sorted(entries, key=lambda entry: entry.revision))

    def ledger_current_entries(self) -> Mapping[int, LedgerEntry]:
        return dict(self._ledger_current)

    def backend_usage(self) -> Mapping[str, int]:
        usage: Counter[str] = Counter()
        for decision in self._decisions.values():
            if decision.status == ROUTE_OK and decision.backend:
                usage[decision.backend] += 1
        return dict(sorted(usage.items()))

    def _adjudicate(
        self,
        event: HandshakeEvent,
        parsed: ParseResult,
        mapping_version: int,
    ) -> ConnectionDecision:
        if not parsed.ok:
            code = parsed.rejection_code
            return ConnectionDecision(
                connection_id=event.connection_id,
                arrival_time=event.arrival_time,
                parse_status=parsed.parse_status,
                status=ROUTE_REJECTED,
                sni=None,
                alpn=parsed.alpn,
                supported_versions=parsed.supported_versions,
                route_target=None,
                backend=None,
                certificate_fingerprint=None,
                certificate_valid_from=None,
                certificate_valid_until=None,
                mapping_version=mapping_version,
                rejection_code=code,
                error_offset=parsed.error_offset,
                field_path=parsed.field_path,
                primary_attribution=ATTR_MALFORMED,
                secondary_attributions=(),
                reason_codes=(code,) if code else (),
                detail=parsed.detail,
            )

        sni = parsed.sni
        assert sni is not None
        mapping = self._mappings.get(sni)
        if mapping is None:
            return ConnectionDecision(
                connection_id=event.connection_id,
                arrival_time=event.arrival_time,
                parse_status=parsed.parse_status,
                status=ROUTE_REJECTED,
                sni=sni,
                alpn=parsed.alpn,
                supported_versions=parsed.supported_versions,
                route_target=None,
                backend=None,
                certificate_fingerprint=None,
                certificate_valid_from=None,
                certificate_valid_until=None,
                mapping_version=mapping_version,
                rejection_code=MAPPING_MISSING,
                error_offset=None,
                field_path=f"mapping[{sni}]",
                primary_attribution=ATTR_MAPPING_MISSING,
                secondary_attributions=(),
                reason_codes=(MAPPING_MISSING,),
                detail=f"SNI {sni!r} is not present in the mapping table",
            )

        backend = mapping.backend
        backend_state = self._backend_states.get(backend, BackendState(backend, True))
        certificate, certificate_reasons = _select_certificate(
            mapping.certificates, event.arrival_time
        )
        attributions = set()
        reason_codes: List[str] = []
        rejection_code: Optional[str] = None
        field_path = f"mapping[{sni}]"
        detail: Optional[str] = None

        if certificate is None:
            attributions.add(ATTR_CERT_EXPIRED)
            reason_codes.extend(certificate_reasons or (CERT_NONE,))
            rejection_code = NO_USABLE_CERTIFICATE
            field_path = f"mapping[{sni}].certificates"
            detail = (
                "no certificate is enabled and valid at logical time "
                f"{event.arrival_time}; observed states: "
                f"{', '.join(reason_codes)}"
            )
        if not backend_state.enabled:
            attributions.add(ATTR_BACKEND_DISABLED)
            reason_codes.append(BACKEND_DISABLED)
            if rejection_code is None:
                rejection_code = BACKEND_DISABLED
                field_path = f"backend_states[{backend}].enabled"
                detail = f"backend {backend!r} is declared disabled"

        ordered = _ordered_categories(attributions)
        primary = ordered[0] if ordered else None
        secondary = ordered[1:]
        if rejection_code is not None:
            return ConnectionDecision(
                connection_id=event.connection_id,
                arrival_time=event.arrival_time,
                parse_status=parsed.parse_status,
                status=ROUTE_REJECTED,
                sni=sni,
                alpn=parsed.alpn,
                supported_versions=parsed.supported_versions,
                route_target=None,
                backend=backend,
                certificate_fingerprint=None,
                certificate_valid_from=None,
                certificate_valid_until=None,
                mapping_version=mapping_version,
                rejection_code=rejection_code,
                error_offset=None,
                field_path=field_path,
                primary_attribution=primary,
                secondary_attributions=secondary,
                reason_codes=tuple(dict.fromkeys(reason_codes)),
                detail=detail,
            )

        assert certificate is not None
        return ConnectionDecision(
            connection_id=event.connection_id,
            arrival_time=event.arrival_time,
            parse_status=parsed.parse_status,
            status=ROUTE_OK,
            sni=sni,
            alpn=parsed.alpn,
            supported_versions=parsed.supported_versions,
            route_target=backend,
            backend=backend,
            certificate_fingerprint=certificate.fingerprint,
            certificate_valid_from=certificate.valid_from,
            certificate_valid_until=certificate.valid_until,
            mapping_version=mapping_version,
            rejection_code=None,
            error_offset=None,
            field_path=f"mapping[{sni}].certificates[{certificate.fingerprint}]",
            primary_attribution=None,
            secondary_attributions=(),
            reason_codes=(),
            detail=None,
        )

    def _store_decision(
        self, decision: ConnectionDecision, record_ledger: bool
    ) -> None:
        self._decisions[decision.connection_id] = decision
        if record_ledger:
            self._record_ledger(decision)

    def _record_ledger(self, decision: ConnectionDecision) -> None:
        self._revision += 1
        connection_revision = self._connection_revision.get(
            decision.connection_id, 0
        ) + 1
        self._connection_revision[decision.connection_id] = connection_revision
        entry = LedgerEntry(
            connection_id=decision.connection_id,
            revision=self._revision,
            connection_revision=connection_revision,
            adjudicated_at=decision.arrival_time,
            mapping_version=decision.mapping_version,
            sni=decision.sni,
            status=decision.status,
            route_target=decision.route_target,
            backend=decision.backend,
            certificate_fingerprint=decision.certificate_fingerprint,
            certificate_valid_from=decision.certificate_valid_from,
            certificate_valid_until=decision.certificate_valid_until,
            rejection_code=decision.rejection_code,
            field_path=decision.field_path,
            primary_attribution=decision.primary_attribution,
            secondary_attributions=decision.secondary_attributions,
            reason_codes=decision.reason_codes,
        )
        self._ledger_current[decision.connection_id] = entry
        self._ledger_history.append(entry)

    def apply_update(
        self,
        mapping_updates: Optional[
            Mapping[str, SNIMapping | Mapping[str, Any]]
        ] = None,
        mapping_removals: Iterable[str] = (),
        backend_updates: Optional[
            Mapping[str, BackendState | bool | Mapping[str, Any]]
        ] = None,
        mapping_version: Optional[int] = None,
    ) -> UpdateResult:
        """Apply one logical update and re-adjudicate only dependent SNIs."""

        updates = {
            sni: _coerce_mapping(sni, mapping)
            for sni, mapping in (mapping_updates or {}).items()
        }
        removals = set(mapping_removals)
        backend_changes: Dict[str, BackendState] = {}
        for backend, state in (backend_updates or {}).items():
            backend_changes[backend] = BackendState.coerce(backend, state)

        if not updates and not removals and not backend_changes:
            raise ValueError("apply_update requires at least one change")

        old_mappings = dict(self._mappings)
        old_backend_states = dict(self._backend_states)
        mapping_changed = bool(updates or removals)
        old_mapping_version = self._mapping_version
        if mapping_version is None:
            new_mapping_version = old_mapping_version + (1 if mapping_changed else 0)
        else:
            new_mapping_version = int(mapping_version)
            if new_mapping_version < old_mapping_version:
                raise ValueError("mapping_version cannot move backwards")

        affected_snis = set(updates) | removals
        changed_backend_ids = {
            backend
            for backend, state in backend_changes.items()
            if old_backend_states.get(
                backend, BackendState(backend, True)
            ).enabled
            != state.enabled
        }
        for sni, mapping in old_mappings.items():
            if mapping.backend in changed_backend_ids:
                affected_snis.add(sni)
        for sni, mapping in updates.items():
            if mapping.backend in changed_backend_ids:
                affected_snis.add(sni)

        for sni in removals:
            self._mappings.pop(sni, None)
        self._mappings.update(updates)
        self._backend_states.update(backend_changes)
        self._mapping_version = new_mapping_version

        connection_ids = sorted(
            connection_id
            for connection_id, parsed in self._parse_results.items()
            if parsed.sni in affected_snis
        )
        changes: List[RouteChange] = []
        for connection_id in connection_ids:
            event = self._event_by_connection[connection_id]
            old_decision = self._decisions[connection_id]
            new_decision = self._adjudicate(
                event,
                self._parse_results[connection_id],
                mapping_version=self._mapping_version,
            )
            self._store_decision(new_decision, record_ledger=True)
            if self._decision_signature(old_decision) != self._decision_signature(
                new_decision
            ):
                sources, detail = self._classify_change(
                    old_decision,
                    new_decision,
                    old_mappings,
                    self._mappings,
                    old_backend_states,
                    self._backend_states,
                )
                changes.append(
                    RouteChange(
                        connection_id=connection_id,
                        sni=new_decision.sni,
                        old_status=old_decision.status,
                        new_status=new_decision.status,
                        old_route_target=old_decision.route_target,
                        new_route_target=new_decision.route_target,
                        old_rejection_code=old_decision.rejection_code,
                        new_rejection_code=new_decision.rejection_code,
                        old_certificate_fingerprint=(
                            old_decision.certificate_fingerprint
                        ),
                        new_certificate_fingerprint=(
                            new_decision.certificate_fingerprint
                        ),
                        source=sources[0],
                        sources=sources,
                        detail=detail,
                    )
                )

        return UpdateResult(
            map_version=self._mapping_version,
            affected_snis=tuple(sorted(affected_snis)),
            recomputed_connection_ids=tuple(connection_ids),
            changes=tuple(changes),
        )

    def update_mapping(
        self,
        sni: str,
        mapping: SNIMapping | Mapping[str, Any],
        mapping_version: Optional[int] = None,
    ) -> UpdateResult:
        return self.apply_update(
            mapping_updates={sni: mapping}, mapping_version=mapping_version
        )

    def remove_mapping(
        self, sni: str, mapping_version: Optional[int] = None
    ) -> UpdateResult:
        return self.apply_update(
            mapping_removals=(sni,), mapping_version=mapping_version
        )

    def set_backend_enabled(
        self,
        backend: str,
        enabled: bool,
        mapping_version: Optional[int] = None,
    ) -> UpdateResult:
        return self.apply_update(
            backend_updates={backend: enabled},
            mapping_version=mapping_version,
        )

    @staticmethod
    def _decision_signature(decision: ConnectionDecision) -> Tuple[Any, ...]:
        return (
            decision.status,
            decision.route_target,
            decision.rejection_code,
            decision.certificate_fingerprint,
            decision.backend,
            decision.primary_attribution,
            decision.secondary_attributions,
            decision.reason_codes,
            decision.field_path,
        )

    @staticmethod
    def _classify_change(
        old_decision: ConnectionDecision,
        new_decision: ConnectionDecision,
        old_mappings: Mapping[str, SNIMapping],
        new_mappings: Mapping[str, SNIMapping],
        old_backend_states: Mapping[str, BackendState],
        new_backend_states: Mapping[str, BackendState],
    ) -> Tuple[Tuple[str, ...], str]:
        sni = new_decision.sni or old_decision.sni
        old_mapping = old_mappings.get(sni) if sni else None
        new_mapping = new_mappings.get(sni) if sni else None
        sources: List[str] = []
        details: List[str] = []

        if old_mapping is None or new_mapping is None:
            if old_mapping != new_mapping:
                sources.append("mapping_entry")
                details.append(
                    "SNI mapping was added" if old_mapping is None else "SNI mapping was removed"
                )
        else:
            if old_mapping.backend != new_mapping.backend:
                sources.append("mapping_entry")
                details.append(
                    f"backend mapping changed from {old_mapping.backend!r} "
                    f"to {new_mapping.backend!r}"
                )
            old_certs = {
                certificate.fingerprint: certificate
                for certificate in old_mapping.certificates
            }
            new_certs = {
                certificate.fingerprint: certificate
                for certificate in new_mapping.certificates
            }
            if set(old_certs) != set(new_certs):
                sources.append("mapping_entry")
                details.append("certificate set in the mapping entry changed")
                if (
                    old_decision.certificate_fingerprint
                    != new_decision.certificate_fingerprint
                ):
                    sources.append("certificate_validity")
                    details.append(
                        "the selected certificate changed after the certificate "
                        "set was renewed or replaced"
                    )
            for fingerprint in set(old_certs) & set(new_certs):
                old_cert = old_certs[fingerprint]
                new_cert = new_certs[fingerprint]
                if (
                    old_cert.valid_from,
                    old_cert.valid_until,
                ) != (
                    new_cert.valid_from,
                    new_cert.valid_until,
                ):
                    sources.append("certificate_validity")
                    details.append(
                        f"certificate {fingerprint!r} validity changed "
                        f"[{old_cert.valid_from}, {old_cert.valid_until}] -> "
                        f"[{new_cert.valid_from}, {new_cert.valid_until}]"
                    )
                if old_cert.enabled != new_cert.enabled:
                    sources.append("certificate_enabled")
                    details.append(
                        f"certificate {fingerprint!r} enabled changed "
                        f"{old_cert.enabled} -> {new_cert.enabled}"
                    )

        backend_ids = {
            backend
            for backend in (
                old_mapping.backend if old_mapping else None,
                new_mapping.backend if new_mapping else None,
                old_decision.backend,
                new_decision.backend,
            )
            if backend
        }
        backend_changed = False
        for backend in backend_ids:
            old_state = old_backend_states.get(
                backend, BackendState(backend, True)
            )
            new_state = new_backend_states.get(
                backend, BackendState(backend, True)
            )
            if old_state.enabled != new_state.enabled:
                backend_changed = True
                details.append(
                    f"backend {backend!r} enabled changed "
                    f"{old_state.enabled} -> {new_state.enabled}"
                )
        if backend_changed:
            sources.append("backend_status")

        sources = list(dict.fromkeys(sources))
        source_order = (
            "certificate_validity",
            "certificate_enabled",
            "mapping_entry",
            "backend_status",
        )
        sources = [source for source in source_order if source in sources]
        if not sources:
            sources = ["decision_recompute"]
            details.append("decision changed after dependency re-adjudication")
        if not details:
            details.append(f"{old_decision.status} -> {new_decision.status}")
        return tuple(sources), "; ".join(details)

    def full_recompute_decisions(self) -> Dict[int, ConnectionDecision]:
        """Pure full recompute with the current snapshot, used for verification."""

        result: Dict[int, ConnectionDecision] = {}
        for event in self._events:
            parsed = self._parse_results[event.connection_id]
            result[event.connection_id] = self._adjudicate(
                event, parsed, mapping_version=self._mapping_version
            )
        return result

    def incremental_consistency_differences(
        self,
    ) -> Tuple[ConsistencyDifference, ...]:
        full = self.full_recompute_decisions()
        differences: List[ConsistencyDifference] = []
        for connection_id in sorted(self._decisions):
            incremental = self._decisions[connection_id].comparison_fields()
            recomputed = full[connection_id].comparison_fields()
            for field, incremental_value in incremental.items():
                full_value = recomputed[field]
                if incremental_value != full_value:
                    differences.append(
                        ConsistencyDifference(
                            connection_id=connection_id,
                            field=field,
                            incremental_value=incremental_value,
                            full_recompute_value=full_value,
                        )
                    )
        return tuple(differences)

    def aggregate(self) -> AggregateLedger:
        sni_accumulators: Dict[str, Dict[str, Any]] = {}
        backend_accumulators: Dict[str, Dict[str, Any]] = {}
        routed_success = 0
        rejection_total = 0

        for connection_id in sorted(self._decisions):
            decision = self._decisions[connection_id]
            sni_key = decision.sni or UNKNOWN_SNI_KEY
            if decision.backend:
                backend_key = decision.backend
            elif decision.sni:
                backend_key = UNMAPPED_BACKEND_KEY
            else:
                backend_key = UNKNOWN_SNI_KEY
            for dimension, key, target in (
                ("sni", sni_key, sni_accumulators),
                ("backend", backend_key, backend_accumulators),
            ):
                accumulator = target.setdefault(
                    key,
                    {
                        "dimension": dimension,
                        "success": 0,
                        "rejected": 0,
                        "primary": Counter(),
                        "secondary": Counter(),
                        "all": Counter(),
                        "codes": Counter(),
                    },
                )
                if decision.status == ROUTE_OK:
                    accumulator["success"] += 1
                    routed_success += 1 if dimension == "sni" else 0
                elif decision.status == ROUTE_REJECTED:
                    accumulator["rejected"] += 1
                    rejection_total += 1 if dimension == "sni" else 0
                    if decision.primary_attribution:
                        accumulator["primary"][decision.primary_attribution] += 1
                        accumulator["all"][decision.primary_attribution] += 1
                    for category in decision.secondary_attributions:
                        accumulator["secondary"][category] += 1
                        accumulator["all"][category] += 1
                    if decision.rejection_code:
                        accumulator["codes"][decision.rejection_code] += 1

        def finalize(
            raw: Mapping[str, Dict[str, Any]]
        ) -> Dict[str, AggregateBucket]:
            result: Dict[str, AggregateBucket] = {}
            for key in sorted(raw):
                accumulator = raw[key]
                categories = set(accumulator["all"])
                ordered = _ordered_categories(categories)
                primary = ordered[0] if ordered else None
                secondary = ordered[1:]
                result[key] = AggregateBucket(
                    dimension=accumulator["dimension"],
                    key=key,
                    routed_success=accumulator["success"],
                    rejection_total=accumulator["rejected"],
                    rejections_by_category=dict(
                        sorted(accumulator["primary"].items())
                    ),
                    secondary_attribution_counts=dict(
                        sorted(accumulator["secondary"].items())
                    ),
                    all_attribution_counts=dict(
                        sorted(accumulator["all"].items())
                    ),
                    rejection_codes=dict(sorted(accumulator["codes"].items())),
                    primary_attribution=primary,
                    secondary_attributions=secondary,
                )
            return result

        return AggregateLedger(
            by_sni=finalize(sni_accumulators),
            by_backend=finalize(backend_accumulators),
            routed_success=routed_success,
            rejection_total=rejection_total,
        )
