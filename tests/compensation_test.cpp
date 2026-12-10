#include "gsb/compensation.hpp"

#include <cmath>
#include <filesystem>
#include <string>

#include <gtest/gtest.h>

namespace {

bool finiteValue(double value) {
    return std::isfinite(value);
}

const gsb::StabilityRecord* findStability(const gsb::CampaignReport& report,
                                          const std::string& category) {
    for (const auto& record : report.stability_records) {
        if (record.category == category) {
            return &record;
        }
    }
    return nullptr;
}

std::filesystem::path testOutput(const std::string& name) {
    const auto dir = std::filesystem::path(GSB_SOURCE_DIR) / ".tmp";
    std::filesystem::create_directories(dir);
    return dir / name;
}

}  // namespace

TEST(PoissonTail, SurvivalAndConditionalMeanAreConsistent) {
    EXPECT_DOUBLE_EQ(gsb::poissonSurvival(0, 8.0), 1.0);
    EXPECT_NEAR(gsb::poissonSurvival(1, 8.0), 1.0 - std::exp(-8.0), 1e-14);

    const double unconditional = 16.0;
    const double conditional = gsb::poissonConditionalMean(10, unconditional);
    EXPECT_GT(conditional, 10.0);
    EXPECT_GT(conditional, unconditional);
    EXPECT_TRUE(finiteValue(conditional));
}

TEST(PoissonTail, ConditionalQuantilesAreMonotoneAndFinite) {
    constexpr double mean = 32.0;
    constexpr int cap = 22;
    double previous = static_cast<double>(cap);
    for (double p = 0.01; p < 1.0; p += 0.02) {
        const double value = gsb::poissonConditionalQuantile(cap, mean, p);
        EXPECT_TRUE(finiteValue(value));
        EXPECT_GE(value, previous);
        previous = value;
    }
}

TEST(Quantile, TypeSevenInterpolation) {
    const std::vector<double> values = {1.0, 2.0, 3.0, 4.0, 5.0};
    EXPECT_DOUBLE_EQ(gsb::empiricalQuantile(values, 0.0), 1.0);
    EXPECT_DOUBLE_EQ(gsb::empiricalQuantile(values, 0.5), 3.0);
    EXPECT_DOUBLE_EQ(gsb::empiricalQuantile(values, 1.0), 5.0);
    EXPECT_DOUBLE_EQ(gsb::empiricalQuantile(values, 0.25), 2.0);
}

TEST(Config, LoadsCopyDefinitionsAndCriteria) {
    auto loaded = gsb::loadConfig(std::string(GSB_SOURCE_DIR) + "/fixtures/edge/campaign.ini");
    ASSERT_TRUE(loaded.ok) << loaded.error;
    EXPECT_EQ(loaded.config.copies.size(), 5U);
    EXPECT_DOUBLE_EQ(loaded.config.criteria.max_drift_relative, 0.008);
    EXPECT_GE(loaded.config.copies.front().boundaries_s.size(), 2U);
}

TEST(EndToEnd, RepeatedCopyAcceptanceMetricsPassTogether) {
    auto loaded = gsb::loadConfig(std::string(GSB_SOURCE_DIR) + "/fixtures/main/campaign.ini");
    ASSERT_TRUE(loaded.ok) << loaded.error;
    loaded.config.criteria.require_performance_evidence = false;
    gsb::RunOptions options;
    options.output_json = testOutput("test_main_result.json").string();
    std::string error;
    const auto report = gsb::runCampaign(loaded.config, options, error);
    ASSERT_TRUE(error.empty()) << error;

    EXPECT_EQ(report.copies.size(), 5U);
    EXPECT_TRUE(report.drift_covers_all_copies);
    EXPECT_LE(report.drift_relative_range, 0.008);
    EXPECT_FALSE(report.monotonic_increasing);
    EXPECT_LE(report.max_quantile_relative_deviation, 0.03);
    EXPECT_LE(report.max_tail_relative_deviation, 0.05);
    EXPECT_LE(report.max_tail_relative_deviation_above_30_percent, 0.05);
    EXPECT_GE(report.tail_correction_fraction,
              loaded.config.criteria.min_tail_correction_fraction);
    EXPECT_TRUE(finiteValue(report.compensated_rate));
    EXPECT_GT(report.max_tail_relative_deviation_above_30_percent, 0.0);
}

TEST(EndToEnd, EdgeInputsAreClassifiedAndNeverProduceNonFiniteTotals) {
    auto loaded = gsb::loadConfig(std::string(GSB_SOURCE_DIR) + "/fixtures/edge/campaign.ini");
    ASSERT_TRUE(loaded.ok) << loaded.error;
    gsb::RunOptions options;
    options.output_json = testOutput("test_edge_result.json").string();
    std::string error;
    const auto report = gsb::runCampaign(loaded.config, options, error);
    ASSERT_TRUE(error.empty()) << error;

    EXPECT_FALSE(report.published);
    EXPECT_TRUE(finiteValue(report.compensated_rate));
    EXPECT_TRUE(finiteValue(report.total_compensated_count));
    for (const auto& copy : report.copies) {
        EXPECT_TRUE(finiteValue(copy.compensated_count));
    }
    for (const auto& segment : report.segments) {
        EXPECT_TRUE(finiteValue(segment.compensated_count));
    }

    const auto* all_saturated = findStability(report, "all_intervals_saturated");
    const auto* zero_mix = findStability(report, "zero_exposure_mix");
    const auto* duplicate = findStability(report, "duplicate_delivery");
    const auto* boundary = findStability(report, "boundary_split_saturated");
    ASSERT_NE(all_saturated, nullptr);
    ASSERT_NE(zero_mix, nullptr);
    ASSERT_NE(duplicate, nullptr);
    ASSERT_NE(boundary, nullptr);
    EXPECT_TRUE(all_saturated->observed);
    EXPECT_TRUE(zero_mix->observed);
    EXPECT_TRUE(duplicate->observed);
    EXPECT_TRUE(boundary->observed);
}

TEST(EndToEnd, FullySaturatedCampaignIsWithheldAndFinite) {
    auto loaded = gsb::loadConfig(std::string(GSB_SOURCE_DIR)
        + "/fixtures/edge/all_saturated_campaign.ini");
    ASSERT_TRUE(loaded.ok) << loaded.error;
    gsb::RunOptions options;
    options.output_json = testOutput("test_all_saturated_result.json").string();
    std::string error;
    const auto report = gsb::runCampaign(loaded.config, options, error);
    ASSERT_TRUE(error.empty()) << error;

    EXPECT_FALSE(report.published);
    EXPECT_FALSE(report.drift_covers_all_copies);
    EXPECT_TRUE(finiteValue(report.total_compensated_count));
    EXPECT_TRUE(finiteValue(report.compensated_rate));
    EXPECT_EQ(report.total_compensated_count, 0.0);
    const auto* all_saturated = findStability(report, "all_intervals_saturated");
    ASSERT_NE(all_saturated, nullptr);
    EXPECT_TRUE(all_saturated->observed);
}
