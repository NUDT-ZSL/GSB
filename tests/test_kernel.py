import hashlib
import tempfile
import unittest
from pathlib import Path

from molekernel.generator import generate_workspace
from molekernel.injection import (
    copy_workspace,
    inject_budget_override,
    inject_hash_mismatch,
    inject_shape_mismatch,
)
from molekernel.jsonio import dumps_canonical, read_json
from molekernel.models import (
    E_META,
    E_REF,
    HASH_MISMATCH,
    ROUTE_DIRECT,
    ROUTE_FALLBACK,
    ROUTE_UNSERVICEABLE,
    ROUTE_WAIT,
    SHAPE_MISMATCH,
)
from molekernel.pipeline import run_pipeline
from molekernel.records import ROUTES_FILE, RecordStore
from molekernel.residency import (
    LoadSession,
    lineage_order,
    plan_residency,
)
from molekernel.validation import validate_workspace


SEED = 20261206


class KernelTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.workspace = self.root / "workspace"
        generate_workspace(self.workspace, seed=SEED)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_deterministic_byte_identical_generation(self) -> None:
        other = self.root / "workspace_again"
        generate_workspace(other, seed=SEED)

        def fingerprints(root: Path) -> dict[str, str]:
            return {
                str(path.relative_to(root)): hashlib.sha256(
                    path.read_bytes()
                ).hexdigest()
                for path in sorted(root.rglob("*"))
                if path.is_file()
            }

        self.assertEqual(
            fingerprints(self.workspace), fingerprints(other)
        )

    def test_ground_truth_hashes_match_actual_shards(self) -> None:
        truth = read_json(self.workspace / "ground_truth.json")
        for version, shards in truth["shards"].items():
            for index, expected in shards.items():
                path = self.workspace / expected["file"]
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                self.assertEqual(digest, expected["sha256"])
                self.assertEqual(path.stat().st_size, expected["byte_count"])
        report = validate_workspace(self.workspace)
        self.assertEqual(report["corrupt_shards"], [])
        self.assertEqual(
            sorted(report["loadable_versions"]),
            sorted(truth["lineage"]),
        )

    def test_lineage_order_newest_first(self) -> None:
        report = validate_workspace(self.workspace)
        order = lineage_order(report["lineage"])
        self.assertEqual(order[0], "2.1.0")
        self.assertEqual(order[-1], "1.0.0")

    def test_hash_injection_rejects_version_and_routes_fallback(self) -> None:
        injected = copy_workspace(self.workspace, self.root / "hash_fault")
        inject_hash_mismatch(injected, "2.1.0", 1)
        report = validate_workspace(injected)
        self.assertIn("2.1.0", report["unloadable_versions"])
        corrupt = report["corrupt_shards"][0]
        self.assertEqual(corrupt["mismatch_type"], HASH_MISMATCH)
        self.assertEqual(corrupt["version"], "2.1.0")
        self.assertNotEqual(corrupt["declared"], corrupt["observed"])

        result = run_pipeline(injected, self.root / "records_hash")
        fallback = result["routing"]["fallback_decisions"]
        self.assertTrue(fallback)
        decision = next(
            item for item in fallback if item["rejected_version"] == "2.1.0"
        )
        self.assertEqual(decision["selected_version"], "2.0.0")
        self.assertEqual(decision["chain"][0], "2.0.0")
        for route in result["routing"]["routes"]:
            if route["declared_version"] == "2.1.0":
                self.assertEqual(route["route_basis"], ROUTE_FALLBACK)
                self.assertEqual(route["selected_version"], "2.0.0")

    def test_shape_injection_rejects_with_observed_and_declared(self) -> None:
        injected = copy_workspace(self.workspace, self.root / "shape_fault")
        inject_shape_mismatch(injected, "2.0.0", 0)
        report = validate_workspace(injected)
        self.assertIn("2.0.0", report["unloadable_versions"])
        corrupt = next(
            item
            for item in report["corrupt_shards"]
            if item["mismatch_type"] == SHAPE_MISMATCH
        )
        self.assertEqual(corrupt["version"], "2.0.0")
        self.assertIn("config_shape", corrupt["declared"])
        self.assertIn("shard_shape", corrupt["observed"])

        result = run_pipeline(injected, self.root / "records_shape")
        selected = {
            route["declared_version"]: route["selected_version"]
            for route in result["routing"]["routes"]
        }
        self.assertEqual(selected["2.0.0"], "1.4.0")
        # 新版本 2.1.0 默认未就绪，沿链跳过损坏的 2.0.0，继续回到 1.4.0。
        self.assertEqual(selected["2.1.0"], "1.4.0")

    def test_budget_injection_marks_non_resident(self) -> None:
        report = validate_workspace(self.workspace)
        newest = "2.1.0"
        required = report["version_sizes_bytes"][newest]
        # 预算恰好小于最新版本所需，使其不可驻留；新版本默认未就绪，
        # 回退行为在独立用例中用运行时失败注入验证。
        injected = copy_workspace(self.workspace, self.root / "budget_fault")
        inject_budget_override(injected, required - 1)
        result = run_pipeline(injected, self.root / "records_budget")
        non_resident = result["residency_plan"]["non_resident_versions"]
        self.assertTrue(
            any(item["version"] == newest for item in non_resident)
        )
        self.assertNotIn(newest, result["summary"]["resident_versions"])

    def test_budget_exclusion_falls_back_to_resident_parent(self) -> None:
        report = validate_workspace(self.workspace)
        sizes = report["version_sizes_bytes"]
        # 仅保留 1.4.0 与其后（更旧）版本所需空间，1.4.0 超预算不可驻留，
        # 其父版本 1.0.0 仍在驻留集合中，可作为真实回退目标。
        budget = sizes["1.4.0"] + sizes["1.0.0"] - 1
        result = run_pipeline(
            self.workspace,
            self.root / "records_budget_fallback",
            budget_bytes=budget,
        )
        non_resident = {
            item["version"]
            for item in result["residency_plan"]["non_resident_versions"]
        }
        self.assertIn("1.4.0", non_resident)
        self.assertIn("1.0.0", result["summary"]["resident_versions"])
        fallback = [
            route
            for route in result["routing"]["routes"]
            if route["declared_version"] == "1.4.0"
        ]
        self.assertTrue(
            all(
                route["route_basis"] == ROUTE_FALLBACK
                and route["selected_version"] == "1.0.0"
                for route in fallback
            )
        )

    def test_runtime_load_failure_releases_capacity_and_reroutes(self) -> None:
        result = run_pipeline(
            self.workspace,
            self.root / "records_runtime_failure",
            failure_predicate=lambda version: version == "2.0.0",
        )
        snapshot = result["load_simulation"]
        self.assertIn("2.0.0", snapshot["failed_versions"])
        self.assertNotIn("2.0.0", snapshot["resident_versions"])
        fallback = [
            route
            for route in result["routing"]["routes"]
            if route["declared_version"] == "2.0.0"
        ]
        self.assertTrue(
            all(
                route["route_basis"] == ROUTE_FALLBACK
                and route["selected_version"] == "1.4.0"
                for route in fallback
            )
        )

    def test_route_table_matches_resident_set(self) -> None:
        result = run_pipeline(self.workspace, self.root / "records_plain")
        residents = set(result["summary"]["resident_versions"])
        for route in result["routing"]["routes"]:
            if route["route_basis"] in {ROUTE_DIRECT, ROUTE_FALLBACK}:
                self.assertIn(route["selected_version"], residents)
            else:
                self.assertNotIn(route["selected_version"], residents)

    def test_released_capacity_is_reused_by_later_version(self) -> None:
        # 构造紧凑预算：A 装入后失败释放，B 必须复用同一余量才能装入。
        sizes = {"new": 100, "old": 100}
        lineage = {"new": "old", "old": None}
        plan = plan_residency(
            loadable_versions=["new", "old"],
            version_sizes=sizes,
            lineage=lineage,
            budget_bytes=100,
        )
        session = LoadSession(plan, sizes, lambda version: version == "new")
        for item in plan["load_order"]:
            session.load(item["version"])
        snapshot = session.snapshot()
        self.assertEqual(snapshot["resident_versions"], ["old"])
        self.assertEqual(snapshot["used_bytes"], 100)
        self.assertIn("new", snapshot["failed_versions"])

    def test_metadata_and_reference_error_codes(self) -> None:
        # E_META：配置声明分片数与实际不符。
        broken_meta = copy_workspace(self.workspace, self.root / "meta_fault")
        config_path = broken_meta / "artifacts" / "1.4.0" / "config.json"
        config = read_json(config_path)
        config["declared_shard_count"] = config["declared_shard_count"] + 1
        config_path.write_text(dumps_canonical(config))

        # E_REF：父版本指向不存在版本。
        manifest_path = broken_meta / "artifacts" / "2.0.0" / "manifest.json"
        manifest = read_json(manifest_path)
        manifest["parent_version"] = "9.9.9"
        manifest_path.write_text(dumps_canonical(manifest))

        report = validate_workspace(broken_meta)
        codes = {(item["version"], item["code"]) for item in report["rejected"]}
        self.assertIn(("1.4.0", E_META), codes)
        self.assertIn(("2.0.0", E_REF), codes)
        # 异常版本不影响其余版本继续解析。
        self.assertIn("1.0.0", report["loadable_versions"])

    def test_unserviceable_when_lineage_has_no_available_ancestor(self) -> None:
        injected = copy_workspace(self.workspace, self.root / "unservable")
        # 根版本与当前版本都损坏，链上没有可用制品。
        inject_hash_mismatch(injected, "1.0.0", 0)
        inject_hash_mismatch(injected, "1.4.0", 0)
        result = run_pipeline(injected, self.root / "records_unservable")
        affected = {
            item["request_id"] for item in result["routing"]["unserviceable"]
        }
        self.assertTrue(affected)
        route = next(
            route
            for route in result["routing"]["routes"]
            if route["request_id"] in affected
        )
        self.assertEqual(route["route_basis"], ROUTE_UNSERVICEABLE)
        self.assertNotEqual(route["selected_version"], "1.0.0")

    def test_records_survive_truncated_final_line(self) -> None:
        records_dir = self.root / "records_crash"
        run_pipeline(self.workspace, records_dir)
        route_file = records_dir / ROUTES_FILE
        with route_file.open("a", encoding="utf-8") as handle:
            handle.write('{"seq": 999, "request_id": "BROKEN")')
        store = RecordStore(records_dir)
        routes = store.read_routes()
        self.assertTrue(routes)
        self.assertNotIn("BROKEN", {item.get("request_id") for item in routes})
        queried = store.query(request_id=routes[0]["request_id"])
        self.assertEqual(len(queried), 1)
        by_version = store.query(version="2.1.0")
        self.assertTrue(by_version)

    def test_wait_when_only_not_ready_and_no_available_ancestor(self) -> None:
        from molekernel.router import route_requests

        lineage = {"root": None}
        requests = [
            {
                "request_id": "REQ-WAIT",
                "molecule_batch_id": "BATCH-WAIT",
                "declared_version": "root",
            }
        ]
        result = route_requests(
            requests=requests,
            lineage=lineage,
            unloadable_versions=[],
            readiness={"root": False},
            resident_versions=["root"],
        )
        route = result["routes"][0]
        self.assertEqual(route["route_basis"], ROUTE_WAIT)
        self.assertEqual(route["selected_version"], "WAIT")
        self.assertEqual(len(result["waiting"]), 1)


if __name__ == "__main__":
    unittest.main()
