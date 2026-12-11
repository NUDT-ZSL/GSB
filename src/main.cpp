#include "glacier/reachability.hpp"

#include <chrono>
#include <charconv>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <functional>
#include <iomanip>
#include <iostream>
#include <map>
#include <optional>
#include <sstream>
#include <string>
#include <string_view>
#include <unordered_set>
#include <vector>

namespace {

struct Arguments {
  std::string command;
  std::map<std::string, std::vector<std::string>> values;
  std::map<std::string, bool> flags;

  bool Has(std::string_view key) const {
    return values.find(std::string(key)) != values.end() ||
           flags.find(std::string(key)) != flags.end();
  }

  std::string One(std::string_view key, std::string fallback = {}) const {
    const auto it = values.find(std::string(key));
    if (it == values.end() || it->second.empty()) {
      return fallback;
    }
    return it->second.back();
  }

  std::vector<std::string> Many(std::string_view key) const {
    const auto it = values.find(std::string(key));
    return it == values.end() ? std::vector<std::string>{} : it->second;
  }
};

Arguments ParseArguments(int argc, char** argv) {
  Arguments arguments;
  if (argc > 1) {
    arguments.command = argv[1];
  }
  for (int i = 2; i < argc; ++i) {
    std::string token = argv[i];
    if (token.rfind("--", 0) != 0) {
      throw std::runtime_error("无法识别的位置参数: " + token);
    }
    token.erase(0, 2);
    const std::size_t equal = token.find('=');
    if (equal != std::string::npos) {
      const std::string key = token.substr(0, equal);
      arguments.values[key].push_back(token.substr(equal + 1));
      continue;
    }
    if (i + 1 < argc && std::string_view(argv[i + 1]).rfind("--", 0) != 0) {
      arguments.values[token].push_back(argv[++i]);
    } else {
      arguments.flags[token] = true;
    }
  }
  return arguments;
}

std::string Require(const Arguments& arguments, std::string_view key) {
  const std::string value = arguments.One(key);
  if (value.empty()) {
    throw std::runtime_error("缺少参数 --" + std::string(key));
  }
  return value;
}

std::uint64_t MiB(std::string_view key, const Arguments& arguments,
                  std::uint64_t fallback, std::uint64_t minimum = 1) {
  const std::string text = arguments.One(key);
  if (text.empty()) {
    return fallback;
  }
  std::uint64_t value = 0;
  const auto parsed =
      std::from_chars(text.data(), text.data() + text.size(), value);
  if (parsed.ec != std::errc{} || parsed.ptr != text.data() + text.size() ||
      value < minimum) {
    throw std::runtime_error("参数 --" + std::string(key) + " 必须是整数");
  }
  return value;
}

glacier::BuildOptions BuildOptionsFrom(const Arguments& arguments) {
  glacier::BuildOptions options;
  options.parse_displacements = !arguments.flags.contains("no-displacements");
  options.build_chain_labels = !arguments.flags.contains("no-chain-labels");
  options.label_budget_bytes =
      MiB("label-budget-mb", arguments, 64, 1) * 1024ULL * 1024ULL;
  options.query_cache_bytes =
      MiB("cache-mb", arguments, 32, 1) * 1024ULL * 1024ULL;
  return options;
}

std::unique_ptr<glacier::Kernel> LoadKernel(const Arguments& arguments) {
  const std::string segment_path = Require(arguments, "segments");
  const std::string displacement_path = arguments.One("displacements");
  const std::string cycle_path = arguments.One("cycles");
  glacier::BuildOptions options = BuildOptionsFrom(arguments);
  if (arguments.flags.contains("no-displacements")) {
    options.parse_displacements = false;
  }
  std::string error;
  auto kernel = glacier::Kernel::LoadFromFiles(
      segment_path, displacement_path, cycle_path, options, &error);
  if (!kernel) {
    throw std::runtime_error("建立判定内核失败: " + error);
  }
  return kernel;
}

std::string SanitizeLabel(std::string text) {
  for (char& ch : text) {
    if (!(ch >= 'a' && ch <= 'z') && !(ch >= 'A' && ch <= 'Z') &&
        !(ch >= '0' && ch <= '9') && ch != '-' && ch != '_' && ch != '.') {
      ch = '_';
    }
  }
  if (text.empty()) {
    text = "batch";
  }
  return text;
}

void WriteFile(const std::filesystem::path& path,
               const std::function<void(std::ostream&)>& writer) {
  std::ofstream output(path, std::ios::binary);
  if (!output) {
    throw std::runtime_error("无法写入: " + path.string());
  }
  writer(output);
  if (!output) {
    throw std::runtime_error("写入失败: " + path.string());
  }
}

void WriteBatchArtifacts(const glacier::BatchResult& result,
                         const std::filesystem::path& output_directory,
                         std::size_t sequence) {
  std::filesystem::create_directories(output_directory);
  std::ostringstream prefix_stream;
  prefix_stream << std::setw(5) << std::setfill('0') << sequence << '-'
                << SanitizeLabel(result.label);
  const std::string prefix = prefix_stream.str();
  WriteFile(output_directory / (prefix + ".summary.json"),
            [&](std::ostream& out) {
              glacier::WriteBatchSummaryJson(result, out);
            });
  WriteFile(output_directory / (prefix + ".ledger.tsv"),
            [&](std::ostream& out) {
              glacier::WriteBatchLedgerTsv(result, out);
            });
  WriteFile(output_directory / (prefix + ".settlement.tsv"),
            [&](std::ostream& out) {
              glacier::WritePairsTsv(result.settlement, out);
            });
  WriteFile(output_directory / (prefix + ".resample.tsv"),
            [&](std::ostream& out) {
              glacier::WritePairsTsv(result.resample, out);
            });
  WriteFile(output_directory / (prefix + ".invalid.tsv"),
            [&](std::ostream& out) {
              glacier::WritePairsTsv(result.invalid, out);
            });
}

std::string PairKey(const glacier::PairRecord& pair) {
  std::string key;
  key.reserve(pair.source_id.size() + pair.target_id.size() + 1);
  key.append(pair.source_id);
  key.push_back('\t');
  key.append(pair.target_id);
  return key;
}

void WriteUniquePairSetWithVerdict(
    const std::unordered_set<std::string>& keys,
    const std::filesystem::path& path, std::string_view verdict) {
  std::vector<std::string_view> sorted;
  sorted.reserve(keys.size());
  for (const std::string& key : keys) {
    sorted.emplace_back(key);
  }
  std::sort(sorted.begin(), sorted.end());
  WriteFile(path, [&](std::ostream& out) {
    out << "source\ttarget\tverdict\n";
    for (std::string_view key : sorted) {
      const std::size_t tab = key.find('\t');
      if (tab == std::string_view::npos) {
        continue;
      }
      out << key.substr(0, tab) << '\t' << key.substr(tab + 1) << '\t'
          << verdict << '\n';
    }
  });
}

void PrintStats(const glacier::Kernel& kernel, const Arguments& arguments) {
  const std::string out_path = arguments.One("out");
  if (out_path.empty()) {
    glacier::WriteBuildStatsJson(kernel, std::cout);
  } else {
    WriteFile(out_path, [&](std::ostream& out) {
      glacier::WriteBuildStatsJson(kernel, out);
    });
  }
}

int CommandBuild(const Arguments& arguments) {
  auto kernel = LoadKernel(arguments);
  const std::string output_path = arguments.One("out");
  if (output_path.empty()) {
    glacier::WriteBuildStatsJson(*kernel, std::cout);
  } else {
    std::error_code ec;
    if (std::filesystem::is_directory(output_path, ec)) {
      WriteFile(std::filesystem::path(output_path) / "build.json",
                [&](std::ostream& out) {
                  glacier::WriteBuildStatsJson(*kernel, out);
                });
      WriteFile(std::filesystem::path(output_path) / "cycles.json",
                [&](std::ostream& out) {
                  glacier::WriteCyclesJson(*kernel, out);
                });
    } else {
      WriteFile(output_path, [&](std::ostream& out) {
        glacier::WriteBuildStatsJson(*kernel, out);
      });
    }
  }

  std::vector<std::string> query_inputs = arguments.Many("query");
  for (const std::string& item : arguments.Many("queries")) {
    query_inputs.push_back(item);
  }
  if (query_inputs.empty()) {
    return 0;
  }
  const std::string artifacts_path =
      arguments.One("artifacts", arguments.One("out-dir", "artifacts/reach"));
  std::vector<std::filesystem::path> inputs;
  for (const std::string& item : query_inputs) {
    inputs.emplace_back(item);
  }
  std::string error;
  const auto batch_paths = glacier::ExpandBatchPaths(inputs, &error);
  if (!error.empty()) {
    throw std::runtime_error(error);
  }
  std::uint64_t total_queries = 0;
  std::uint64_t total_reachable = 0;
  std::uint64_t total_unreachable = 0;
  std::uint64_t total_invalid = 0;
  std::uint64_t settlement_items = 0;
  std::uint64_t resample_items = 0;
  std::uint64_t invalid_items = 0;
  std::unordered_set<std::string> unique_settlement;
  std::unordered_set<std::string> unique_resample;
  std::unordered_set<std::string> unique_invalid;
  for (std::size_t i = 0; i < batch_paths.size(); ++i) {
    const auto& path = batch_paths[i];
    glacier::BatchResult result =
        kernel->ProcessBatch(path, path.filename().string());
    total_queries += result.counters.queries;
    total_reachable += result.counters.reachable;
    total_unreachable += result.counters.unreachable;
    total_invalid += result.counters.invalid;
    settlement_items += result.settlement.size();
    resample_items += result.resample.size();
    invalid_items += result.invalid.size();
    for (const auto& pair : result.settlement) {
      unique_settlement.insert(PairKey(pair));
    }
    for (const auto& pair : result.resample) {
      unique_resample.insert(PairKey(pair));
    }
    for (const auto& pair : result.invalid) {
      unique_invalid.insert(PairKey(pair));
    }
    glacier::WriteBatchSummaryJson(result, std::cout);
    WriteBatchArtifacts(result, artifacts_path, i);
  }
  WriteUniquePairSetWithVerdict(
      unique_settlement, std::filesystem::path(artifacts_path) / "settlement.tsv",
      "reachable");
  WriteUniquePairSetWithVerdict(
      unique_resample, std::filesystem::path(artifacts_path) / "resample.tsv",
      "unreachable");
  WriteUniquePairSetWithVerdict(
      unique_invalid, std::filesystem::path(artifacts_path) / "invalid.tsv",
      "invalid");
  WriteFile(std::filesystem::path(artifacts_path) / "run-summary.json",
            [&](std::ostream& out) {
              out << "{\"batches\":" << batch_paths.size()
                  << ",\"queries\":" << total_queries
                  << ",\"reachable\":" << total_reachable
                  << ",\"unreachable\":" << total_unreachable
                  << ",\"invalid\":" << total_invalid
                  << ",\"settlement_items\":" << unique_settlement.size()
                  << ",\"resample_items\":" << unique_resample.size()
                  << ",\"invalid_items\":" << unique_invalid.size()
                  << ",\"settlement_occurrences\":" << settlement_items
                  << ",\"resample_occurrences\":" << resample_items
                  << ",\"invalid_occurrences\":" << invalid_items
                  << ",\"counts_consistent\":"
                  << ((total_reachable + total_unreachable + total_invalid ==
                       total_queries)
                          ? "true"
                          : "false")
                  << "}\n";
            });
  return 0;
}

int CommandBench(const Arguments& arguments) {
  auto kernel = LoadKernel(arguments);
  std::vector<std::filesystem::path> inputs;
  for (const std::string& item : arguments.Many("query")) {
    inputs.emplace_back(item);
  }
  for (const std::string& item : arguments.Many("queries")) {
    inputs.emplace_back(item);
  }
  if (inputs.empty()) {
    throw std::runtime_error("bench 至少需要一个 --query 文件或目录");
  }
  std::string error;
  const auto batch_paths = glacier::ExpandBatchPaths(inputs, &error);
  if (!error.empty()) {
    throw std::runtime_error(error);
  }
  glacier::TruthTable truth;
  const std::string truth_path = arguments.One("truth");
  if (!truth_path.empty()) {
    truth = glacier::ReadTruthTable(truth_path, &error);
    if (!error.empty()) {
      throw std::runtime_error(error);
    }
  }
  glacier::BenchOptions options;
  options.warmup_passes =
      static_cast<std::uint32_t>(MiB("warmup", arguments, 1, 0));
  options.measured_passes =
      static_cast<std::uint32_t>(MiB("passes", arguments, 3, 1));
  options.verify_truth = truth.records != 0;
  const glacier::BenchReport report =
      kernel->RunBenchmark(batch_paths, truth, options);
  const std::string out_path = arguments.One("out");
  if (out_path.empty()) {
    glacier::WriteBenchReportJson(report, std::cout);
  } else {
    WriteFile(out_path, [&](std::ostream& out) {
      glacier::WriteBenchReportJson(report, out);
    });
  }
  return report.mismatches == 0 ? 0 : 2;
}

int CommandQuery(const Arguments& arguments) {
  auto kernel = LoadKernel(arguments);
  const std::string source = Require(arguments, "source");
  const std::string target = Require(arguments, "target");
  const glacier::QueryAnswer answer = kernel->Query(source, target);
  std::cout << "{\"source\":\"" << glacier::JsonEscape(source)
            << "\",\"target\":\"" << glacier::JsonEscape(target)
            << "\",\"verdict\":\"" << glacier::VerdictName(answer.verdict)
            << "\",\"reason\":\"" << glacier::ReasonName(answer.reason)
            << "\",\"first_break\":";
  if (answer.first_break == UINT32_MAX) {
    std::cout << "null";
  } else {
    std::cout << '"' << glacier::JsonEscape(kernel->IdOf(answer.first_break))
              << '"';
  }
  std::cout << ",\"cycle_component\":";
  if (answer.cycle_component == UINT32_MAX) {
    std::cout << "null";
  } else {
    std::cout << answer.cycle_component;
  }
  std::cout << "}\n";
  return 0;
}

int CommandEvidence(const Arguments& arguments) {
  auto kernel = LoadKernel(arguments);
  const std::string id = Require(arguments, "id");
  const glacier::SegmentEvidence evidence = kernel->Evidence(id);
  std::cout << "{\"id\":\"" << glacier::JsonEscape(id)
            << "\",\"declared\":" << (evidence.declared ? "true" : "false")
            << ",\"segment_line\":" << evidence.line
            << ",\"blocked\":" << (evidence.blocked ? "true" : "false")
            << ",\"zero_weight\":"
            << (evidence.histogram_zero_weight ? "true" : "false")
            << ",\"missing\":" << (evidence.missing ? "true" : "false")
            << ",\"cyclic\":" << (evidence.cyclic ? "true" : "false")
            << ",\"has_valid_sample_mask\":"
            << (evidence.has_valid_sample_mask ? "true" : "false") << "}\n";
  return evidence.declared ? 0 : 1;
}

int CommandCycles(const Arguments& arguments) {
  auto kernel = LoadKernel(arguments);
  const std::string out_path = arguments.One("out");
  if (out_path.empty()) {
    glacier::WriteCyclesJson(*kernel, std::cout);
  } else {
    WriteFile(out_path, [&](std::ostream& out) {
      glacier::WriteCyclesJson(*kernel, out);
    });
  }
  return 0;
}

int CommandStats(const Arguments& arguments) {
  auto kernel = LoadKernel(arguments);
  PrintStats(*kernel, arguments);
  return 0;
}

int CommandServe(const Arguments& arguments) {
  auto kernel = LoadKernel(arguments);
  const std::string details_directory = arguments.One("details-dir");
  bool in_batch = false;
  std::string label;
  std::string batch_text;
  std::size_t sequence = 0;
  std::string line;
  while (std::getline(std::cin, line)) {
    if (!line.empty() && line.back() == '\r') {
      line.pop_back();
    }
    if (!in_batch) {
      if (line == "QUIT" || line == "EXIT") {
        break;
      }
      if (line == "STATS") {
        glacier::WriteBuildStatsJson(*kernel, std::cout);
        std::cout.flush();
        continue;
      }
      std::string_view view(line);
      if (view.rfind("BEGIN\t", 0) == 0) {
        label = std::string(view.substr(6));
      } else if (view.rfind("BEGIN ", 0) == 0) {
        label = std::string(view.substr(6));
      } else if (view.rfind("BATCH\t", 0) == 0) {
        label = std::string(view.substr(6));
      } else if (view.rfind("BATCH ", 0) == 0) {
        label = std::string(view.substr(6));
      } else if (line.empty()) {
        continue;
      } else {
        std::cout << "{\"error\":\"expected BEGIN before query rows\"}\n";
        std::cout.flush();
        continue;
      }
      in_batch = true;
      batch_text.clear();
      continue;
    }
    if (line == "END") {
      glacier::BatchResult result =
          kernel->ProcessBatchLines(batch_text, label, "<stdin>");
      glacier::WriteBatchSummaryJson(result, std::cout);
      std::cout.flush();
      if (!details_directory.empty()) {
        WriteBatchArtifacts(result, details_directory, sequence++);
      }
      in_batch = false;
      batch_text.clear();
      label.clear();
      continue;
    }
    batch_text.append(line);
    batch_text.push_back('\n');
  }
  if (in_batch) {
    glacier::BatchResult result =
        kernel->ProcessBatchLines(batch_text, label, "<stdin-eof>");
    glacier::WriteBatchSummaryJson(result, std::cout);
  }
  return 0;
}

void PrintUsage() {
  std::cerr
      << "用法:\n"
      << "  reachctl stats   --segments SEG.tsv [--displacements DISP.tsv] "
         "[--cycles CYCLES.tsv] [--out FILE]\n"
      << "  reachctl cycles  --segments SEG.tsv [--displacements DISP.tsv] "
         "[--cycles CYCLES.tsv] [--out FILE]\n"
      << "  reachctl query   --segments SEG.tsv [--displacements DISP.tsv] "
         "[--cycles CYCLES.tsv] --source A --target B\n"
      << "  reachctl evidence --segments SEG.tsv [--displacements DISP.tsv] "
         "[--cycles CYCLES.tsv] --id A\n"
      << "  reachctl build   --segments SEG.tsv [--displacements DISP.tsv] "
         "[--cycles CYCLES.tsv] [--query FILE|DIR]... [--out DIR]\n"
      << "  reachctl bench   --segments SEG.tsv [--displacements DISP.tsv] "
         "[--cycles CYCLES.tsv] --query FILE|DIR... [--truth FILE] "
         "[--warmup N] [--passes N] [--out FILE]\n"
      << "  reachctl serve   --segments SEG.tsv [--displacements DISP.tsv] "
         "[--cycles CYCLES.tsv] [--details-dir DIR]\n"
      << "\n常驻批次协议: BEGIN<TAB>label, 随后每行 source<TAB>target, END。\n";
}

}  // namespace

int main(int argc, char** argv) {
  try {
    const Arguments arguments = ParseArguments(argc, argv);
    if (arguments.command.empty() || arguments.command == "help" ||
        arguments.command == "--help" || arguments.command == "-h") {
      PrintUsage();
      return arguments.command.empty() ? 1 : 0;
    }
    if (arguments.command == "stats") {
      return CommandStats(arguments);
    }
    if (arguments.command == "cycles") {
      return CommandCycles(arguments);
    }
    if (arguments.command == "query") {
      return CommandQuery(arguments);
    }
    if (arguments.command == "evidence") {
      return CommandEvidence(arguments);
    }
    if (arguments.command == "build") {
      return CommandBuild(arguments);
    }
    if (arguments.command == "bench") {
      return CommandBench(arguments);
    }
    if (arguments.command == "serve") {
      return CommandServe(arguments);
    }
    PrintUsage();
    return 1;
  } catch (const std::exception& exception) {
    std::cerr << "error: " << exception.what() << '\n';
    return 1;
  }
}
