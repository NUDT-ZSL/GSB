#include <algorithm>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>

#include "birdstream/runner.hpp"
#include "birdstream/sinks.hpp"

using namespace birdstream;

namespace {

FeedMode parseMode(const std::string& text) {
  if (text == "byte") return FeedMode::ByteAtATime;
  if (text == "marker") return FeedMode::MarkerSplit;
  if (text == "utf8") return FeedMode::Utf8Split;
  if (text == "escape") return FeedMode::EscapeSplit;
  if (text == "boundary") return FeedMode::FragmentBoundary;
  if (text == "burst") return FeedMode::Burst;
  if (text == "mixed") return FeedMode::Mixed;
  return FeedMode::Whole;
}

double percentile(std::vector<double> values, double quantile) {
  if (values.empty()) return 0.0;
  std::sort(values.begin(), values.end());
  std::size_t index = static_cast<std::size_t>(
      quantile * static_cast<double>(values.size() - 1) + 0.5);
  index = std::min(index, values.size() - 1);
  return values[index];
}

}  // namespace

int main(int argc, char** argv) {
  if (argc < 2) {
    std::cerr << "usage: birdstream_cli <input.bs> [mode] [outdir]\n"
              << "  mode: whole|byte|marker|utf8|escape|boundary|burst|mixed\n";
    return 2;
  }
  std::filesystem::path input = argv[1];
  FeedMode mode = argc >= 3 ? parseMode(argv[2]) : FeedMode::Whole;
  std::filesystem::path outdir = argc >= 4 ? argv[3] : "out";
  std::filesystem::create_directories(outdir);

  std::ifstream file(input, std::ios::binary);
  if (!file) {
    std::cerr << "cannot open " << input.string() << '\n';
    return 1;
  }
  std::ostringstream buffer;
  buffer << file.rdbuf();
  std::string bytes = buffer.str();

  FeedResult reference = runStream(bytes, FeedMode::Whole);
  FeedResult result = mode == FeedMode::Whole
                          ? reference
                          : runStream(bytes, mode);

  std::ofstream writable(outdir / "writable.jsonl");
  std::ofstream resend(outdir / "resend.jsonl");
  std::ofstream cancelled(outdir / "cancelled.jsonl");
  std::ofstream audit(outdir / "audit.jsonl");
  for (const CallRecord& record : result.records) {
    audit << renderAuditJson(record) << '\n';
    switch (record.verdict) {
      case Verdict::Writable:
        writable << renderAuditJson(record) << '\n';
        break;
      case Verdict::Resend:
        resend << renderAuditJson(record) << '\n';
        break;
      default:
        cancelled << renderAuditJson(record) << '\n';
        break;
    }
  }
  std::ofstream summary(outdir / "summary.txt");
  summary << renderSummary(result.stats);

  std::vector<Mismatch> mismatches;
  if (mode != FeedMode::Whole) mismatches = compareRuns(reference, result);

  double p95Us = percentile(result.confirmationLatencyUs, 0.95);
  double maxUs = result.confirmationLatencyUs.empty()
                     ? 0.0
                     : *std::max_element(result.confirmationLatencyUs.begin(),
                                         result.confirmationLatencyUs.end());
  std::cout << "mode=" << toString(mode)
            << " bytes=" << result.stats.totalBytes
            << " calls=" << result.stats.totalCalls
            << " writable=" << result.stats.writableCalls
            << " resend=" << result.stats.resendCalls
            << " cancelled=" << result.stats.cancelledCalls
            << " truncated=" << result.stats.truncatedCalls << '\n';
  std::cout << "throughput_MiB_s=" << result.throughputMiBs()
            << " p95_confirm_ms=" << p95Us / 1000.0
            << " max_confirm_ms=" << maxUs / 1000.0
            << " mismatches=" << mismatches.size() << '\n';
  return mismatches.empty() ? 0 : 3;
}
