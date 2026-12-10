#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <sstream>
#include <string>

#include "chessstream/runner.hpp"

using namespace chessstream;

namespace {

std::string readFile(const std::string& path) {
  std::ifstream file(path, std::ios::binary);
  if (!file) throw std::runtime_error("cannot open corpus: " + path);
  std::ostringstream buffer;
  buffer << file.rdbuf();
  return buffer.str();
}

std::string jsonNumber(double value) {
  std::ostringstream out;
  out.setf(std::ios::fixed);
  out.precision(4);
  out << value;
  return out.str();
}

}  // namespace

int main(int argc, char** argv) {
  try {
    std::string corpusPath;
    std::string modeName = "batch64";
    std::string outputPath;
    std::uint64_t seed = 0x9E3779B97F4A7C15ULL;
    for (int i = 1; i < argc; ++i) {
      std::string arg = argv[i];
      auto next = [&](const std::string&) -> std::string {
        if (i + 1 >= argc) throw std::runtime_error("missing value for " + arg);
        return argv[++i];
      };
      if (arg == "--corpus") corpusPath = next(arg);
      else if (arg == "--mode") modeName = next(arg);
      else if (arg == "--out") outputPath = next(arg);
      else if (arg == "--seed") seed = std::stoull(next(arg));
      else if (arg == "--help" || arg == "-h") {
        std::cout << "usage: chess_bench --corpus F --mode MODE [--seed N] "
                     "[--out J]\nmodes: whole byte_at_a_time marker_split "
                     "utf8_split escape_split boundary burst small_blocks "
                     "batch64 mixed\n";
        return 0;
      } else {
        throw std::runtime_error("unknown argument: " + arg);
      }
    }
    if (corpusPath.empty()) throw std::runtime_error("--corpus is required");
    FeedMode mode;
    if (!parseFeedMode(modeName, mode))
      throw std::runtime_error("unknown mode: " + modeName);

    std::string bytes = readFile(corpusPath);
    RunOptions options;
    options.seed = seed;
    options.checkpointOracle = nullptr;
    ScenarioResult result = runScenario(bytes, mode, options);
    const ModeMetrics& m = result.metrics;

    std::uint64_t complete = 0, rejected = 0, pending = 0;
    for (const BranchOutcome& outcome : result.receiver.outcomes()) {
      if (outcome.state == BranchState::Complete) ++complete;
      else if (outcome.state == BranchState::Rejected) ++rejected;
      else ++pending;
    }

    std::ostringstream json;
    json << "{\n";
    json << "  \"tool\": \"chess_bench\",\n";
    json << "  \"corpus\": \"" << corpusPath << "\",\n";
    json << "  \"mode\": \"" << toString(mode) << "\",\n";
    json << "  \"seed\": " << seed << ",\n";
    json << "  \"bytes\": " << m.bytes << ",\n";
    json << "  \"chunks\": " << m.chunks << ",\n";
    json << "  \"process_ms\": " << jsonNumber(m.processMs) << ",\n";
    json << "  \"throughput_mibps\": " << jsonNumber(m.throughputMiBps)
         << ",\n";
    json << "  \"confirm_wait_p95_ms_complete\": "
         << jsonNumber(m.percentileCompleteWaitMs(0.95)) << ",\n";
    json << "  \"confirm_wait_max_ms_complete\": "
         << jsonNumber(m.maxCompleteWaitMs()) << ",\n";
    json << "  \"confirm_work_p95_ms_complete\": "
         << jsonNumber(m.percentileCompleteWorkMs(0.95)) << ",\n";
    json << "  \"confirm_work_max_ms_complete\": "
         << jsonNumber(m.maxCompleteWorkMs()) << ",\n";
    json << "  \"branches_complete\": " << complete << ",\n";
    json << "  \"branches_rejected\": " << rejected << ",\n";
    json << "  \"branches_pending\": " << pending << ",\n";
    json << "  \"stored_branches\": " << result.receiver.store().branchCount()
         << ",\n";
    json << "  \"stored_nodes\": " << result.receiver.store().nodeCount()
         << ",\n";
    json << "  \"peak_rss_mib\": " << peakRssMiB() << "\n";
    json << "}\n";

    std::cout << "mode=" << toString(mode)
              << " bytes=" << m.bytes << " chunks=" << m.chunks
              << " throughput=" << m.throughputMiBps << " MiB/s"
              << " wait_p95=" << m.percentileCompleteWaitMs(0.95)
              << " ms work_p95=" << m.percentileCompleteWorkMs(0.95)
              << " ms rss=" << peakRssMiB() << " MiB"
              << " complete=" << complete << " rejected=" << rejected
              << " pending=" << pending << '\n';

    if (!outputPath.empty()) {
      std::ofstream out(outputPath, std::ios::binary | std::ios::trunc);
      if (!out) throw std::runtime_error("cannot write " + outputPath);
      out << json.str();
    }
    return 0;
  } catch (const std::exception& error) {
    std::cerr << "chess_bench failed: " << error.what() << '\n';
    return 1;
  }
}
