"""验收测试：固定种子复现、状态机/栅栏裁决、SQLite 版本化、独立审计与 CLI。

运行（项目根目录）：
    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from bike_fence.audit import run_audit  # noqa: E402
from bike_fence.cli import main as cli_main  # noqa: E402
from bike_fence.generator import COVERAGE_TAGS, generate_stream  # noqa: E402
from bike_fence.engine import run_engine  # noqa: E402
from bike_fence.report import acceptance_checks  # noqa: E402
from bike_fence.storage import Storage  # noqa: E402

DEFAULT_SEED = 20261202


class PipelineTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmpdir = Path(self.tmp.name)
        self.bundle = generate_stream(DEFAULT_SEED)
        self.result = run_engine(self.bundle)
        self.db_path = self.tmpdir / "bike_fence.db"
        self.storage = Storage(self.db_path)
        self.storage.init_schema()
        self.storage.persist(self.bundle, self.result)
        self.audit = run_audit(self.bundle, self.storage)
        self.checks = acceptance_checks(self.bundle, self.result, self.audit)
        self.anchors = self.bundle.meta["anchors"]

    def tearDown(self) -> None:
        self.storage.close()
        self.tmp.cleanup()


class TestGenerationReproducibility(unittest.TestCase):
    def test_same_seed_produces_identical_stream(self) -> None:
        first = generate_stream(42)
        second = generate_stream(42)
        self.assertEqual(first.to_json(), second.to_json())
        self.assertEqual(
            [(e.seq, e.time, e.etype, e.site_id, e.terminal_id)
             for e in first.events],
            [(e.seq, e.time, e.etype, e.site_id, e.terminal_id)
             for e in second.events],
        )

    def test_different_seed_changes_sample(self) -> None:
        self.assertNotEqual(
            generate_stream(1).to_json(), generate_stream(2).to_json()
        )

    def test_all_required_scenarios_covered(self) -> None:
        bundle = generate_stream(DEFAULT_SEED)
        used = set(bundle.meta["used_tags"])
        missing = [tag for tag in COVERAGE_TAGS if tag not in used]
        self.assertEqual(missing, [])
        seqs = [e.seq for e in bundle.events]
        self.assertEqual(seqs, list(range(1, len(seqs) + 1)))
        self.assertTrue(all(e.time >= 0 for e in bundle.events))

    def test_json_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "stream.json"
            bundle = generate_stream(7)
            bundle.write_json(str(path))
            loaded = type(bundle).read_json(str(path))
            self.assertEqual(loaded.to_json(), bundle.to_json())


class TestEngineAndAudit(PipelineTestBase):
    def test_independent_audit_clean(self) -> None:
        self.assertTrue(self.audit.ok, msg=self.audit.findings)
        self.assertEqual(self.audit.findings, [])
        self.assertEqual(self.audit.summary["audit_status"], "PASS")
        self.assertTrue(all(c["source"] == "OK" for c in self.audit.request_checks))
        self.assertTrue(all(c["passed"] for c in self.checks))

    def test_narrative_old_owner_stale_write_rejected_and_count_held(self) -> None:
        anchor_seq = self.anchors["s02_new_anchor_write"]
        stale_seq = self.anchors["s02_stale_write"]
        adj = self.result.adjudication_by_seq()

        anchor = adj[anchor_seq]
        stale = adj[stale_seq]
        anchor_event = next(e for e in self.bundle.events if e.seq == anchor_seq)
        anchor_count = int(anchor_event.payload["bike_count"])

        self.assertEqual(anchor["verdict"], "ALLOW")
        self.assertEqual(anchor["carried_token"], anchor["current_token"])
        self.assertEqual(anchor_count, 12)

        self.assertEqual(stale["verdict"], "REJECT")
        self.assertEqual(stale["reason_code"], "STALE_TOKEN")
        self.assertEqual(stale["writer_terminal"], "T02-OLD")
        self.assertEqual(stale["carried_token"], 2)
        self.assertEqual(stale["current_owner"], "T02-NEW")
        self.assertEqual(stale["current_token"], 4)
        self.assertEqual(stale["count_before"], anchor_count)
        self.assertEqual(stale["count_after"], anchor_count)
        self.assertIn("栅栏比较", "\n".join(stale["basis_chain"]))
        self.assertTrue(any("BARRIER=3" in step for step in stale["basis_chain"]))

        history = self.storage.vehicle_history("S02")
        stale_history = next(h for h in history if h["request_seq"] == stale_seq)
        self.assertEqual(stale_history["verdict"], "REJECT")
        self.assertEqual(stale_history["count_after"], 12)
        self.assertEqual(self.storage.query(
            "SELECT bike_count FROM vehicle_state WHERE site_id='S02'")[0]["bike_count"],
            self.result.site_counts["S02"],
        )

    def test_first_crossing_request_allowed(self) -> None:
        cross_seq = self.anchors["s02_first_crossing"]
        cross = self.result.adjudication_by_seq()[cross_seq]
        self.assertEqual(cross["writer_terminal"], "T02-OLD")
        self.assertEqual(cross["verdict"], "ALLOW")
        self.assertGreaterEqual(cross["carried_token"], cross["current_token"])
        self.assertEqual(cross["carried_token"], cross["current_token"], 6)
        rejected_before = [
            a["request_seq"] for a in self.result.adjudications
            if a["writer_terminal"] == "T02-OLD"
            and a["request_seq"] < cross_seq and a["verdict"] == "REJECT"
        ]
        self.assertEqual(rejected_before, [22, 23, 24])

    def test_every_verdict_follows_fence_rule(self) -> None:
        for adj_row in self.result.adjudications:
            carried = adj_row["carried_token"]
            current = adj_row["current_token"]
            if current is None:
                self.assertEqual(adj_row["verdict"], "REJECT",
                                 msg=f"seq {adj_row['request_seq']} 无主应拒绝")
                self.assertEqual(adj_row["reason_code"], "NO_OWNER")
            elif carried is not None and carried >= current:
                self.assertEqual(adj_row["verdict"], "ALLOW",
                                 msg=f"seq {adj_row['request_seq']} 应放行")
            else:
                self.assertEqual(adj_row["verdict"], "REJECT")
                self.assertEqual(adj_row["reason_code"], "STALE_TOKEN")

    def test_token_monotonicity_and_barrier_invariant(self) -> None:
        for site_id in self.bundle.site_ids():
            tokens = [row["token"] for row in self.result.issuance_for_site(site_id)]
            self.assertEqual(tokens, sorted(tokens))
            self.assertTrue(all(left < right for left, right in zip(tokens, tokens[1:])))

        for chain in self.audit.terminal_chains:
            seq_tokens = chain["token_sequence"]
            self.assertTrue(
                all(left < right for left, right in zip(seq_tokens, seq_tokens[1:])),
                msg=f"终端 {chain['terminal_id']} 令牌非严格递增",
            )
            self.assertTrue(chain["strict_increase"])

        for handover in self.result.handovers:
            self.assertEqual(
                handover["barrier_token"], handover["max_issued_before"] + 1,
                msg=f"{handover['site_id']} v{handover['version']} BARRIER 不变量",
            )
            self.assertGreater(handover["to_token"], handover["from_token"])

    def test_renewal_chain_same_terminal(self) -> None:
        chain = self.result.tokens_for_terminal("T05-P")
        self.assertEqual(chain, [1, 2, 3, 4])
        q_chain = self.result.tokens_for_terminal("T05-Q")
        self.assertEqual(q_chain, [6, 7])
        old_s02 = self.result.tokens_for_terminal("T02-OLD")
        self.assertEqual(old_s02, [1, 2, 6])

    def test_versioned_ownership_history(self) -> None:
        versions = self.storage.ownership_versions("S02")
        self.assertEqual([v["version"] for v in versions], [1, 2, 3])
        self.assertEqual([v["terminal_id"] for v in versions],
                         ["T02-OLD", "T02-NEW", "T02-OLD"])
        self.assertEqual(versions[0]["superseded_at"], 8)
        self.assertEqual(versions[1]["superseded_at"], 18)
        # 引擎按“授予/续约时刻 + ttl”把到期定时器推进到生命周期终点：
        # v3 于 t19 授予、ttl=6，故 t25 到期关闭（晚于最后一条输入事件 t22）。
        self.assertEqual(versions[2]["superseded_at"], 25)
        expire_trace = [
            t for t in self.storage.trace("S02", "T02-OLD")
            if t["transition"] == "EXPIRE" and t["time"] == 25
        ]
        self.assertEqual(len(expire_trace), 1)

        self.assertEqual(self.storage.ownership_at("S02", 1)["terminal_id"], "T02-OLD")
        self.assertEqual(self.storage.ownership_at("S02", 7)["terminal_id"], "T02-OLD")
        # 到期时刻 t8 先于同刻事件处理，t8 当下旧版本已关闭、新主 t10 才授予。
        self.assertEqual(self.storage.ownership_at("S02", 9), None)
        self.assertEqual(self.storage.ownership_at("S02", 8), None)
        self.assertEqual(self.storage.ownership_at("S02", 12)["terminal_id"], "T02-NEW")
        self.assertEqual(self.storage.ownership_at("S02", 12)["version"], 2)
        self.assertEqual(self.storage.ownership_at("S02", 19)["terminal_id"], "T02-OLD")
        self.assertEqual(self.storage.ownership_at("S02", 24)["terminal_id"], "T02-OLD")
        self.assertEqual(self.storage.ownership_at("S02", 25), None)

        current = self.storage.current_ownership("S02")[0]
        self.assertEqual(current["version"], 3)
        self.assertEqual(current["terminal_id"], "T02-OLD")

        rejected = self.storage.rejected("S02")
        stale_rows = [r for r in rejected if r["request_seq"] == 22]
        self.assertEqual(len(stale_rows), 1)
        self.assertEqual(stale_rows[0]["old_owner_terminal"], "T02-OLD")
        self.assertEqual(stale_rows[0]["carried_token"], 2)
        self.assertEqual(stale_rows[0]["current_token"], 4)

    def test_handover_inflight_disposition_persisted(self) -> None:
        handovers = self.storage.handovers("S02")
        first = next(h for h in handovers if h["version"] == 2)
        blocked = json.loads(first["inflight_blocked"])
        effective = json.loads(first["effective_after"])
        self.assertEqual([b["request_seq"] for b in blocked], [22])
        self.assertEqual(blocked[0]["verdict"], "REJECT")
        self.assertEqual([e["request_seq"] for e in effective], [21])
        self.assertEqual(effective[0]["carried_token"], 4)

    def test_trace_grant_uses_real_prior_state(self) -> None:
        def grant_row(site_id: str, seq: int) -> dict:
            rows = [
                t for t in self.storage.trace(site_id)
                if t["event_seq"] == seq and t["transition"] == "GRANT"
            ]
            self.assertEqual(len(rows), 1, msg=f"{site_id} seq{seq} GRANT 轨迹唯一")
            return rows[0]

        self.assertEqual(grant_row("S02", 16)["from_state"], "IDLE")
        self.assertEqual(grant_row("S02", 20)["from_state"], "IDLE")
        self.assertEqual(grant_row("S02", 25)["from_state"], "EXPIRED")
        self.assertEqual(grant_row("S02", 25)["to_state"], "ACTIVE")
        self.assertEqual(grant_row("S03", 41)["from_state"], "EXPIRED")
        self.assertEqual(grant_row("S04", 46)["from_state"], "EXPIRED")
        self.assertEqual(grant_row("S04", 47)["from_state"], "IDLE")
        self.assertEqual(grant_row("S05", 58)["from_state"], "RELEASED")

    def test_config_updates_fenced_and_applied(self) -> None:
        configs = {
            (row["site_id"], row["config_key"]): json.loads(row["config_value"])
            for row in self.storage.query("SELECT * FROM site_config")
        }
        self.assertEqual(configs[("S03", "max_bikes")], 40)
        self.assertEqual(configs[("S04", "station_label")], "西站")
        self.assertEqual(configs[("S05", "night_service")], True)
        rejected_config_seqs = [
            a["request_seq"] for a in self.result.adjudications
            if a["request_kind"] == "CONFIG_UPDATE" and a["verdict"] == "REJECT"
        ]
        self.assertIn(24, rejected_config_seqs)
        self.assertIn(35, rejected_config_seqs)

    def test_audit_detects_tampered_verdict_with_source(self) -> None:
        self.storage.conn.execute(
            "UPDATE adjudication SET verdict='ALLOW', reason_code='FENCE_OK' "
            "WHERE request_seq=22"
        )
        self.storage.conn.commit()
        tampered_audit = run_audit(self.bundle, self.storage)
        self.assertFalse(tampered_audit.ok)
        seq_findings = [
            f for f in tampered_audit.findings
            if str(f["ref_key"]) == "22" and f["scope"] == "adjudication"
        ]
        self.assertTrue(seq_findings)
        self.assertEqual(seq_findings[0]["source"], "FENCE_ADJUDICATION")

    def test_audit_detects_tampered_token_ledger(self) -> None:
        self.storage.conn.execute(
            "UPDATE token_ledger SET token=99 WHERE site_id='S02' AND ledger_order=2"
        )
        self.storage.conn.commit()
        tampered_audit = run_audit(self.bundle, self.storage)
        self.assertFalse(tampered_audit.ok)
        token_findings = [
            f for f in tampered_audit.findings if f["source"] == "TOKEN_ISSUANCE"
        ]
        self.assertTrue(token_findings)


class TestCliEndToEnd(unittest.TestCase):
    def test_run_replay_query_generate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmpdir = Path(tmp)
            db = tmpdir / "nested" / "bike_fence.db"
            report_dir = tmpdir / "reports"
            stream = tmpdir / "stream.json"

            rc = cli_main([
                "run", "--seed", "42",
                "--db", str(db),
                "--report-dir", str(report_dir),
                "--stream", str(stream),
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(db.exists())
            self.assertTrue(stream.exists())
            self.assertTrue((report_dir / "dispatch_report.md").exists())
            self.assertTrue((report_dir / "audit_report.md").exists())

            bundle = ScenarioBundle_read(str(stream))
            self.assertEqual(bundle.seed, 42)

            replay_db = tmpdir / "replay.db"
            replay_report = tmpdir / "replay-reports"
            rc_replay = cli_main([
                "replay", "--stream", str(stream),
                "--db", str(replay_db),
                "--report-dir", str(replay_report),
            ])
            self.assertEqual(rc_replay, 0)
            self.assertTrue((replay_report / "audit_report.md").exists())

            rc_query = cli_main([
                "query", "--db", str(db), "--site", "S02",
                "--section", "rejected",
            ])
            self.assertEqual(rc_query, 0)
            rc_audit_query = cli_main([
                "query", "--db", str(db), "--section", "audit",
            ])
            self.assertEqual(rc_audit_query, 0)

            generated = tmpdir / "gen.json"
            rc_gen = cli_main([
                "generate", "--seed", "7", "--out", str(generated),
            ])
            self.assertEqual(rc_gen, 0)
            self.assertTrue(generated.exists())


def ScenarioBundle_read(path: str):
    from bike_fence.model import ScenarioBundle
    return ScenarioBundle.read_json(path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
