#include <cmath>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <string>
#include <unistd.h>

#include <gtest/gtest.h>

#include "acoustic/csv.hpp"
#include "acoustic/diagnostic.hpp"
#include "acoustic/generator.hpp"
#include "acoustic/json.hpp"
#include "acoustic/stats.hpp"

namespace acoustic {
namespace {

std::filesystem::path makeTempDirectory(const std::string& name) {
  std::filesystem::path directory =
      std::filesystem::temp_directory_path() /
      ("acoustic_gtest_" + name + "_" + std::to_string(::getpid()));
  std::error_code error;
  std::filesystem::remove_all(directory, error);
  std::filesystem::create_directories(directory, error);
  return directory;
}

TEST(StatsTest, QuantileUsesHyndmanFanTypeSeven) {
  std::vector<double> values = {1.0, 2.0, 3.0, 4.0};
  EXPECT_DOUBLE_EQ(quantileLinear(values, 0.0), 1.0);
  EXPECT_DOUBLE_EQ(quantileLinear(values, 0.5), 2.5);
  EXPECT_DOUBLE_EQ(quantileLinear(values, 1.0), 4.0);
  std::vector<double> single = {0.006};
  EXPECT_DOUBLE_EQ(quantileLinear(single, 0.25), 0.006);
  EXPECT_DOUBLE_EQ(quantileLinear(single, 0.75), 0.006);
  QuantileReport report = makeQuantileReport({4.0, 1.0, 3.0, 2.0});
  EXPECT_TRUE(report.defined);
  EXPECT_DOUBLE_EQ(report.q50, 2.5);
  EXPECT_EQ(report.sample_size, 4U);
}

TEST(CsvTest, ParsesQuotedCommasAndBooleanAliases) {
  std::vector<std::string> fields = splitCsvLine("a,\"b,c\",true,是");
  ASSERT_EQ(fields.size(), 4U);
  EXPECT_EQ(fields[0], "a");
  EXPECT_EQ(fields[1], "b,c");
  EXPECT_TRUE(parseBooleanFlag(fields[2]));
  EXPECT_TRUE(parseBooleanFlag(fields[3]));
  EXPECT_EQ(fnv1aHex("same"), fnv1aHex("same"));
  EXPECT_NE(fnv1aHex("same"), fnv1aHex("different"));
}

TEST(ChangePointTest, LocatesClearPersistentUpwardStep) {
  std::vector<int> rounds = {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12};
  std::vector<double> rare(12, 20.0);
  std::vector<double> total(12, 1000.0);
  for (int i = 6; i < 12; ++i) rare[i] = 100.0;
  BinomialStepResult result = findPersistentStep(rounds, rare, total, 2, 2, 0.005, 10.0);
  ASSERT_TRUE(result.valid);
  EXPECT_EQ(result.first_round, 7);
  EXPECT_NEAR(result.pre_rate, 0.02, 1e-12);
  EXPECT_NEAR(result.post_rate, 0.10, 1e-12);
  EXPECT_GT(result.likelihood_gain, 100.0);
}

TEST(ChangePointTest, StableSeriesHasNoStep) {
  std::vector<int> rounds = {1, 2, 3, 4, 5, 6, 7, 8};
  std::vector<double> rare(8, 40.0);
  std::vector<double> total(8, 2000.0);
  BinomialStepResult result = findPersistentStep(rounds, rare, total, 2, 2, 0.01, 24.0);
  EXPECT_FALSE(result.valid);
}

TEST(JsonTest, SerializesDeterministicValuesWithoutNonFinite) {
  Json root = Json::object();
  root["ratio"] = 0.006;
  root["count"] = static_cast<long long>(123);
  root["flags"] = Json::array();
  root["flags"].push(true);
  root["flags"].push(nullptr);
  std::string text = root.dump();
  EXPECT_NE(text.find("0.006"), std::string::npos);
  EXPECT_NE(text.find("123"), std::string::npos);
  EXPECT_EQ(text.find("nan"), std::string::npos);
  EXPECT_EQ(text.find("inf"), std::string::npos);
}

TEST(EndToEndTest, GeneratedInjectedScenarioProducesConsistentDiagnosis) {
  std::filesystem::path directory = makeTempDirectory("injected");
  GeneratorOptions options;
  options.out_dir = directory.string();
  options.seed = 20261210ULL;
  options.rounds = 12;
  options.stations_per_site = 4;
  options.batches_per_cell = 1;
  options.call_scale = 1.0;
  options.delay_slice_count = 1;
  options.delay_start_index = 6;
  options.delay_impact_rounds = 5;
  options.enable_drift = true;
  options.drift_site_id = "core_marsh";
  options.drift_change_round = 7;
  options.drift_delta = 0.06;
  ASSERT_EQ(generateScenario(options), 0);

  DiagnosticConfig config;
  config.reports_path = (directory / "reports.csv").string();
  config.schemes_path = (directory / "schemes.csv").string();
  config.catalog_path = (directory / "catalog.csv").string();
  config.weights_path = (directory / "weights.csv").string();
  config.output_path = (directory / "result.json").string();
  DiagnosticResult result = analyzeDiagnostic(config);
  EXPECT_EQ(result.site_series.size(), 4U);
  EXPECT_EQ(result.rounds.size(), 12U);
  EXPECT_EQ(result.schemes.size(), 9U);
  ASSERT_EQ(result.drift_events.size(), 1U);
  EXPECT_EQ(result.drift_events.front().site_type, "core_marsh");
  EXPECT_TRUE(std::abs(result.drift_events.front().first_round - 7) <= 1);
  EXPECT_FALSE(result.drift_events.front().responsible_slices.empty());
  EXPECT_FALSE(result.round_accounts.empty());
  EXPECT_FALSE(result.delay_attributions.empty());
  EXPECT_GT(result.runtime.peak_rss_kb, 0LL);
  EXPECT_EQ(writeDiagnosticJson(config.output_path, result), 0);
  std::ifstream output(config.output_path);
  ASSERT_TRUE(output.good());
  std::string content((std::istreambuf_iterator<char>(output)),
                     std::istreambuf_iterator<char>());
  EXPECT_EQ(content.find("NaN"), std::string::npos);
  EXPECT_EQ(content.find("null"), std::string::npos);

  DiagnosticResult repeated = analyzeDiagnostic(config);
  ASSERT_EQ(repeated.drift_events.size(), result.drift_events.size());
  EXPECT_EQ(repeated.drift_events.front().first_round,
            result.drift_events.front().first_round);
  EXPECT_EQ(repeated.site_series.size(), result.site_series.size());
  for (size_t i = 0; i < result.site_series.size(); ++i) {
    ASSERT_EQ(result.site_series[i].rounds.size(),
              repeated.site_series[i].rounds.size());
    for (size_t j = 0; j < result.site_series[i].rounds.size(); ++j) {
      EXPECT_DOUBLE_EQ(result.site_series[i].rounds[j].estimate,
                       repeated.site_series[i].rounds[j].estimate);
      EXPECT_DOUBLE_EQ(result.site_series[i].rounds[j].stability_coefficient,
                       repeated.site_series[i].rounds[j].stability_coefficient);
    }
  }
}

TEST(EdgeCaseTest, EdgeFixtureCompletesWithDefinedQuantiles) {
  std::filesystem::path directory = makeTempDirectory("edge");
  ASSERT_EQ(generateEdgeScenario(directory.string(), 777ULL), 0);
  DiagnosticConfig config;
  config.reports_path = (directory / "reports.csv").string();
  config.schemes_path = (directory / "schemes.csv").string();
  config.catalog_path = (directory / "catalog.csv").string();
  config.weights_path = (directory / "weights.csv").string();
  config.output_path = (directory / "edge_result.json").string();
  DiagnosticResult result = analyzeDiagnostic(config);
  EXPECT_TRUE(result.edge.completed);
  EXPECT_EQ(result.edge.catalog_slice_count, 13);
  EXPECT_GE(result.edge.zero_season_sites, 1);
  EXPECT_GE(result.edge.zero_total_rounds, 1);
  EXPECT_GE(result.edge.single_observation_slices, 1);
  EXPECT_EQ(writeDiagnosticJson(config.output_path, result), 0);
  std::ifstream output(config.output_path);
  std::string content((std::istreambuf_iterator<char>(output)),
                     std::istreambuf_iterator<char>());
  EXPECT_EQ(content.find("NaN"), std::string::npos);
  EXPECT_EQ(content.find("Infinity"), std::string::npos);
}

}  // namespace
}  // namespace acoustic
