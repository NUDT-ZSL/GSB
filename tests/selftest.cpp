#include "gsb/network.hpp"

#include <cmath>
#include <cstdlib>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

using gsb::network::BuildOptions;
using gsb::network::EdgeInput;
using gsb::network::NetworkKernel;
using gsb::network::PointInput;
using gsb::network::PointReason;
using gsb::network::Result;

void require(bool condition, const std::string& message) {
    if (!condition) {
        throw std::runtime_error(message);
    }
}

Result build_fixture(BuildOptions options = {}) {
    NetworkKernel kernel;
    std::vector<PointInput> points = {
        {"A", 0, "控制点", true},   {"B", 10, "控制点", true},
        {"C", 20, "检查点", true},  {"D", 30, "控制点", true},
        {"E", 40, "控制点", true},  {"F", 50, "控制点", true},
        {"G", 60, "控制点", true},
    };
    kernel.add_points(points);
    std::vector<EdgeInput> edges = {
        {"A", "B", "0", 10, 2.0, false},
        {"B", "A", "0", -10, 2.0, false},
        {"B", "C", "0", 10, 1.0, false},
        {"C", "C", "0", 0, 1.0, false},
        {"D", "E", "1", 10, 1.0, true},
        {"G", "G", "0", 0, 1.0, false},
    };
    kernel.add_edges(edges);
    return kernel.build(options);
}

void test_normal_equations_and_special_points() {
    Result result = build_fixture();
    require(result.bands().size() == 2, "two bands expected");
    require(result.stats().accepted_edges == 2, "deduplicated edge count");
    require(result.stats().duplicate_edge_records == 1,
            "one duplicate record expected");
    require(result.stats().self_loop_edges == 2, "two self-loop records");
    require(result.stats().voided_edge_records == 1, "one voided edge");

    const auto& points = result.points();
    for (std::size_t point = 0; point < points.size(); ++point) {
        for (std::size_t band = 0; band < result.bands().size(); ++band) {
            const auto& account = result.account(point, band);
            require(std::abs(account.correction) < 1e-14,
                    "consistent observations must have zero correction");
        }
    }

    const auto find = [&](const std::string& id) -> const auto& {
        for (const auto& point : points) {
            if (point.id == id) {
                return point;
            }
        }
        throw std::runtime_error("point missing: " + id);
    };
    require(find("F").reason == PointReason::isolated, "F must be isolated");
    require(find("G").reason == PointReason::self_loop_only,
            "G must be self-loop only");
    require(find("D").reason == PointReason::all_edges_void,
            "D must be all-void");
    require(find("E").reason == PointReason::all_edges_void,
            "E must be all-void");
    require(!find("F").accepted && !find("G").accepted &&
                !find("D").accepted && !find("E").accepted,
            "special points are untrusted");

    const auto& offsets = result.row_offsets();
    for (std::size_t row = 0; row + 1 < offsets.size(); ++row) {
        require(offsets[row] <= offsets[row + 1],
                "row offsets must be monotone");
        const std::size_t stride = result.bands().size() + 1;
        for (std::size_t band = 0; band < result.bands().size(); ++band) {
            const auto begin = result.band_offsets()[row * stride + band];
            const auto end = result.band_offsets()[row * stride + band + 1];
            require(begin >= offsets[row] && end <= offsets[row + 1] &&
                        begin <= end,
                    "band interval must lie inside its row segment");
        }
    }
}

void test_long_chain_terminal_edges() {
    NetworkKernel kernel;
    std::vector<PointInput> points;
    std::vector<EdgeInput> edges;
    for (int index = 0; index < 20; ++index) {
        points.push_back({"L" + std::to_string(index),
                          static_cast<std::int64_t>(index * 10), "控制点", true});
    }
    for (int index = 0; index + 1 < 20; ++index) {
        edges.push_back({"L" + std::to_string(index),
                         "L" + std::to_string(index + 1), "0", 10, 1.0, false});
    }
    kernel.add_points(points);
    kernel.add_edges(edges);
    BuildOptions options;
    options.long_chain_threshold = 10;
    Result result = kernel.build(options);
    int terminal_edges = 0;
    for (const auto& edge : result.retest_edges()) {
        if ((edge.reasons & gsb::network::edge_long_chain_end) != 0) {
            ++terminal_edges;
        }
    }
    require(terminal_edges == 2, "a long path has two terminal edges");
}

void test_cross_order_determinism() {
    Result first = build_fixture();

    NetworkKernel kernel;
    std::vector<PointInput> points = {
        {"G", 60, "控制点", true},  {"C", 20, "检查点", true},
        {"A", 0, "控制点", true},   {"F", 50, "控制点", true},
        {"E", 40, "控制点", true},  {"B", 10, "控制点", true},
        {"D", 30, "控制点", true},
    };
    std::vector<EdgeInput> edges = {
        {"G", "G", "0", 0, 1.0, false},
        {"D", "E", "1", 10, 1.0, true},
        {"C", "C", "0", 0, 1.0, false},
        {"B", "C", "0", 10, 1.0, false},
        {"B", "A", "0", -10, 2.0, false},
        {"A", "B", "0", 10, 2.0, false},
    };
    for (const auto& point : points) {
        kernel.add_point(point);
    }
    for (const auto& edge : edges) {
        kernel.add_edge(edge);
    }
    Result second = kernel.build();

    require(first.points().size() == second.points().size(),
            "point count must be order independent");
    for (std::size_t point = 0; point < first.points().size(); ++point) {
        require(first.points()[point].id == second.points()[point].id,
                "canonical point order must match");
        require(first.points()[point].reason == second.points()[point].reason,
                "point verdict must match");
        for (std::size_t band = 0; band < first.bands().size(); ++band) {
            const auto& lhs = first.account(point, band);
            const auto& rhs = second.account(point, band);
            require(lhs.correction == rhs.correction &&
                        lhs.normal_diag == rhs.normal_diag &&
                        lhs.normal_rhs == rhs.normal_rhs,
                    "accounts must be bitwise equal across submission order");
        }
    }
}

void test_inconsistent_observation_correction() {
    NetworkKernel kernel;
    kernel.add_point({"A", 0, "控制点", true});
    kernel.add_point({"B", 10, "控制点", true});
    kernel.add_edge({"A", "B", "0", 14, 2.0, false});
    Result result = kernel.build();
    const auto find = [&](const std::string& id) -> std::size_t {
        for (std::size_t index = 0; index < result.points().size(); ++index) {
            if (result.points()[index].id == id) {
                return index;
            }
        }
        throw std::runtime_error("point missing");
    };
    const auto& a = result.account(find("A"), 0);
    const auto& b = result.account(find("B"), 0);
    require(std::abs(a.correction - (-4.0)) < 1e-12,
            "A correction should be -4");
    require(std::abs(b.correction - 4.0) < 1e-12,
            "B correction should be 4");
    require(std::abs(a.correction + b.correction) < 1e-12,
            "two-point correction should balance");
}

}  // namespace

int main() {
    try {
        test_normal_equations_and_special_points();
        test_long_chain_terminal_edges();
        test_cross_order_determinism();
        test_inconsistent_observation_correction();
        std::cout << "gsb_selftest: all checks passed\n";
        return EXIT_SUCCESS;
    } catch (const std::exception& error) {
        std::cerr << "gsb_selftest failed: " << error.what() << '\n';
        return EXIT_FAILURE;
    }
}
