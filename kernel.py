"""Rollout state-machine kernel.

Advances a declarative staged rollout over a logical tick sequence,
routes signing-request batches onto old/new versions, keeps per-stage
traffic ledgers, persists state for interrupt/resume, and exports the
stage traffic view.
"""

import hashlib
import json
import os

from declaration import validate_declaration

REQUEST_TYPES = ("sign_event", "cert_chain_digest", "doc_digest")

VERDICT_ADVANCED = "ADVANCED"
VERDICT_HELD = "HELD"
VERDICT_COMPLETED = "COMPLETED"

ATTR_STABLE = "STABLE_DURATION_INSUFFICIENT"
ATTR_PROTECT = "PROTECTION_LIMIT_EXCEEDED"

DIFF_TIME_ALIGNMENT = "time_alignment"
DIFF_BATCH_ATTRIBUTION = "batch_attribution"

STATE_FILE = "runtime_state.json"
EXPORT_FILE = "export_view.json"


def declaration_hash(decl):
    blob = json.dumps(decl, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def _blank_type_stats():
    return {t: {"total": 0, "by_version": {}, "responses": {}} for t in REQUEST_TYPES}


def _blank_ledger(stage_id, planned_percent):
    return {
        "stage_id": stage_id,
        "planned_percent": planned_percent,
        "start_tick": None,
        "end_tick": None,
        "dwell": 0,
        "batches": 0,
        "requests": 0,
        "by_version": {},
        "by_type": _blank_type_stats(),
        "responses": {},
        "actual_percent": 0.0,
        "sum_check": "ok",
        "verdict": None,
        "attribution": None,
        "exceeded_ratio": None,
        "affected_stage": None,
    }


def route_batch(batch, cumulative_percent, old_version, new_version, cert_valid):
    """Deterministically route one batch onto versions.

    Exactly cumulative_percent * n / 100 requests (those with the
    smallest routing keys) land on the new version, so the actual
    switched ratio matches the planned ratio for well-formed batches.
    """
    count = len(batch)
    switched = int(cumulative_percent * count) // 100
    ordered = sorted(batch, key=lambda r: (r["rand"], r["id"]))
    routed = []
    for rank, req in enumerate(ordered):
        version = new_version if rank < switched else old_version
        response = "ok"
        if version == new_version and not cert_valid and req["type"] == "sign_event":
            response = "receipt_error"
        routed.append(
            {"id": req["id"], "type": req["type"], "version": version, "response": response}
        )
    return routed


class RolloutKernel:
    """Incremental, persistable rollout state machine."""

    def __init__(self, declaration, state_dir=None):
        self.decl = validate_declaration(declaration)
        self.stages = self.decl["stages"]
        self.state_dir = state_dir
        self.state = None

    # -- state lifecycle -------------------------------------------------

    def load_or_init(self):
        """Load persisted state if present, otherwise start fresh.

        Returns True when a fresh state was created, False when resumed.
        Raises RuntimeError if the persisted declaration differs.
        """
        path = self._state_path()
        if path and os.path.exists(path):
            with open(path, "r", encoding="utf-8") as fh:
                self.state = json.load(fh)
            if self.state["declaration_hash"] != declaration_hash(self.decl):
                raise RuntimeError(
                    "persisted state belongs to a different declaration; "
                    "use --reset to start over"
                )
            return False
        first = self.stages[0]
        self.state = {
            "declaration_hash": declaration_hash(self.decl),
            "next_tick_index": 0,
            "stage_index": 0,
            "stage_start_tick": None,
            "cumulative_percent": first["traffic_percent"],
            "current_ledger": _blank_ledger(first["id"], first["traffic_percent"]),
            "finalized": [],
            "holds": [],
            "diffs": [],
            "finished": False,
        }
        return True

    def save_state(self):
        path = self._state_path()
        if not path:
            return
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.state, fh, ensure_ascii=False, indent=2, sort_keys=True)
        os.replace(tmp, path)

    def _state_path(self):
        if not self.state_dir:
            return None
        return os.path.join(self.state_dir, STATE_FILE)

    # -- tick processing ---------------------------------------------------

    @property
    def next_tick_index(self):
        return self.state["next_tick_index"]

    def process_tick(self, entry):
        st = self.state
        if st["finished"]:
            raise RuntimeError("rollout already finished")
        tick = entry["tick"]
        batch = entry["batch"]
        ledger = st["current_ledger"]
        if ledger["start_tick"] is None:
            ledger["start_tick"] = tick
            st["stage_start_tick"] = tick

        cert_valid = st["stage_index"] >= self.decl.get("cert_valid_from_stage", 0)
        routed = route_batch(
            batch,
            st["cumulative_percent"],
            self.decl["from_version"],
            self.decl["to_version"],
            cert_valid,
        )
        self._absorb(ledger, routed, tick)
        st["next_tick_index"] += 1

        dwell = tick - st["stage_start_tick"] + 1
        idx = st["stage_index"]
        if idx >= len(self.stages) - 1:
            return
        current = self.stages[idx]
        nxt = self.stages[idx + 1]
        stable_ok = dwell >= current["min_stable_ticks"]
        protect_ok = nxt["traffic_percent"] <= self.decl["protection_ratio"]
        if stable_ok and protect_ok:
            self._finalize_current(VERDICT_ADVANCED, tick, dwell)
            st["stage_index"] = idx + 1
            st["stage_start_tick"] = None
            st["cumulative_percent"] += nxt["traffic_percent"]
            st["current_ledger"] = _blank_ledger(nxt["id"], st["cumulative_percent"])
        else:
            reasons = []
            if not stable_ok:
                reasons.append(ATTR_STABLE)
            if not protect_ok:
                reasons.append(ATTR_PROTECT)
            st["holds"].append(
                {
                    "tick": tick,
                    "stage_id": current["id"],
                    "dwell": dwell,
                    "min_stable_ticks": current["min_stable_ticks"],
                    "reasons": reasons,
                    "next_stage_id": nxt["id"],
                    "next_stage_percent": nxt["traffic_percent"],
                    "protection_ratio": self.decl["protection_ratio"],
                    "exceeded_ratio": max(0.0, nxt["traffic_percent"] - self.decl["protection_ratio"]),
                }
            )

    def finish(self):
        """Finalize the open stage after the last tick."""
        st = self.state
        if st["finished"]:
            return
        ledger = st["current_ledger"]
        idx = st["stage_index"]
        dwell = ledger["dwell"]
        if idx == len(self.stages) - 1:
            self._finalize_current(VERDICT_COMPLETED, ledger["end_tick"], dwell)
        else:
            current = self.stages[idx]
            nxt = self.stages[idx + 1]
            if dwell < current["min_stable_ticks"]:
                attribution = ATTR_STABLE
            else:
                attribution = ATTR_PROTECT
            self._finalize_current(
                VERDICT_HELD,
                ledger["end_tick"],
                dwell,
                attribution=attribution,
                exceeded_ratio=max(0.0, nxt["traffic_percent"] - self.decl["protection_ratio"]),
                affected_stage=nxt["id"],
            )
        st["finished"] = True

    # -- export ------------------------------------------------------------

    def export_view(self):
        st = self.state
        stages = st["finalized"]
        totals = {"requests": 0, "by_version": {}, "by_type": _blank_type_stats(), "responses": {}}
        for ledger in stages:
            self._merge(totals, ledger)
        totals["sum_check"] = (
            "ok" if sum(totals["by_version"].values()) == totals["requests"] else "mismatch"
        )
        idx = st["stage_index"]
        cumulative = st["cumulative_percent"]
        return {
            "service": self.decl["service"],
            "from_version": self.decl["from_version"],
            "to_version": self.decl["to_version"],
            "protection_ratio": self.decl["protection_ratio"],
            "current_stage": self.stages[idx]["id"],
            "switched_percent": cumulative,
            "effective_version": self.decl["to_version"] if cumulative > 0 else self.decl["from_version"],
            "finished": st["finished"],
            "stages": stages,
            "holds": st["holds"],
            "diffs": st["diffs"],
            "totals": totals,
        }

    # -- internals ---------------------------------------------------------

    def _absorb(self, ledger, routed, tick):
        ledger["end_tick"] = tick
        ledger["dwell"] = tick - ledger["start_tick"] + 1
        ledger["batches"] += 1
        for item in routed:
            ledger["requests"] += 1
            ledger["by_version"][item["version"]] = ledger["by_version"].get(item["version"], 0) + 1
            ledger["responses"][item["response"]] = ledger["responses"].get(item["response"], 0) + 1
            tstats = ledger["by_type"][item["type"]]
            tstats["total"] += 1
            tstats["by_version"][item["version"]] = tstats["by_version"].get(item["version"], 0) + 1
            tstats["responses"][item["response"]] = tstats["responses"].get(item["response"], 0) + 1

    def _merge(self, totals, ledger):
        totals["requests"] += ledger["requests"]
        for version, count in ledger["by_version"].items():
            totals["by_version"][version] = totals["by_version"].get(version, 0) + count
        for response, count in ledger["responses"].items():
            totals["responses"][response] = totals["responses"].get(response, 0) + count
        for rtype in REQUEST_TYPES:
            src = ledger["by_type"][rtype]
            dst = totals["by_type"][rtype]
            dst["total"] += src["total"]
            for version, count in src["by_version"].items():
                dst["by_version"][version] = dst["by_version"].get(version, 0) + count
            for response, count in src["responses"].items():
                dst["responses"][response] = dst["responses"].get(response, 0) + count

    def _finalize_current(self, verdict, end_tick, dwell, attribution=None,
                          exceeded_ratio=None, affected_stage=None):
        st = self.state
        ledger = st["current_ledger"]
        ledger["verdict"] = verdict
        ledger["attribution"] = attribution
        ledger["exceeded_ratio"] = exceeded_ratio
        ledger["affected_stage"] = affected_stage
        ledger["end_tick"] = end_tick
        ledger["dwell"] = dwell
        new_count = ledger["by_version"].get(self.decl["to_version"], 0)
        if ledger["requests"]:
            ledger["actual_percent"] = round(new_count * 100.0 / ledger["requests"], 6)
        ledger["sum_check"] = (
            "ok" if sum(ledger["by_version"].values()) == ledger["requests"] else "mismatch"
        )
        self._record_diff(ledger)
        st["finalized"].append(ledger)
        st["current_ledger"] = None

    def _record_diff(self, ledger):
        planned = ledger["planned_percent"]
        actual = ledger["actual_percent"]
        if ledger["requests"] == 0 or abs(planned - actual) < 1e-6:
            return
        if ledger["batches"] < ledger["dwell"]:
            attribution = DIFF_TIME_ALIGNMENT
        else:
            attribution = DIFF_BATCH_ATTRIBUTION
        self.state["diffs"].append(
            {
                "stage_id": ledger["stage_id"],
                "planned_percent": planned,
                "actual_percent": actual,
                "attribution": attribution,
                "batches": ledger["batches"],
                "dwell": ledger["dwell"],
            }
        )


def simulate(declaration, ticks):
    """Run the whole tick sequence in memory; used as reference truth."""
    kernel = RolloutKernel(declaration)
    kernel.load_or_init()
    for entry in ticks:
        kernel.process_tick(entry)
    kernel.finish()
    return kernel.export_view()
