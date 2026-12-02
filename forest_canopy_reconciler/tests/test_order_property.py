import copy
import json
import random
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from canopy_kernel.comparison import conflict_signature, field_matrix
from canopy_kernel.kernel import ReconciliationEngine
from canopy_kernel.parser import parse_log_text


class OrderIndependencePropertyTests(unittest.TestCase):
    def test_randomized_logs_are_order_independent(self):
        rng = random.Random(20261203)
        fields = ("dbh_cm", "crown_width_m", "health_grade")
        values = {
            "dbh_cm": (10.0, 12.5, 18.2, 25.0),
            "crown_width_m": (3.1, 4.8, 6.2),
            "health_grade": ("A", "B", "C"),
        }

        for case in range(60):
            raw_entries = []
            clocks = {}
            entry_number = 0
            for plot_id, species_id in (("P1", "S1"), ("P2", "S2"), ("P3", "S3")):
                for _ in range(rng.randint(1, 8)):
                    entry_number += 1
                    site_id = rng.choice(("A", "B", "C"))
                    clock_key = (plot_id, species_id, site_id)
                    clocks[clock_key] = clocks.get(clock_key, 0) + 1
                    version_vector = {site: rng.randint(0, 3) for site in ("A", "B", "C")}
                    changes = {
                        field_name: rng.choice(values[field_name])
                        for field_name in rng.sample(fields, rng.randint(1, 3))
                    }
                    raw_entries.append(
                        {
                            "entry_id": f"PROP-{case}-{entry_number}",
                            "site_id": site_id,
                            "plot_id": plot_id,
                            "species_id": species_id,
                            "logical_time": clocks[clock_key],
                            "version_vector": version_vector,
                            "changes": changes,
                        }
                    )
            if raw_entries and rng.random() < 0.6:
                raw_entries.append(copy.deepcopy(rng.choice(raw_entries)))

            parsed = parse_log_text(json.dumps({"entries": raw_entries}, ensure_ascii=False))
            matrices = {}
            signatures = {}
            for order in ("input", "reverse", "shuffle"):
                ordered = copy.deepcopy(parsed)
                if order == "reverse":
                    ordered.reverse()
                elif order == "shuffle":
                    random.Random(case).shuffle(ordered)
                result = ReconciliationEngine().replay(ordered)
                matrices[order] = field_matrix(result)
                signatures[order] = conflict_signature(result)

            self.assertEqual(matrices["input"], matrices["reverse"], msg=f"case {case} reverse")
            self.assertEqual(matrices["input"], matrices["shuffle"], msg=f"case {case} shuffle")
            self.assertEqual(signatures["input"], signatures["reverse"], msg=f"case {case} reverse conflicts")
            self.assertEqual(signatures["input"], signatures["shuffle"], msg=f"case {case} shuffle conflicts")


if __name__ == "__main__":
    unittest.main()
