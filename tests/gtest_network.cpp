#include "gsb/network.hpp"

#include <gtest/gtest.h>

#include <cmath>
#include <string>
#include <vector>

namespace {

using gsb::network::NetworkKernel;
using gsb::network::PointReason;

TEST(NetworkKernel, DeduplicatesAndKeepsSpecialPointsExplicit) {
    NetworkKernel kernel;
    kernel.add_point({"A", 0, "控制点", true});
    kernel.add_point({"B", 10, "控制点", true});
    kernel.add_point({"C", 20, "控制点", true});
    kernel.add_edge({"A", "B", "0", 10, 1.0, false});
    kernel.add_edge({"B", "A", "0", -10, 1.0, false});
    kernel.add_edge({"C", "C", "0", 0, 1.0, false});
    auto result = kernel.build();
    EXPECT_EQ(result.stats().accepted_edges, 1u);
    EXPECT_EQ(result.stats().duplicate_edge_records, 1u);
    EXPECT_EQ(result.stats().self_loop_edges, 1u);
    bool self_loop_only = false;
    for (const auto& point : result.points()) {
        if (point.id == "C") {
            self_loop_only = point.reason == PointReason::self_loop_only;
            EXPECT_EQ(point.accepted_incident_edges, 0u);
        }
    }
    EXPECT_TRUE(self_loop_only);
}

TEST(NetworkKernel, RowIntervalsAreContainedAndMonotone) {
    NetworkKernel kernel;
    kernel.add_point({"A", 0, "控制点", true});
    kernel.add_point({"B", 10, "控制点", true});
    kernel.add_point({"C", 20, "控制点", true});
    kernel.add_edge({"A", "B", "0", 10, 1.0, false});
    kernel.add_edge({"B", "C", "0", 10, 2.0, false});
    auto result = kernel.build();
    const auto& row = result.row_offsets();
    for (std::size_t index = 0; index + 1 < row.size(); ++index) {
        EXPECT_LE(row[index], row[index + 1]);
    }
    const std::size_t stride = result.bands().size() + 1;
    for (std::size_t index = 0; index < result.points().size(); ++index) {
        for (std::size_t band = 0; band < result.bands().size(); ++band) {
            EXPECT_GE(result.band_offsets()[index * stride + band], row[index]);
            EXPECT_LE(result.band_offsets()[index * stride + band + 1],
                      row[index + 1]);
        }
    }
}

TEST(NetworkKernel, CorrectionBalancesForOneEdge) {
    NetworkKernel kernel;
    kernel.add_point({"A", 0, "控制点", true});
    kernel.add_point({"B", 10, "控制点", true});
    kernel.add_edge({"A", "B", "0", 14, 2.0, false});
    auto result = kernel.build();
    const auto& a = result.account(0, 0);
    const auto& b = result.account(1, 0);
    EXPECT_NEAR(a.correction, -4.0, 1e-12);
    EXPECT_NEAR(b.correction, 4.0, 1e-12);
    EXPECT_NEAR(a.correction + b.correction, 0.0, 1e-12);
}

}  // namespace
