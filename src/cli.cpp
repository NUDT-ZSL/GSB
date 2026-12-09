#include "ocean/attribution.hpp"
#include "ocean/checks.hpp"
#include "ocean/dataset_gen.hpp"
#include "ocean/json_sink.hpp"
#include "ocean/reference.hpp"
#include "ocean/types.hpp"

#include <cstdint>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <map>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

struct ParsedArgs {
  std::vector<std::string> positional;
  std::map<std::string, std::string> options;
};

ParsedArgs parseArgs(int argc, char** argv) {
  ParsedArgs parsed;
  for (int i = 1; i < argc; ++i) {
    std::string arg = argv[i];
    if (arg.rfind("--", 0) == 0) {
      std::string body = arg.substr(2);
      auto equals = body.find('=');
      if (equals != std::string::npos) {
        parsed.options[body.substr(0, equals)] = body.substr(equals + 1);
      } else if (i + 1 < argc && argv[i + 1][0] != '-') {
        parsed.options[body] = argv[++i];
      } else {
        parsed.options[body] = "true";
      }
    } else {
      parsed.positional.push_back(arg);
    }
  }
  return parsed;
}

std::string option(const ParsedArgs& args, const std::string& name,
                   const std::string& fallback = "") {
  auto found = args.options.find(name);
  return found == args.options.end() ? fallback : found->second;
}

uint64_t optionU64(const ParsedArgs& args, const std::string& name, uint64_t fallback) {
  std::string value = option(args, name);
  if (value.empty()) return fallback;
  return std::stoull(value);
}

void writePendingFile(const std::string& path, const std::vector<ocean::PendingView>& pending) {
  if (path.empty()) return;
  std::ofstream output(path, std::ios::binary | std::ios::trunc);
  if (!output) throw std::runtime_error("cannot open pending output: " + path);
  for (const auto& view : pending) output << ocean::pendingJsonLine(view) << '\n';
}

int commandGenerate(const ParsedArgs& args) {
  ocean::CampaignConfig config;
  config.root = option(args, "root", "build/acceptance");
  config.seed = optionU64(args, "seed", 20261209);
  config.baseline_documents = static_cast<uint32_t>(optionU64(args, "baseline-docs", 6));
  uint64_t target_kib = optionU64(args, "target-kib", 768);
  config.document_target_bytes = target_kib * 1024;
  auto campaign = ocean::generateCampaign(config);
  std::cout << "generated " << campaign.baseline_path << " (" << campaign.baseline_bytes
            << " bytes, " << campaign.baseline_documents << " docs, max doc "
            << campaign.baseline_max_doc_bytes << ")\n";
  std::cout << "generated " << campaign.triple_path << " (" << campaign.triple_bytes
            << " bytes, " << campaign.triple_documents << " docs, max doc "
            << campaign.triple_max_doc_bytes << ")\n";
  std::cout << "edge cases: " << campaign.edge_dir << '\n';
  return 0;
}

int commandTruth(const ParsedArgs& args) {
  std::string input = option(args, "input");
  std::string records_path = option(args, "records");
  std::string pending_path = option(args, "pending");
  if (input.empty() || records_path.empty()) {
    std::cerr << "truth requires --input and --records\n";
    return 2;
  }
  std::string bytes = ocean::readFileBinary(input);
  ocean::ReferenceResult truth = ocean::parseWholeStream(bytes);
  {
    ocean::JsonlAccountSink sink(records_path);
    for (const auto& record : truth.records) sink.emit(record);
    sink.close();
  }
  writePendingFile(pending_path, truth.pending);
  std::cout << "truth records=" << truth.records.size()
            << " pending=" << truth.pending.size()
            << " documents=" << truth.documents_started << '\n';
  return 0;
}

int commandProcess(const ParsedArgs& args) {
  std::string input = option(args, "input");
  std::string mode_name = option(args, "mode", "byte");
  std::string records_path = option(args, "records");
  std::string pending_path = option(args, "pending");
  std::string stats_path = option(args, "stats");
  uint64_t seed = optionU64(args, "seed", 20261209);
  if (input.empty() || records_path.empty()) {
    std::cerr << "process requires --input and --records\n";
    return 2;
  }
  ocean::ChunkMode mode;
  if (!ocean::parseChunkMode(mode_name, mode)) {
    std::cerr << "unknown mode: " << mode_name << '\n';
    return 2;
  }

  std::vector<ocean::PendingView> pending;
  ocean::PipelineStats stats = ocean::runFilePipeline(
      input, mode, seed, nullptr, records_path, &pending,
      option(args, "measure-feed-time") == "true");
  writePendingFile(pending_path, pending);

  if (!stats_path.empty()) {
    std::ofstream output(stats_path, std::ios::binary | std::ios::trunc);
    if (!output) throw std::runtime_error("cannot open stats output: " + stats_path);
    output << "{\n"
           << "  \"mode\": \"" << ocean::chunkModeName(mode) << "\",\n"
           << "  \"input_bytes\": " << stats.input_bytes << ",\n"
           << "  \"chunks\": " << stats.chunks << ",\n"
           << "  \"records\": " << stats.records << ",\n"
           << "  \"pending_final\": " << stats.pending_final << ",\n"
           << "  \"feed_ns\": " << stats.feed_ns << ",\n"
           << "  \"wall_ns\": " << stats.wall_ns << ",\n"
           << "  \"peak_rss_kb\": " << stats.peak_rss_kb << "\n"
           << "}\n";
  }
  std::cout << ocean::chunkModeName(mode)
            << " bytes=" << stats.input_bytes << " chunks=" << stats.chunks
            << " records=" << stats.records << " pending=" << stats.pending_final
            << " rss_kb=" << stats.peak_rss_kb << '\n';
  return 0;
}

void printUsage() {
  std::cout <<
      "ocean_archive — streaming glider attribution kernel\n\n"
      "Usage:\n"
      "  ocean_archive generate --root DIR [--seed N] [--baseline-docs N] [--target-kib K]\n"
      "  ocean_archive truth --input FILE --records FILE [--pending FILE]\n"
      "  ocean_archive process --input FILE --mode byte|half_label|utf8_break|burst_large|whole_document \\\n"
      "                        --records FILE [--pending FILE] [--stats FILE] [--seed N]\n"
      "  ocean_archive pending-check --input FILE --mode MODE --report FILE [--seed N]\n"
      "  ocean_archive edge-check --root DIR --report FILE\n"
      "  ocean_archive bench --input FILE --tier NAME --out FILE [--repeat N]\n";
}

}  // namespace

int main(int argc, char** argv) {
  try {
    ParsedArgs args = parseArgs(argc, argv);
    if (args.positional.empty() || args.positional[0] == "help" ||
        option(args, "help") == "true") {
      printUsage();
      return args.positional.empty() ? 0 : 0;
    }
    const std::string command = args.positional[0];
    if (command == "generate") return commandGenerate(args);
    if (command == "truth") return commandTruth(args);
    if (command == "process") return commandProcess(args);
    if (command == "pending-check") {
      std::string input = option(args, "input");
      std::string report = option(args, "report");
      ocean::ChunkMode mode;
      if (input.empty() || report.empty() ||
          !ocean::parseChunkMode(option(args, "mode", "byte"), mode)) {
        std::cerr << "pending-check requires --input --mode --report\n";
        return 2;
      }
      return ocean::runPendingCheck(input, mode, optionU64(args, "seed", 20261209), report);
    }
    if (command == "edge-check") {
      std::string root = option(args, "root", "build/acceptance");
      std::string report = option(args, "report");
      if (report.empty()) {
        std::cerr << "edge-check requires --report\n";
        return 2;
      }
      return ocean::runEdgeCheck(root, report);
    }
    if (command == "bench") {
      return ocean::runBench(option(args, "input"), option(args, "tier", "unknown"),
                              option(args, "out"), optionU64(args, "repeat", 3),
                              optionU64(args, "seed", 20261209));
    }
    std::cerr << "unknown command: " << command << '\n';
    printUsage();
    return 2;
  } catch (const std::exception& error) {
    std::cerr << "error: " << error.what() << '\n';
    return 1;
  }
}
