#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <map>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

#include "cnnet/generator.hpp"
#include "cnnet/json_writer.hpp"
#include "cnnet/parser.hpp"

namespace {

using cnnet::ArrivalMode;
using cnnet::DocumentOutcome;
using cnnet::DocumentRecord;
using cnnet::DocumentStatus;
using cnnet::ElementRecord;
using cnnet::GeneratorOptions;
using cnnet::ParserOptions;
using cnnet::PointRecord;
using cnnet::Range;
using cnnet::StreamIngestor;

struct Arguments {
  std::string command;
  std::map<std::string, std::string> values;
  std::set<std::string> flags;

  bool has(const std::string& key) const {
    return values.find(key) != values.end() || flags.find(key) != flags.end();
  }

  std::string value(const std::string& key,
                    const std::string& fallback = {}) const {
    const auto found = values.find(key);
    return found == values.end() ? fallback : found->second;
  }

  std::uint64_t u64(const std::string& key, std::uint64_t fallback) const {
    const std::string text = value(key);
    if (text.empty()) return fallback;
    return std::strtoull(text.c_str(), nullptr, 10);
  }

  double number(const std::string& key, double fallback) const {
    const std::string text = value(key);
    if (text.empty()) return fallback;
    return std::strtod(text.c_str(), nullptr);
  }
};

Arguments parse_arguments(int argc, char** argv) {
  Arguments args;
  if (argc < 2) return args;
  args.command = argv[1];
  for (int i = 2; i < argc; ++i) {
    const std::string token = argv[i];
    if (token.rfind("--", 0) != 0) {
      if (args.values.find("input") == args.values.end()) {
        args.values["input"] = token;
      }
      continue;
    }
    std::string key = token.substr(2);
    std::string value;
    const std::size_t eq = key.find('=');
    if (eq != std::string::npos) {
      value = key.substr(eq + 1);
      key.resize(eq);
    } else if (i + 1 < argc && std::string(argv[i + 1]).rfind("--", 0) != 0) {
      value = argv[++i];
    }
    if (value.empty()) {
      args.flags.insert(key);
    } else {
      args.values[key] = value;
    }
  }
  return args;
}

std::string schema_line(const std::string& schema) {
  return "{\"schema\":" + cnnet::json_quote(schema) + "}";
}

std::string format_double(double value, int precision = 6) {
  std::ostringstream out;
  out << std::fixed << std::setprecision(precision) << value;
  return out.str();
}

std::string percentile(std::vector<double> values, double q) {
  if (values.empty()) return "null";
  std::sort(values.begin(), values.end());
  const std::size_t index = static_cast<std::size_t>(
      std::min<double>(values.size() - 1.0,
                       std::ceil(q * static_cast<double>(values.size())) - 1.0));
  return format_double(values[index], 6);
}

std::string marker_line(std::uint64_t document, const ElementRecord& element) {
  return "{\"schema\":\"controlnet-marker-v1\",\"document\":" +
         std::to_string(document) +
         ",\"status\":\"accepted\",\"marker\":" +
         cnnet::element_json(element) + "}";
}

std::string point_line(const PointRecord& point) {
  return "{\"schema\":\"controlnet-point-v1\",\"point\":" +
         cnnet::point_json(point) + "}";
}

std::string edge_line(const cnnet::EdgeRecord& edge) {
  return "{\"schema\":\"controlnet-edge-v1\",\"edge\":" +
         cnnet::edge_json(edge) + "}";
}

void write_rejected(
    std::ostream& out, const DocumentRecord& document,
    const std::vector<ElementRecord>& partial_elements,
    const std::vector<PointRecord>& partial_points,
    const std::vector<cnnet::EdgeRecord>& partial_edges) {
  out << "{\"schema\":\"controlnet-rejection-v1\",\"document\":"
      << cnnet::document_json(document) << ",\"partial_markers\":[";
  for (std::size_t i = 0; i < partial_elements.size(); ++i) {
    if (i != 0) out << ',';
    out << cnnet::element_json(partial_elements[i]);
  }
  out << "],\"partial_points\":[";
  for (std::size_t i = 0; i < partial_points.size(); ++i) {
    if (i != 0) out << ',';
    out << cnnet::point_json(partial_points[i]);
  }
  out << "],\"partial_edges\":[";
  for (std::size_t i = 0; i < partial_edges.size(); ++i) {
    if (i != 0) out << ',';
    out << cnnet::edge_json(partial_edges[i]);
  }
  out << "]}\n";
}

void append_audit_summary(
    std::ostream& out, const std::string& input, ArrivalMode mode,
    const cnnet::IngestSummary& summary, const cnnet::PendingSummary& pending,
    const std::vector<DocumentRecord>& documents,
    const std::unordered_map<std::string, std::uint64_t>& identity_counts,
    const std::map<std::string, std::set<std::string>>& prefix_bindings,
    std::uint64_t dangling_edges, std::uint64_t point_edge_mismatches,
    std::uint64_t deferred_points_at_eof) {
  out << "{\"schema\":\"controlnet-ingest-audit-v1\",\"input\":"
      << cnnet::json_quote(input) << ",\"arrival\":"
      << cnnet::json_quote(cnnet::arrival_mode_name(mode))
      << ",\"input_bytes\":" << summary.input_bytes
      << ",\"documents\":" << summary.documents
      << ",\"accepted_documents\":" << summary.accepted_documents
      << ",\"rejected_documents\":" << summary.rejected_documents
      << ",\"elements\":" << summary.elements
      << ",\"points\":" << summary.points
      << ",\"edges\":" << summary.edges
      << ",\"zero_point_documents\":" << summary.zero_point_documents
      << ",\"single_marker_documents\":" << summary.single_marker_documents
      << ",\"leaf_only_documents\":" << summary.leaf_only_documents
      << ",\"rejection_cascade_errors\":" << summary.rejection_cascade_errors
      << ",\"dangling_edges\":" << dangling_edges
      << ",\"point_edge_mismatches\":" << point_edge_mismatches
      << ",\"deferred_points_at_eof\":" << deferred_points_at_eof
      << ",\"elapsed_ms\":" << format_double(summary.elapsed_ms)
      << ",\"throughput_mib_s\":" << format_double(summary.throughput_mib_s)
      << ",\"peak_rss_kib\":" << summary.peak_rss_kib
      << ",\"pending\":{\"boundaries\":" << pending.boundaries
      << ",\"opened\":" << pending.opened
      << ",\"resolved\":" << pending.resolved
      << ",\"unresolved\":" << pending.unresolved
      << ",\"duplicate_finalizations\":"
      << pending.duplicate_finalizations
      << ",\"lost\":" << pending.lost
      << ",\"pairs_truncated\":"
      << (pending.pairs_truncated ? "true" : "false")
      << ",\"unresolved_at_eof\":[";
  for (std::size_t i = 0; i < pending.unresolved_at_eof.size(); ++i) {
    if (i != 0) out << ',';
    out << cnnet::pending_fragment_json(pending.unresolved_at_eof[i]);
  }
  out << "]}";

  std::vector<std::pair<std::string, std::uint64_t>> identities(
      identity_counts.begin(), identity_counts.end());
  std::sort(identities.begin(), identities.end(),
            [](const auto& a, const auto& b) { return a.first < b.first; });
  out << ",\"identities\":[";
  for (std::size_t i = 0; i < identities.size(); ++i) {
    if (i != 0) out << ',';
    out << "{\"canonical_name\":" << cnnet::json_quote(identities[i].first)
        << ",\"count\":" << identities[i].second << '}';
  }
  out << "],\"prefix_bindings\":[";
  bool first_prefix = true;
  for (const auto& entry : prefix_bindings) {
    for (const auto& uri : entry.second) {
      if (!first_prefix) out << ',';
      first_prefix = false;
      out << "{\"prefix\":" << cnnet::json_quote(entry.first)
          << ",\"uri\":" << cnnet::json_quote(uri) << '}';
    }
  }
  out << "],\"document_outcomes\":[";
  for (std::size_t i = 0; i < documents.size(); ++i) {
    if (i != 0) out << ',';
    out << cnnet::document_json(documents[i]);
  }
  out << "]}\n";
}

int command_generate(const Arguments& args) {
  GeneratorOptions options;
  options.output_path = args.value("out");
  if (options.output_path.empty() && !args.value("input").empty()) {
    options.output_path = args.value("input");
  }
  if (options.output_path.empty()) {
    throw std::runtime_error("generate requires --out PATH");
  }
  options.manifest_path = args.value("manifest");
  options.seed = args.u64("seed", options.seed);
  options.scale = static_cast<int>(args.u64("scale", 1));
  options.minimum_bytes = args.u64("minimum-bytes", options.minimum_bytes);
  options.minimum_documents =
      args.u64("minimum-documents", options.minimum_documents);
  options.minimum_elements =
      args.u64("minimum-elements", options.minimum_elements);
  options.include_faults = !args.has("no-faults");
  const auto result = cnnet::generate_corpus(options);
  std::cout << "generated bytes=" << result.bytes
            << " documents=" << result.documents
            << " elements=" << result.elements
            << " points=" << result.points << " edges=" << result.edges
            << " faults=" << result.faults << "\n";
  return 0;
}

ParserOptions parser_options(const Arguments& args) {
  ParserOptions options;
  options.track_pending = !args.has("no-pending");
  options.emit_pending_trace = args.has("pending-trace");
  options.fixed_chunk_size =
      static_cast<std::size_t>(args.u64("chunk-size", 4096));
  options.pending_trace_limit =
      static_cast<std::size_t>(args.u64("pending-trace-limit", 200000));
  options.keep_partial_elements = !args.has("no-partial");
  return options;
}

int command_parse(const Arguments& args) {
  const std::string input = args.value("input");
  if (input.empty()) throw std::runtime_error("parse requires an input file");
  const ArrivalMode mode = cnnet::parse_arrival_mode(args.value("arrival", "burst"));
  const bool discard = args.has("discard");
  ParserOptions options = parser_options(args);

  std::ofstream markers;
  std::ofstream points;
  std::ofstream edges;
  std::ofstream lookup;
  std::ofstream documents;
  std::ofstream rejected;
  std::ofstream pending_trace;
  if (!discard) {
    const std::string markers_path = args.value("markers", args.value("out"));
    if (!markers_path.empty()) {
      markers.open(markers_path, std::ios::binary);
      if (!markers) throw std::runtime_error("cannot write " + markers_path);
      markers << schema_line("controlnet-markers-v1") << '\n';
    }
    const std::string points_path = args.value("points");
    if (!points_path.empty()) {
      points.open(points_path, std::ios::binary);
      if (!points) throw std::runtime_error("cannot write " + points_path);
      points << schema_line("controlnet-points-v1") << '\n';
    }
    const std::string edges_path = args.value("edges");
    if (!edges_path.empty()) {
      edges.open(edges_path, std::ios::binary);
      if (!edges) throw std::runtime_error("cannot write " + edges_path);
      edges << schema_line("controlnet-edges-v1") << '\n';
    }
    const std::string lookup_path = args.value("lookup");
    if (!lookup_path.empty()) {
      lookup.open(lookup_path, std::ios::binary);
      if (!lookup) throw std::runtime_error("cannot write " + lookup_path);
      lookup << "document\taccepted\tcode\tcanonical_name\tbegin\tend\tpath"
                "\tcontinued_by_document\trejection_reason\n";
    }
    const std::string documents_path = args.value("documents");
    if (!documents_path.empty()) {
      documents.open(documents_path, std::ios::binary);
      if (!documents) {
        throw std::runtime_error("cannot write " + documents_path);
      }
      documents << schema_line("controlnet-documents-v1") << '\n';
    }
    const std::string rejected_path = args.value("rejected");
    if (!rejected_path.empty()) {
      rejected.open(rejected_path, std::ios::binary);
      if (!rejected) throw std::runtime_error("cannot write " + rejected_path);
    }
    if (options.emit_pending_trace) {
      const std::string trace_path =
          args.value("pending-out", args.value("pending-trace"));
      if (!trace_path.empty()) {
        pending_trace.open(trace_path, std::ios::binary);
        if (!pending_trace) {
          throw std::runtime_error("cannot write " + trace_path);
        }
        pending_trace << schema_line("controlnet-pending-trace-v1") << '\n';
      }
    }
  }

  std::vector<DocumentRecord> all_documents;
  std::vector<PointRecord> deferred_points;
  std::unordered_map<std::string, std::uint64_t> identity_counts;
  std::map<std::string, std::set<std::string>> prefix_bindings;
  std::uint64_t dangling_edges = 0;
  std::uint64_t point_edge_mismatches = 0;
  std::uint64_t rejected_partial_points = 0;

  auto outcome_sink = [&](DocumentOutcome&& outcome) {
    const bool accepted = outcome.document.status == DocumentStatus::Accepted;
    if (accepted) {
      std::unordered_set<std::string> point_codes;
      point_codes.reserve(outcome.points.size() * 2 + 1);
      for (const auto& point : outcome.points) {
        point_codes.insert(point.code);
      }
      for (const auto& edge : outcome.edges) {
        if (!edge.from.empty() && point_codes.find(edge.from) == point_codes.end()) {
          ++dangling_edges;
        }
        if (!edge.to.empty() && point_codes.find(edge.to) == point_codes.end()) {
          ++dangling_edges;
        }
      }
      for (const auto& element : outcome.elements) {
        ++identity_counts[element.identity.canonical_name];
        prefix_bindings[element.identity.prefix].insert(
            element.identity.namespace_uri);
      }

      if (markers.is_open()) {
        for (const auto& element : outcome.elements) {
          markers << marker_line(outcome.document.document, element) << '\n';
        }
      }
      if (points.is_open()) {
        for (const auto& point : outcome.points) {
          points << point_line(point) << '\n';
        }
      }
      if (edges.is_open()) {
        for (const auto& edge : outcome.edges) {
          edges << edge_line(edge) << '\n';
        }
      }
      if (lookup.is_open()) {
        for (const auto& point : outcome.points) {
          lookup << point.source_document << '\t' << 1 << '\t' << point.code
                 << '\t' << point.canonical_name << '\t' << point.range.begin
                 << '\t' << point.range.end << '\t' << point.path << '\t'
                 << point.continued_by_document << '\t' << '\n';
        }
      }
      for (auto point : deferred_points) {
        point.continued_by_document = outcome.document.document;
        if (points.is_open()) points << point_line(point) << '\n';
        if (lookup.is_open()) {
          lookup << point.source_document << '\t' << 0 << '\t' << point.code
                 << '\t' << point.canonical_name << '\t' << point.range.begin
                 << '\t' << point.range.end << '\t' << point.path << '\t'
                 << point.continued_by_document << '\t'
                 << point.rejection_reason << '\n';
        }
      }
      deferred_points.clear();
    } else {
      rejected_partial_points += outcome.points.size();
      for (auto point : outcome.points) {
        deferred_points.push_back(std::move(point));
      }
      if (rejected.is_open()) {
        write_rejected(rejected, outcome.document, outcome.elements,
                       outcome.points, outcome.edges);
      }
    }
    all_documents.push_back(std::move(outcome.document));
  };

  auto pending_sink = [&](const cnnet::PendingSnapshot& snapshot) {
    if (!pending_trace.is_open()) return;
    pending_trace << "{\"boundary\":" << snapshot.boundary_offset
                  << ",\"active\":[";
    for (std::size_t i = 0; i < snapshot.active.size(); ++i) {
      if (i != 0) pending_trace << ',';
      pending_trace << cnnet::pending_fragment_json(snapshot.active[i]);
    }
    pending_trace << "]}\n";
  };

  const auto result =
      cnnet::run_file(input, mode, options, outcome_sink, pending_sink);

  std::uint64_t next_accepted = 0;
  for (auto it = all_documents.rbegin(); it != all_documents.rend(); ++it) {
    if (it->status == DocumentStatus::Accepted) {
      next_accepted = it->document;
    } else {
      it->next_accepted_document = next_accepted;
    }
  }
  for (auto& point : deferred_points) {
    point.continued_by_document = 0;
    if (points.is_open()) points << point_line(point) << '\n';
    if (lookup.is_open()) {
      lookup << point.source_document << '\t' << 0 << '\t' << point.code
             << '\t' << point.canonical_name << '\t' << point.range.begin
             << '\t' << point.range.end << '\t' << point.path << '\t' << 0
             << '\t' << point.rejection_reason << '\n';
    }
  }
  deferred_points.clear();

  if (documents.is_open()) {
    for (const auto& document : all_documents) {
      documents << cnnet::document_json(document) << '\n';
    }
  }

  std::ostringstream audit;
  append_audit_summary(audit, input, mode, result.summary, result.pending,
                       all_documents, identity_counts, prefix_bindings,
                       dangling_edges, point_edge_mismatches,
                       deferred_points.size());
  const std::string audit_path = args.value("audit");
  if (!audit_path.empty()) {
    std::ofstream out(audit_path, std::ios::binary);
    if (!out) throw std::runtime_error("cannot write " + audit_path);
    out << audit.str();
  }
  if (!args.has("quiet")) {
    if (audit_path.empty()) {
      std::cout << audit.str();
    } else {
      std::cout << "documents=" << result.summary.documents
                << " accepted=" << result.summary.accepted_documents
                << " rejected=" << result.summary.rejected_documents
                << " elements=" << result.summary.elements
                << " points=" << result.summary.points
                << " edges=" << result.summary.edges
                << " pending_opened=" << result.pending.opened
                << " pending_resolved=" << result.pending.resolved
                << " pending_unresolved=" << result.pending.unresolved
                << " rejected_partial_points=" << rejected_partial_points
                << "\n";
    }
  }
  return 0;
}

int command_bench(const Arguments& args) {
  const std::string input = args.value("input");
  if (input.empty()) throw std::runtime_error("bench requires an input file");
  const ArrivalMode mode =
      cnnet::parse_arrival_mode(args.value("arrival", "burst"));
  const std::uint64_t repeats = std::max<std::uint64_t>(1, args.u64("repeat", 5));
  ParserOptions options = parser_options(args);
  options.track_pending = false;
  options.keep_partial_elements = false;

  std::vector<double> docs_ms;
  cnnet::IngestSummary aggregate;
  std::uint64_t peak = 0;
  const auto started = std::chrono::steady_clock::now();
  for (std::uint64_t i = 0; i < repeats; ++i) {
    const auto result = cnnet::run_file(
        input, mode, options, [](DocumentOutcome&&) {}, {});
    aggregate.input_bytes += result.summary.input_bytes;
    aggregate.documents += result.summary.documents;
    aggregate.accepted_documents += result.summary.accepted_documents;
    aggregate.rejected_documents += result.summary.rejected_documents;
    aggregate.elements += result.summary.elements;
    aggregate.points += result.summary.points;
    aggregate.edges += result.summary.edges;
    peak = std::max(peak, result.summary.peak_rss_kib);
    docs_ms.insert(docs_ms.end(), result.summary.document_ms.begin(),
                   result.summary.document_ms.end());
  }
  const auto ended = std::chrono::steady_clock::now();
  const double elapsed_ms =
      std::chrono::duration<double, std::milli>(ended - started).count();
  const double throughput =
      elapsed_ms > 0.0
          ? (static_cast<double>(aggregate.input_bytes) / (1024.0 * 1024.0)) /
                (elapsed_ms / 1000.0)
          : 0.0;
  std::sort(docs_ms.begin(), docs_ms.end());
  const double max_doc = docs_ms.empty() ? 0.0 : docs_ms.back();

  std::ostringstream out;
  out << "{\"schema\":\"controlnet-bench-v1\",\"input\":"
      << cnnet::json_quote(input) << ",\"arrival\":"
      << cnnet::json_quote(cnnet::arrival_mode_name(mode))
      << ",\"repeat\":" << repeats << ",\"bytes_per_run\":"
      << (repeats == 0 ? 0 : aggregate.input_bytes / repeats)
      << ",\"documents_per_run\":"
      << (repeats == 0 ? 0 : aggregate.documents / repeats)
      << ",\"elements_per_run\":"
      << (repeats == 0 ? 0 : aggregate.elements / repeats)
      << ",\"elapsed_ms\":" << format_double(elapsed_ms)
      << ",\"throughput_mib_s\":" << format_double(throughput)
      << ",\"document_p50_ms\":" << percentile(docs_ms, 0.50)
      << ",\"document_p95_ms\":" << percentile(docs_ms, 0.95)
      << ",\"document_p99_ms\":" << percentile(docs_ms, 0.99)
      << ",\"document_max_ms\":" << format_double(max_doc)
      << ",\"peak_rss_kib\":" << peak << "}\n";

  const std::string path = args.value("out");
  if (!path.empty()) {
    std::ofstream file(path, std::ios::binary);
    if (!file) throw std::runtime_error("cannot write " + path);
    file << out.str();
  }
  std::cout << out.str();
  return 0;
}

int command_lookup(const Arguments& args) {
  const std::string index = args.value("index", args.value("lookup"));
  const std::string code = args.value("code");
  if (index.empty() || code.empty()) {
    throw std::runtime_error("lookup requires --index PATH --code CODE");
  }
  std::ifstream input(index);
  if (!input) throw std::runtime_error("cannot open " + index);
  std::string line;
  std::uint64_t matches = 0;
  while (std::getline(input, line)) {
    if (line.rfind("document\t", 0) == 0) continue;
    const std::size_t first = line.find('\t');
    if (first == std::string::npos) continue;
    const std::size_t second = line.find('\t', first + 1);
    if (second == std::string::npos) continue;
    const std::size_t third = line.find('\t', second + 1);
    if (third == std::string::npos) continue;
    if (line.substr(second + 1, third - second - 1) != code) continue;
    std::cout << line << '\n';
    ++matches;
  }
  if (matches == 0) {
    std::cerr << "no accepted or rejected control point matched " << code
              << "\n";
    return 1;
  }
  return 0;
}

int command_selftest() {
  const std::string text =
      "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
      "<n:controlNetwork xmlns:n=\"urn:gsb:control:network\" "
      "xmlns:s=\"urn:gsb:control:station\" 站=\"沪宁&amp;一站\">"
      "<s:测站 s:站名=\"沪宁&#x5B81;&amp;一站\"/>"
      "<n:控制点 code=\"CP-1\" 点号=\"CP-1\"/>"
      "<n:edge from=\"CP-1\" to=\"CP-1\" observation=\"123\"/>"
      "</n:controlNetwork>\n"
      "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
      "<b:controlNetwork xmlns:b=\"urn:gsb:control:network\" "
      "站=\"坏文档\"><b:controlPoint code=\"BAD\" 点号=\"BAD\">\n"
      "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
      "<c:controlNetwork xmlns:c=\"urn:gsb:control:network\" "
      "xmlns=\"\" 站=\"续接站\"><c:controlPoint code=\"CP-2\" "
      "点号=\"CP-2\"/></c:controlNetwork>\n";

  const auto path = std::filesystem::temp_directory_path() /
                    "controlnet-selftest-stream.xml";
  {
    std::ofstream out(path, std::ios::binary);
    out << text;
  }
  const char* modes[] = {"whole", "byte", "name", "utf8",
                         "attribute", "entity", "burst"};
  for (const char* mode_name : modes) {
    ParserOptions options;
    options.track_pending = true;
    options.keep_partial_elements = true;
    const auto result = cnnet::run_file(
        path.string(), cnnet::parse_arrival_mode(mode_name), options,
        [](DocumentOutcome&&) {}, {});
    if (result.summary.documents != 3 ||
        result.summary.accepted_documents != 2 ||
        result.summary.rejected_documents != 1 ||
        result.summary.elements != 8 || result.summary.points != 3 ||
        result.summary.edges != 1) {
      std::cerr << "selftest failed in mode " << mode_name
                << ": documents=" << result.summary.documents
                << " accepted=" << result.summary.accepted_documents
                << " rejected=" << result.summary.rejected_documents
                << " elements=" << result.summary.elements
                << " points=" << result.summary.points
                << " edges=" << result.summary.edges << "\n";
      return 1;
    }
  }
  std::filesystem::remove(path);
  std::cout << "controlnet selftest passed\n";
  return 0;
}

void print_usage() {
  std::cout
      << "controlnet generate --out FILE [--manifest FILE] [--scale 1|3]\n"
      << "controlnet parse --input FILE --arrival burst [--markers FILE]\n"
      << "                  [--documents FILE] [--points FILE] [--edges FILE]\n"
      << "                  [--lookup FILE] [--rejected FILE] [--audit FILE]\n"
      << "controlnet bench --input FILE [--repeat 5] [--out FILE]\n"
      << "controlnet lookup --index FILE --code CODE\n"
      << "controlnet selftest\n";
}

}  // namespace

int main(int argc, char** argv) {
  const Arguments args = parse_arguments(argc, argv);
  if (args.command.empty() || args.command == "--help" ||
      args.command == "help") {
    print_usage();
    return 0;
  }
  try {
    if (args.command == "generate") return command_generate(args);
    if (args.command == "parse" || args.command == "ingest") {
      return command_parse(args);
    }
    if (args.command == "bench" || args.command == "benchmark") {
      return command_bench(args);
    }
    if (args.command == "lookup" || args.command == "query") {
      return command_lookup(args);
    }
    if (args.command == "selftest") return command_selftest();
    print_usage();
    return 2;
  } catch (const std::exception& error) {
    std::cerr << "controlnet: " << error.what() << "\n";
    return 1;
  }
}
