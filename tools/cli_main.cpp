#include "segmentledger/generator.hpp"
#include "segmentledger/json.hpp"
#include "segmentledger/ledger.hpp"
#include "segmentledger/model.hpp"

#include <cstdlib>
#include <filesystem>
#include <iostream>
#include <string>
#include <unordered_map>
#include <vector>

namespace {

struct ParsedArgs {
  std::vector<std::string> positional;
  std::unordered_map<std::string, std::string> options;
};

ParsedArgs ParseArgs(int argc, char** argv) {
  ParsedArgs parsed;
  for (int i = 2; i < argc; ++i) {
    std::string argument = argv[i];
    if (argument.rfind("--", 0) == 0) {
      std::string key_value = argument.substr(2);
      size_t equals = key_value.find('=');
      std::string key = equals == std::string::npos ? key_value : key_value.substr(0, equals);
      std::string value;
      if (equals != std::string::npos) {
        value = key_value.substr(equals + 1);
      } else if (i + 1 < argc && std::string(argv[i + 1]).rfind("--", 0) != 0) {
        value = argv[++i];
      }
      parsed.options[key] = value;
    } else {
      parsed.positional.push_back(argument);
    }
  }
  return parsed;
}

std::string Option(const ParsedArgs& args, const std::string& key,
                   const std::string& fallback = "") {
  auto found = args.options.find(key);
  return found == args.options.end() ? fallback : found->second;
}

void PrintUsage() {
  std::cerr <<
      "Usage:\n"
      "  segment_ledger gen-corpus <out-dir> [seed]\n"
      "  segment_ledger aggregate --declaration <decl.json> --manifest <manifest.json>"
      " [--out result.json] [--batch-summary batches.jsonl] [--summary-out summary.json]\n"
      "  segment_ledger process --declaration <decl.json> --batch-id <id> --input <batch.bin>"
      " --state <state.json> [--out batch-result.json]\n"
      "  segment_ledger seal --declaration <decl.json> --state <state.json> --out final.json\n"
      "  segment_ledger reconcile --declaration <decl.json> --manifest <manifest.json>"
      " --candidate <candidate.json> --out diffs.json\n";
}

int RunGenerate(const ParsedArgs& args) {
  std::string output = Option(args, "out");
  if (output.empty() && !args.positional.empty()) output = args.positional[0];
  if (output.empty()) throw segmentledger::SegmentLedgerError("USAGE", "missing output directory");
  uint64_t seed = 20261210ULL;
  std::string seed_text = Option(args, "seed");
  if (seed_text.empty() && args.positional.size() >= 2) seed_text = args.positional[1];
  if (!seed_text.empty()) seed = static_cast<uint64_t>(std::stoull(seed_text));
  segmentledger::GenerateCorpus(output, seed);
  std::cout << "generated deterministic corpus under " << output << " seed=" << seed << '\n';
  return 0;
}

int RunAggregate(const ParsedArgs& args) {
  std::string declaration_path = Option(args, "declaration");
  std::string manifest_path = Option(args, "manifest");
  if (declaration_path.empty() || manifest_path.empty()) {
    throw segmentledger::SegmentLedgerError("USAGE", "--declaration and --manifest are required");
  }
  segmentledger::Declaration declaration = segmentledger::LoadDeclaration(declaration_path);
  segmentledger::Manifest manifest = segmentledger::LoadManifest(manifest_path);
  segmentledger::Ledger ledger(std::move(declaration));
  std::vector<segmentledger::BatchStat> stats = ledger.ProcessManifest(manifest);
  std::string result = ledger.ResultJson();
  std::string output_path = Option(args, "out");
  if (output_path.empty()) {
    std::cout << result;
  } else {
    segmentledger::WriteFileAtomic(output_path, result);
  }
  std::string batch_summary = Option(args, "batch-summary");
  if (!batch_summary.empty()) {
    segmentledger::WriteFileAtomic(batch_summary, segmentledger::BuildBatchJsonl(stats));
  }
  std::string summary_out = Option(args, "summary-out");
  if (!summary_out.empty()) {
    segmentledger::WriteFileAtomic(
        summary_out, segmentledger::BuildBatchSummaryJson(stats, segmentledger::ReadPeakRssKib()));
  }
  if (!output_path.empty()) {
    std::cout << "aggregate ok records=" << ledger.total_records()
              << " segments=" << ledger.segments().size() << " out=" << output_path << '\n';
  }
  return 0;
}

int RunProcess(const ParsedArgs& args) {
  std::string declaration_path = Option(args, "declaration");
  std::string batch_id = Option(args, "batch-id");
  std::string input_path = Option(args, "input");
  std::string state_path = Option(args, "state");
  std::string output_path = Option(args, "out");
  uint64_t batch_sequence = 0;
  std::string sequence_text = Option(args, "batch-sequence");
  if (!sequence_text.empty()) batch_sequence = static_cast<uint64_t>(std::stoull(sequence_text));
  if (declaration_path.empty() || batch_id.empty() || input_path.empty() || state_path.empty()) {
    throw segmentledger::SegmentLedgerError(
        "USAGE", "--declaration, --batch-id, --input and --state are required");
  }
  segmentledger::Declaration declaration = segmentledger::LoadDeclaration(declaration_path);
  segmentledger::Ledger ledger(std::move(declaration));
  if (std::filesystem::exists(state_path)) ledger.LoadState(state_path);
  segmentledger::BatchInput batch{batch_id, input_path, 0};
  segmentledger::BatchStat stat = ledger.ProcessBatch(batch, batch_sequence);
  ledger.SaveState(state_path);

  std::string batch_line = segmentledger::BuildBatchJsonl({stat});
  if (!batch_line.empty() && batch_line.back() == '\n') batch_line.pop_back();
  std::string wrapper =
      "{\n  \"schema\": \"segment-ledger-process/v1\",\n"
      "  \"batch\": " + batch_line + ",\n"
      "  \"process_peak_rss_kib\": " + std::to_string(segmentledger::ReadPeakRssKib()) +
      ",\n  \"ledger\": " + ledger.ResultJson() + "}\n";
  if (output_path.empty()) std::cout << wrapper;
  else segmentledger::WriteFileAtomic(output_path, wrapper);
  return 0;
}

int RunSeal(const ParsedArgs& args) {
  std::string declaration_path = Option(args, "declaration");
  std::string state_path = Option(args, "state");
  std::string output_path = Option(args, "out");
  if (declaration_path.empty() || state_path.empty() || output_path.empty()) {
    throw segmentledger::SegmentLedgerError("USAGE", "--declaration, --state and --out are required");
  }
  segmentledger::Declaration declaration = segmentledger::LoadDeclaration(declaration_path);
  segmentledger::Ledger ledger(std::move(declaration));
  ledger.LoadState(state_path);
  segmentledger::WriteFileAtomic(output_path, ledger.ResultJson());
  std::cout << "seal ok records=" << ledger.total_records() << " out=" << output_path << '\n';
  return 0;
}

int RunReconcile(const ParsedArgs& args) {
  std::string declaration_path = Option(args, "declaration");
  std::string manifest_path = Option(args, "manifest");
  std::string candidate_path = Option(args, "candidate");
  std::string output_path = Option(args, "out");
  if (declaration_path.empty() || manifest_path.empty() || candidate_path.empty()) {
    throw segmentledger::SegmentLedgerError(
        "USAGE", "--declaration, --manifest and --candidate are required");
  }
  segmentledger::Declaration declaration = segmentledger::LoadDeclaration(declaration_path);
  segmentledger::Manifest manifest = segmentledger::LoadManifest(manifest_path);
  segmentledger::Ledger expected(std::move(declaration));
  expected.ProcessManifest(manifest);
  segmentledger::json::Value candidate =
      segmentledger::json::Parse(segmentledger::ReadFileToString(candidate_path));
  segmentledger::ReconcileReport report = segmentledger::ReconcileCandidate(expected, candidate);
  std::string report_json = segmentledger::BuildReconcileJson(expected, report);
  if (output_path.empty()) std::cout << report_json;
  else segmentledger::WriteFileAtomic(output_path, report_json);
  return report.match ? 0 : 3;
}

}  // namespace

int main(int argc, char** argv) {
  if (argc < 2) {
    PrintUsage();
    return 4;
  }
  ParsedArgs args = ParseArgs(argc, argv);
  try {
    std::string command = argv[1];
    if (command == "gen-corpus") return RunGenerate(args);
    if (command == "aggregate") return RunAggregate(args);
    if (command == "process") return RunProcess(args);
    if (command == "seal") return RunSeal(args);
    if (command == "reconcile") return RunReconcile(args);
    if (command == "help" || command == "--help" || command == "-h") {
      PrintUsage();
      return 0;
    }
    std::cerr << "unknown command: " << command << '\n';
    PrintUsage();
    return 4;
  } catch (const segmentledger::SegmentLedgerError& error) {
    std::cerr << "error[" << error.code() << "]: " << error.what() << '\n';
    return 2;
  } catch (const std::exception& error) {
    std::cerr << "error: " << error.what() << '\n';
    return 2;
  }
}
