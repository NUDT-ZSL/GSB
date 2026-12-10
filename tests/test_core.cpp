#include <cmath>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>

#include "phyto/diagnosis.hpp"
#include "phyto/parser.hpp"

namespace {

int failures = 0;

void check(bool condition, const std::string& message) {
  if (!condition) {
    ++failures;
    std::cerr << "FAIL: " << message << "\n";
  }
}

phyto::DiagnosisResult analyze(const std::string& ledger,
                               const std::string& length_version = {}) {
  phyto::ParsedState state;
  state.length_spec.version =
      length_version.empty() ? "effective-length-v1" : length_version;
  phyto::LedgerParser parser;
  std::istringstream input(ledger);
  std::string error;
  check(parser.parse_stream(input, state, error), "parse: " + error);
  return phyto::diagnose(std::move(state));
}

const phyto::CategoryEstimate* find_category(const phyto::DiagnosisResult& result,
                                             const std::string& station,
                                             const std::string& category) {
  for (const auto& station_result : result.stations) {
    if (station_result.station != station) continue;
    for (const auto& estimate : station_result.categories) {
      if (estimate.category == category) return &estimate;
    }
  }
  return nullptr;
}

}  // namespace

int main() {
  const std::string header =
      "station,voyage,category,length_bin,effective_length,count,duplicate,missing\n";
  const std::string ledger =
      header +
      "S1,V1,A,0-100,10,5,0,0\n"
      "S1,V1,B,0-100,10,5,0,0\n"
      "S1,V2,A,100-1000,20,5,0,0\n"
      "S1,V2,B,100-1000,20,5,0,0\n"
      "S1,V1,A,0-100,10,5,1,0\n"
      "S2,V1,A,0-100,7,1,0,0\n"
      "S3,V1,A,0-100,4,0,0,0\n"
      "S3,V1,B,0-100,4,3,0,1\n";

  const auto result = analyze(ledger);
  check(result.stations.size() == 3, "three stations");
  check(result.validation.records_duplicate_suppressed == 1,
        "duplicate return is explicitly suppressed");
  check(result.validation.single_record_station_categories == 1,
        "single-record station-category retained");
  check(result.validation.zero_count_station_categories == 1,
        "zero-count station-category retained");
  check(result.validation.equal_length_stations == 2, "equal-length stations counted");
  check(result.validation.decision_attribution_conflicts == 0,
        "no decision/attribution conflict");

  const auto* s1a = find_category(result, "S1", "A");
  const auto* s1b = find_category(result, "S1", "B");
  check(s1a && std::abs(s1a->proportion - 0.5) < 1e-12, "S1/A direct weighted share");
  check(s1b && std::abs(s1b->proportion - 0.5) < 1e-12, "S1/B direct weighted share");
  check(s1a && s1a->decision == "accepted", "complete S1/A accepted");
  check(s1a && s1a->interval.low <= s1a->proportion &&
                   s1a->interval.high >= s1a->proportion,
        "interval contains point");

  const auto* s2a = find_category(result, "S2", "A");
  check(s2a && s2a->included_records == 1, "single sequence retained");
  check(s2a && s2a->decision == "accepted", "single-sequence station accepted");

  const auto* s3a = find_category(result, "S3", "A");
  const auto* s3b = find_category(result, "S3", "B");
  check(s3a && s3a->proportion == 0.0 && s3a->decision == "accepted",
        "zero count has a definite zero share");
  check(s3b && std::abs(s3b->proportion - 1.0) < 1e-12, "only non-zero category");

  // Global length scaling must leave every share and decision unchanged.
  std::string half_ledger =
      "station,voyage,category,length_bin,effective_length,count,duplicate,missing\n"
      "S1,V2,A,100-1000,10,5,0,0\n"
      "S1,V1,B,0-100,5,5,0,0\n"
      "S1,V2,B,100-1000,10,5,0,0\n"
      "S1,V1,A,0-100,5,5,0,0\n"
      "S2,V1,A,0-100,3.5,1,0,0\n"
      "S3,V1,B,0-100,2,3,0,1\n"
      "S3,V1,A,0-100,2,0,0,0\n";
  const auto half = analyze(half_ledger);
  for (const auto& station : result.stations) {
    for (const auto& category : station.categories) {
      const auto* other = find_category(half, station.station, category.category);
      check(other != nullptr, "scaled station-category exists");
      if (!other) continue;
      check(std::abs(other->proportion - category.proportion) < 1e-12,
            "global half-scale preserves share");
      check(other->decision == category.decision, "half-scale preserves decision");
    }
  }

  // Reversing rows and voyages must not alter the canonical digest.
  std::string reversed =
      header +
      "S3,V1,B,0-100,4,3,0,1\n"
      "S3,V1,A,0-100,4,0,0,0\n"
      "S2,V1,A,0-100,7,1,0,0\n"
      "S1,V2,B,100-1000,20,5,0,0\n"
      "S1,V2,A,100-1000,20,5,0,0\n"
      "S1,V1,B,0-100,10,5,0,0\n"
      "S1,V1,A,0-100,10,5,0,0\n"
      "S1,V1,A,0-100,10,5,1,0\n";
  const auto reversed_result = analyze(reversed);
  check(result.result_digest == reversed_result.result_digest,
        "order-independent result digest");

  // Extreme boundary lengths remain in the summary and are reviewed, not
  // discarded; their capped design effect prevents interval blow-up.
  const std::string boundary_ledger =
      header +
      "B,V1,A,0-100,10,50,0,0\n"
      "B,V1,B,0-100,10,50,0,0\n"
      "B,V2,A,extreme,1000000,1,0,0\n"
      "B,V2,B,0-100,10,1,0,0\n";
  phyto::ParsedState boundary_state;
  boundary_state.length_spec.extreme_length_fp = 1000000LL * phyto::kLengthScale;
  boundary_state.length_spec.bin_boundaries_fp = {100LL * phyto::kLengthScale};
  boundary_state.length_spec.boundary_labels = {"extreme"};
  phyto::LedgerParser parser;
  std::istringstream boundary_input(boundary_ledger);
  std::string error;
  check(parser.parse_stream(boundary_input, boundary_state, error),
        "boundary parse: " + error);
  const auto boundary = phyto::diagnose(std::move(boundary_state));
  const auto* boundary_a = find_category(boundary, "B", "A");
  check(boundary_a && boundary_a->included_records == 2,
        "boundary voyage retained in estimate");
  check(boundary_a && boundary_a->review_required,
        "boundary voyage listed for review");
  check(boundary_a && boundary_a->decision == "accepted",
        "boundary review does not silently reject the station-category");
  check(!boundary.boundary_review_list.empty(), "review item includes voyage position");
  check(boundary_a && boundary_a->interval.design_effect <= phyto::kMaxDesignEffect + 1e-12,
        "design effect is capped");

  // Exercise the chunk-parallel file reader against the sequential parser.
  {
    std::ostringstream large_text;
    large_text << header;
    for (int i = 0; i < 12000; ++i) {
      large_text << "S1,V1,A,0-100,10,3,0,0\n";
      large_text << "S1,V1,B,0-100,10,2,0,0\n";
    }
    const std::string text = large_text.str();
    const std::filesystem::path path = "phyto_parallel_test.csv";
    {
      std::ofstream output(path, std::ios::binary | std::ios::trunc);
      output.write(text.data(), static_cast<std::streamsize>(text.size()));
    }
    phyto::ParsedState parallel_state;
    phyto::LedgerParser parallel_parser;
    std::string parallel_error;
    check(parallel_parser.parse_file(path.string(), parallel_state, parallel_error),
          "parallel parse: " + parallel_error);
    std::istringstream sequential_input(text);
    phyto::ParsedState sequential_state;
    phyto::LedgerParser sequential_parser;
    check(sequential_parser.parse_stream(sequential_input, sequential_state, parallel_error),
          "sequential parse: " + parallel_error);
    check(parallel_state.digest_sum == sequential_state.digest_sum &&
              parallel_state.digest_xor == sequential_state.digest_xor,
          "parallel and sequential participation digests agree");
    check(parallel_state.rows_seen == sequential_state.rows_seen,
          "parallel and sequential row counts agree");
    const auto parallel_result = phyto::diagnose(std::move(parallel_state));
    const auto* parallel_a = find_category(parallel_result, "S1", "A");
    check(parallel_a && std::abs(parallel_a->proportion - 0.6) < 1e-12,
          "parallel aggregation preserves weighted proportion");
    std::error_code ignored;
    std::filesystem::remove(path, ignored);
  }

  check(phyto::i128_to_decimal(static_cast<phyto::i128>(1234567890), 3) == "1234567.890",
        "fixed-point formatting");

  if (failures) {
    std::cerr << failures << " test(s) failed\n";
    return 1;
  }
  std::cout << "all phyto core tests passed\n";
  return 0;
}
