#include "segmentledger/declaration.hpp"
#include "segmentledger/ledger.hpp"
#include "segmentledger/model.hpp"

#include <cmath>
#include <iostream>
#include <sstream>
#include <string>
#include <unordered_map>
#include <vector>
#include <sys/stat.h>

namespace {

std::unordered_map<std::string, std::string> ParseOptions(int argc, char** argv) {
  std::unordered_map<std::string, std::string> options;
  for (int i = 1; i < argc; ++i) {
    std::string argument = argv[i];
    if (argument.rfind("--", 0) != 0) continue;
    std::string key_value = argument.substr(2);
    size_t equals = key_value.find('=');
    if (equals != std::string::npos) {
      options[key_value.substr(0, equals)] = key_value.substr(equals + 1);
    } else if (i + 1 < argc && std::string(argv[i + 1]).rfind("--", 0) != 0) {
      options[key_value] = argv[++i];
    } else {
      options[key_value] = "";
    }
  }
  return options;
}

double StandardDeviation(const std::vector<double>& values, double mean) {
  if (values.size() < 2) return 0.0;
  double sum = 0.0;
  for (double value : values) sum += (value - mean) * (value - mean);
  return std::sqrt(sum / static_cast<double>(values.size()));
}

}  // namespace

int main(int argc, char** argv) {
  try {
    auto options = ParseOptions(argc, argv);
    std::string manifest_path = options.count("manifest") ? options["manifest"] : "";
    std::string output_path = options.count("out") ? options["out"] : "";
    uint64_t rounds = options.count("rounds") ? std::stoull(options["rounds"]) : 11;
    uint64_t warmup = options.count("warmup") ? std::stoull(options["warmup"]) : 2;
    if (manifest_path.empty()) {
      std::cerr << "usage: segment_bench --manifest <manifest.json> [--rounds N] [--warmup N] [--out file]\n";
      return 4;
    }

    segmentledger::Manifest manifest = segmentledger::LoadManifest(manifest_path);
    segmentledger::Declaration declaration =
        segmentledger::LoadDeclaration(manifest.declaration_path);
    uint64_t record_count = 0;
    uint64_t byte_count = 0;
    for (const segmentledger::BatchInput& batch : manifest.batches) {
      struct stat file_stat {};
      if (::stat(batch.path.c_str(), &file_stat) == 0) byte_count += static_cast<uint64_t>(file_stat.st_size);
    }

    for (uint64_t round = 0; round < warmup; ++round) {
      segmentledger::Ledger ledger(declaration);
      ledger.ProcessManifest(manifest);
      record_count = ledger.total_records();
    }

    std::vector<uint64_t> elapsed_ns;
    std::vector<double> throughput_rps;
    for (uint64_t round = 0; round < rounds; ++round) {
      segmentledger::Ledger ledger(declaration);
      uint64_t start = segmentledger::NowNanoseconds();
      std::vector<segmentledger::BatchStat> stats = ledger.ProcessManifest(manifest);
      uint64_t elapsed = segmentledger::NowNanoseconds() - start;
      record_count = ledger.total_records();
      elapsed_ns.push_back(elapsed);
      throughput_rps.push_back(static_cast<double>(record_count) /
                                (static_cast<double>(elapsed) / 1'000'000'000.0));
      (void)stats;
    }

    long double throughput_sum = 0.0L;
    for (double value : throughput_rps) throughput_sum += value;
    double mean_throughput =
        static_cast<double>(throughput_sum / static_cast<long double>(throughput_rps.size()));
    double stddev = StandardDeviation(throughput_rps, mean_throughput);
    double cv = mean_throughput > 0.0 ? stddev / mean_throughput : 0.0;
    uint64_t total_elapsed_ns = 0;
    for (uint64_t elapsed : elapsed_ns) total_elapsed_ns += elapsed;
    double aggregate_throughput_rps =
        static_cast<double>(record_count * rounds) /
        (static_cast<double>(total_elapsed_ns) / 1'000'000'000.0);

    std::ostringstream out;
    out << "{\n"
        << "  \"schema\": \"segment-ledger-bench/v1\",\n"
        << "  \"manifest\": \"" << segmentledger::JsonEscape(manifest_path) << "\",\n"
        << "  \"batch_count\": " << manifest.batches.size() << ",\n"
        << "  \"record_count\": " << record_count << ",\n"
        << "  \"byte_count\": " << byte_count << ",\n"
        << "  \"warmup_rounds\": " << warmup << ",\n"
        << "  \"measured_rounds\": " << rounds << ",\n"
        << "  \"rounds\": [";
    for (size_t i = 0; i < elapsed_ns.size(); ++i) {
      if (i) out << ',';
      out << "{\"round\":" << i << ",\"elapsed_ns\":" << elapsed_ns[i]
          << ",\"throughput_rps\":" << throughput_rps[i] << '}';
    }
    out << "],\n"
        << "  \"throughput_rps\": {\"mean\": " << mean_throughput
        << ", \"aggregate\": " << aggregate_throughput_rps
        << ", \"stddev\": " << stddev << ", \"cv_ratio\": " << cv
        << ", \"cv_percent\": " << cv * 100.0 << "},\n"
        << "  \"round_elapsed_ns\": {\n"
        << "    \"mean\": " << segmentledger::MeanDouble(elapsed_ns) << ",\n"
        << "    \"p50\": " << segmentledger::PercentileNearestRank(elapsed_ns, 0.50) << ",\n"
        << "    \"p95\": " << segmentledger::PercentileNearestRank(elapsed_ns, 0.95) << ",\n"
        << "    \"max\": " << segmentledger::PercentileNearestRank(elapsed_ns, 1.00)
        << "\n  },\n"
        << "  \"peak_rss_kib\": " << segmentledger::ReadPeakRssKib() << ",\n"
        << "  \"peak_rss_mib\": " << (static_cast<double>(segmentledger::ReadPeakRssKib()) / 1024.0)
        << "\n}\n";

    if (output_path.empty()) std::cout << out.str();
    else segmentledger::WriteFileAtomic(output_path, out.str());
    return 0;
  } catch (const std::exception& error) {
    std::cerr << "bench error: " << error.what() << '\n';
    return 2;
  }
}
