#include "gauge_review/core.hpp"

#include <cmath>
#include <cstdio>
#include <fstream>
#include <iostream>
#include <string>

namespace {

int failures = 0;

void check(bool condition, const std::string& message) {
    if (!condition) {
        std::cerr << "FAIL: " << message << "\n";
        ++failures;
    }
}

void test_median_and_quantile() {
    check(std::abs(gauge_review::median_value({3.0, 1.0, 2.0}) - 2.0) < 1e-12,
          "median odd");
    check(std::abs(gauge_review::median_value({4.0, 1.0, 3.0, 2.0}) - 2.5) < 1e-12,
          "median even");
    check(std::abs(gauge_review::normal_quantile(0.975) - 1.95996398454) < 1e-6,
          "normal quantile");
}

void test_small_review() {
    const std::string path = "/tmp/gauge_review_unit_ledger.csv";
    {
        std::ofstream output(path);
        output << "batch_id,gauge_id,operator_id,part_id,replicate_id,value,timestamp,anomaly_flag\n";
        for (int op = 1; op <= 3; ++op) {
            for (int part = 1; part <= 3; ++part) {
                for (int rep = 1; rep <= 3; ++rep) {
                    const double value = 10.0 * part + 0.1 * op + 0.01 * rep;
                    output << "B1,G1,O" << op << ",P" << part << "," << rep << ","
                           << value << ",t,0\n";
                }
            }
        }
    }
    std::string error;
    gauge_review::Config config;
    gauge_review::ReviewReport report =
        gauge_review::review_ledger(path, {}, config, error);
    std::remove(path.c_str());
    check(error.empty(), "small review has no error");
    check(report.batches.size() == 1, "one batch parsed");
    check(!report.batches.empty() && report.batches[0].eligible, "batch eligible");
    check(!report.batches.empty() && std::isfinite(report.batches[0].combined_metric),
          "metric finite");
    check(!report.batches.empty() && report.batches[0].ci95_low <=
                                         report.batches[0].ci95_high,
          "interval ordered");
}

void test_boundary() {
    const std::string path = "/tmp/gauge_review_unit_boundary.csv";
    {
        std::ofstream output(path);
        output << "batch_id,gauge_id,operator_id,part_id,replicate_id,value,timestamp,anomaly_flag\n";
        output << "B1,G1,O1,P1,1,10,t,0\n";
        output << "B1,G1,O1,P1,2,10,t,0\n";
        output << "B1,G1,O1,P2,1,20,t,0\n";
        output << "B1,G1,O1,P2,2,20,t,0\n";
    }
    std::string error;
    gauge_review::ReviewReport report =
        gauge_review::review_ledger(path, {}, gauge_review::Config{}, error);
    std::remove(path.c_str());
    check(error.empty(), "boundary review has no error");
    check(!report.batches.empty() && report.batches[0].decision == "not_evaluated",
          "single operator is not evaluated");
    check(report.boundary_list.size() == 1, "single boundary entry listed");
}

}  // namespace

int main() {
    test_median_and_quantile();
    test_small_review();
    test_boundary();
    if (failures != 0) {
        std::cerr << failures << " test(s) failed\n";
        return 1;
    }
    std::cout << "gauge_tests: all tests passed\n";
    return 0;
}
