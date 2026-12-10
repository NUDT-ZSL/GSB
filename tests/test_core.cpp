#include "pollinator/estimator.hpp"
#include "pollinator/generator.hpp"
#include "pollinator/ledger.hpp"
#include "pollinator/tiers.hpp"

#include <cmath>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>

namespace {

void require(bool condition, const std::string& message) {
  if (!condition) {
    throw std::runtime_error(message);
  }
}

void test_parse_roundtrip() {
  const std::string text =
      "# comment\n"
      "@meta schema=pollinator-ledger-v1 seed=7 periods=2 plots=2 groups=2\n"
      "0001 01 01 00000120 0000000010 0\n"
      "0001 02 02 00000100 0000000003 1\n"
      "0002 01 01 00000150 0000000011 0\n"
      "0002 02 02 00000110 0000000002 0\n";
  std::istringstream input(text);
  const pollinator::Ledger ledger = pollinator::parse_ledger(input);
  require(ledger.records.size() == 4, "record count");
  require(ledger.records[1].interrupted, "interrupted flag");
  require(ledger.records[0].duration_sec == 120, "duration parse");
  require(pollinator::validate_ledger(ledger).ok, "ledger validation");

  std::ostringstream output;
  pollinator::write_ledger(output, ledger);
  std::istringstream reparsed_input(output.str());
  const pollinator::Ledger reparsed = pollinator::parse_ledger(reparsed_input);
  require(reparsed.records.size() == ledger.records.size(), "roundtrip record count");
  require(reparsed.records[2].count == 11, "roundtrip count");
}

void test_scale_invariance_and_cohort_prefix() {
  pollinator::GeneratorOptions options;
  options.seed = 20261211;
  options.scale = 1;
  const pollinator::GeneratedCorpus corpus = pollinator::generate_corpus(options);
  const std::vector<int> periods = pollinator::unique_periods(corpus.ledger);

  const pollinator::EstimateOptions estimate_options;
  const pollinator::AggregateResult native =
      pollinator::aggregate_windows(corpus.ledger, pollinator::native_windows(periods),
                                    estimate_options);
  pollinator::TierSpec half;
  half.name = "scale_half";
  half.kind = "native";
  half.scale_half_even_periods = true;
  const pollinator::AggregateResult scaled =
      pollinator::aggregate_windows(corpus.ledger,
                                    pollinator::windows_for_spec(periods, half),
                                    estimate_options);
  require(native.order == scaled.order, "scale perturbation preserves ranking");
  for (const pollinator::GroupEstimate& group : native.groups) {
    require(group.richness_ci.finite, "native interval finite");
    require(group.evenness_ci.finite, "evenness interval finite");
  }

  const pollinator::AggregateResult cohort =
      pollinator::aggregate_windows(corpus.ledger, pollinator::cohort_windows(periods, 2),
                                    estimate_options);
  const int prefix = pollinator::common_prefix_length(native.order, cohort.order);
  require(prefix >= static_cast<int>(native.order.size() * 3 / 4),
          "cohort ranking prefix at least three quarters");
}

void test_triple_scale_shape() {
  pollinator::GeneratorOptions options;
  options.seed = 20261211;
  options.scale = 3;
  const pollinator::GeneratedCorpus corpus = pollinator::generate_corpus(options);
  require(corpus.ledger.declared_periods == 1080, "triple periods");
  require(corpus.ledger.declared_groups == 48, "triple groups");
  require(corpus.ledger.records.size() > 30000, "triple records");
  const auto periods = pollinator::unique_periods(corpus.ledger);
  const auto groups = pollinator::unique_groups(corpus.ledger);
  require(periods.size() == 1080, "triple period ids");
  require(groups.size() == 48, "triple group ids");
}

}  // namespace

int main() {
  try {
    test_parse_roundtrip();
    test_scale_invariance_and_cohort_prefix();
    test_triple_scale_shape();
    std::cout << "all pollinator core tests passed\n";
    return 0;
  } catch (const std::exception& error) {
    std::cerr << "test failure: " << error.what() << "\n";
    return 1;
  }
}
