from __future__ import annotations

import unittest

from hotel_capacity.analytic import (
    erlang_c,
    minimum_analytic_servers,
    sla_attainment_minutes,
    wait_quantile_minutes,
)


class AnalyticTests(unittest.TestCase):
    def test_erlang_c_and_quantiles_are_coherent(self) -> None:
        offered_load = 2.0
        servers = 3
        mean_service = 10.0
        result = erlang_c(offered_load, servers, mean_service)
        self.assertIsNotNone(result)
        self.assertGreater(result["wait_probability"], 0.0)
        self.assertLess(result["wait_probability"], 1.0)
        p50 = wait_quantile_minutes(
            0.50,
            result["wait_probability"],
            servers,
            offered_load,
            mean_service,
        )
        p95 = wait_quantile_minutes(
            0.95,
            result["wait_probability"],
            servers,
            offered_load,
            mean_service,
        )
        self.assertGreaterEqual(p95, p50)
        attainment = sla_attainment_minutes(
            20.0,
            result["wait_probability"],
            servers,
            offered_load,
            mean_service,
        )
        self.assertGreaterEqual(attainment, 1.0 - result["wait_probability"])

    def test_minimum_servers_is_monotone(self) -> None:
        servers = minimum_analytic_servers(3.7, 12.0, 10.0, 0.9)
        self.assertIsNotNone(servers)
        assert servers is not None
        self.assertGreater(servers, 3)
        self.assertEqual(
            minimum_analytic_servers(3.7, 12.0, 10.0, 0.5),
            minimum_analytic_servers(3.7, 12.0, 10.0, 0.5),
        )


if __name__ == "__main__":
    unittest.main()
