#include "gsb/generator.h"
#include "gsb/json.h"
#include "gsb/stream_parser.h"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace {

using Clock = std::chrono::steady_clock;

std::string read_text_file(const std::string& path) {
  std::ifstream input(path, std::ios::binary);
  if (!input) throw std::runtime_error("cannot open input: " + path);
  input.seekg(0, std::ios::end);
  const auto size = input.tellg();
  if (size < 0) throw std::runtime_error("cannot size input: " + path);
  input.seekg(0, std::ios::beg);
  std::string data(static_cast<std::size_t>(size), '\0');
  input.read(data.data(), static_cast<std::streamsize>(data.size()));
  if (!input && !input.eof()) throw std::runtime_error("cannot read input: " + path);
  return data;
}

void write_range(std::ostream& out, const gsb::ByteRange& range) {
  out << '[' << range.begin << ',' << range.end << ']';
}

void write_attributes(std::ostream& out,
                      const std::vector<gsb::Attribute>& attributes) {
  out << '[';
  for (std::size_t i = 0; i < attributes.size(); ++i) {
    if (i) out << ',';
    const auto& attribute = attributes[i];
    out << "{\"name\":" << gsb::json::escape(attribute.name)
        << ",\"value\":" << gsb::json::escape(attribute.value)
        << ",\"name_range\":";
    write_range(out, attribute.name_range);
    out << ",\"value_range\":";
    write_range(out, attribute.value_range);
    out << ",\"range\":";
    write_range(out, attribute.range);
    out << '}';
  }
  out << ']';
}

void write_segments(std::ostream& out,
                    const std::vector<gsb::TextSegment>& segments) {
  out << '[';
  for (std::size_t i = 0; i < segments.size(); ++i) {
    if (i) out << ',';
    const auto& segment = segments[i];
    out << "{\"category\":"
        << gsb::json::escape(segment.cdata ? "cdata"
                                           : gsb::to_string(segment.category))
        << ",\"content\":" << gsb::json::escape(segment.content)
        << ",\"start\":" << segment.range.begin
        << ",\"end\":" << segment.range.end
        << ",\"cdata\":" << gsb::json::boolean(segment.cdata) << '}';
  }
  out << ']';
}

void write_element(std::ostream& out, const gsb::Element& element) {
  out << "{\"type\":\"element\",\"doc\":" << element.doc_index
      << ",\"ordinal\":" << element.ordinal
      << ",\"path\":" << gsb::json::escape(element.path)
      << ",\"parent\":" << gsb::json::escape(element.parent_path)
      << ",\"name\":" << gsb::json::escape(element.name)
      << ",\"id\":" << gsb::json::escape(element.id)
      << ",\"has_id\":" << gsb::json::boolean(element.has_id)
      << ",\"duplicate_id\":" << gsb::json::boolean(element.duplicate_id)
      << ",\"id_occurrence\":" << element.id_occurrence
      << ",\"empty\":" << gsb::json::boolean(element.empty)
      << ",\"self_closing\":" << gsb::json::boolean(element.self_closing)
      << ",\"start\":" << element.range.begin
      << ",\"end\":" << element.range.end
      << ",\"start_tag_end\":" << element.start_tag_range.end
      << ",\"end_tag_start\":" << element.end_tag_range.begin
      << ",\"text\":" << gsb::json::escape(element.text)
      << ",\"tail\":" << gsb::json::escape(element.tail)
      << ",\"text_range\":";
  write_range(out, element.text_range);
  out << ",\"tail_range\":";
  write_range(out, element.tail_range);
  out << ",\"attributes\":";
  write_attributes(out, element.attributes);
  out << ",\"text_segments\":";
  write_segments(out, element.text_segments);
  out << ",\"tail_segments\":";
  write_segments(out, element.tail_segments);
  out << "}\n";
}

void write_canonical_element(std::ostream& out, const gsb::Element& element) {
  auto write_segments = [&](const std::vector<gsb::TextSegment>& segments) {
    out << '[';
    for (std::size_t i = 0; i < segments.size(); ++i) {
      if (i) out << ',';
      const auto& segment = segments[i];
      out << "[\""
          << (segment.cdata ? "cdata" : gsb::to_string(segment.category))
          << "\"," << gsb::json::escape(segment.content) << ','
          << segment.range.begin << ',' << segment.range.end << ','
          << gsb::json::boolean(segment.cdata) << ']';
    }
    out << ']';
  };
  out << "{\"type\":\"element\",\"doc\":" << element.doc_index
      << ",\"path\":" << gsb::json::escape(element.path)
      << ",\"name\":" << gsb::json::escape(element.name)
      << ",\"id\":" << gsb::json::escape(element.id)
      << ",\"duplicate_id\":" << gsb::json::boolean(element.duplicate_id)
      << ",\"id_occurrence\":" << element.id_occurrence
      << ",\"empty\":" << gsb::json::boolean(element.empty)
      << ",\"self_closing\":" << gsb::json::boolean(element.self_closing)
      << ",\"start\":" << element.range.begin
      << ",\"end\":" << element.range.end
      << ",\"text\":" << gsb::json::escape(element.text)
      << ",\"tail\":" << gsb::json::escape(element.tail)
      << ",\"text_range\":";
  write_range(out, element.text_range);
  out << ",\"tail_range\":";
  write_range(out, element.tail_range);
  out << ",\"attrs\":[";
  for (std::size_t i = 0; i < element.attributes.size(); ++i) {
    if (i) out << ',';
    out << '[' << gsb::json::escape(element.attributes[i].name) << ','
        << gsb::json::escape(element.attributes[i].value) << ']';
  }
  out << "],\"text_segments\":";
  write_segments(element.text_segments);
  out << ",\"tail_segments\":";
  write_segments(element.tail_segments);
  out << "}\n";
}

void write_text_records(std::ostream& out, const gsb::Element& element) {
  auto write_one = [&](const std::vector<gsb::TextSegment>& segments) {
    for (const auto& segment : segments) {
      out << "{\"type\":\"text\",\"doc\":" << element.doc_index
          << ",\"path\":" << gsb::json::escape(element.path)
          << ",\"category\":"
          << gsb::json::escape(segment.cdata
                                   ? "cdata"
                                   : gsb::to_string(segment.category))
          << ",\"content\":" << gsb::json::escape(segment.content)
          << ",\"start\":" << segment.range.begin
          << ",\"end\":" << segment.range.end
          << ",\"cdata\":" << gsb::json::boolean(segment.cdata) << "}\n";
    }
  };
  write_one(element.text_segments);
  write_one(element.tail_segments);
}

void write_reject(std::ostream& out, const gsb::Reject& reject) {
  out << "{\"type\":\"reject\",\"doc\":" << reject.doc_index
      << ",\"ordinal\":" << reject.ordinal
      << ",\"path\":" << gsb::json::escape(reject.path)
      << ",\"reason\":" << gsb::json::escape(gsb::to_string(reject.reason))
      << ",\"start\":" << reject.stopped.begin
      << ",\"end\":" << reject.stopped.end
      << ",\"detail\":" << gsb::json::escape(reject.detail) << "}\n";
}

void write_audit(std::ostream& out,
                 const std::vector<gsb::DocumentAudit>& documents) {
  out << "[\n";
  for (std::size_t i = 0; i < documents.size(); ++i) {
    if (i) out << ",\n";
    const auto& document = documents[i];
    out << "  {\"doc\":" << document.doc_index << ",\"status\":"
        << gsb::json::escape(gsb::to_string(document.status))
        << ",\"start\":" << document.range.begin
        << ",\"end\":" << document.range.end
        << ",\"root_only\":" << gsb::json::boolean(document.root_only)
        << ",\"elements\":" << document.element_count
        << ",\"rejected_elements\":" << document.rejected_element_count
        << ",\"rejects\":" << document.reject_count
        << ",\"resume_doc\":" << document.resume_doc_index
        << ",\"resume_path\":" << gsb::json::escape(document.resume_path)
        << ",\"reasons\":[";
    for (std::size_t j = 0; j < document.reasons.size(); ++j) {
      if (j) out << ',';
      out << gsb::json::escape(gsb::to_string(document.reasons[j]));
    }
    out << "]}";
  }
  out << "\n]\n";
}

struct ChunkPlan {
  std::vector<std::size_t> ends;
};

void add_cut(std::vector<std::size_t>& cuts, std::size_t value,
             std::size_t size) {
  if (value > 0 && value < size) cuts.push_back(value);
}

ChunkPlan make_chunk_plan(std::string_view data, const std::string& arrival,
                          std::size_t fixed_size) {
  ChunkPlan plan;
  const std::size_t n = data.size();
  if (arrival == "fixed") {
    for (std::size_t offset = fixed_size; offset < n; offset += fixed_size) {
      plan.ends.push_back(offset);
    }
    if (plan.ends.empty() || plan.ends.back() != n) plan.ends.push_back(n);
    return plan;
  }
  if (arrival == "byte") {
    for (std::size_t i = 1; i <= n; ++i) plan.ends.push_back(i);
    return plan;
  }
  if (arrival == "burst") {
    static constexpr std::size_t sizes[] = {
        64 * 1024, 3, 17 * 1024, 1, 96 * 1024, 7, 4 * 1024, 2};
    std::size_t offset = 0;
    std::size_t index = 0;
    while (offset < n) {
      const std::size_t length = sizes[index++ % (sizeof(sizes) / sizeof(sizes[0]))];
      offset = std::min(n, offset + length);
      plan.ends.push_back(offset);
    }
    return plan;
  }

  std::vector<std::size_t> cuts;
  if (arrival == "tag-mid" || arrival == "attr-quote") {
    std::size_t tag_count = 0;
    std::size_t i = 0;
    while (i < n) {
      const std::size_t lt = data.find('<', i);
      if (lt == std::string_view::npos) break;
      std::size_t j = lt + 1;
      char quote = 0;
      while (j < n) {
        const char ch = data[j];
        if (quote != 0) {
          if (ch == quote) quote = 0;
        } else if (ch == '"' || ch == '\'') {
          quote = ch;
        } else if (ch == '>') {
          break;
        }
        ++j;
      }
      if (j >= n) break;
      if ((++tag_count % 19) == 0) {
        if (arrival == "tag-mid") {
          add_cut(cuts, lt + (j - lt) / 2, n);
        } else {
          std::size_t k = lt;
          char q = 0;
          while (k <= j) {
            const char ch = data[k];
            if (q == 0 && (ch == '"' || ch == '\'')) {
              q = ch;
            } else if (q != 0 && ch == q) {
              q = 0;
            } else if (q != 0 && k + 1 < j && (k % 3) == 0) {
              add_cut(cuts, k + 1, n);
            }
            ++k;
          }
        }
      }
      i = j + 1;
    }
  } else if (arrival == "utf8") {
    std::size_t count = 0;
    for (std::size_t i = 0; i + 1 < n; ++i) {
      const unsigned char ch = static_cast<unsigned char>(data[i]);
      if ((ch & 0xC0) == 0xC0 && (++count % 5) == 0) {
        std::size_t length = 0;
        if ((ch & 0xE0) == 0xC0) length = 2;
        else if ((ch & 0xF0) == 0xE0) length = 3;
        else if ((ch & 0xF8) == 0xF0) length = 4;
        if (length > 1 && i + length <= n) add_cut(cuts, i + 1, n);
      }
    }
  } else {
    throw std::runtime_error("unknown arrival mode: " + arrival);
  }
  std::sort(cuts.begin(), cuts.end());
  cuts.erase(std::unique(cuts.begin(), cuts.end()), cuts.end());
  std::size_t previous = 0;
  for (std::size_t cut : cuts) {
    if (cut > previous) {
      plan.ends.push_back(cut);
      previous = cut;
    }
  }
  if (previous != n) plan.ends.push_back(n);
  return plan;
}

std::uint64_t peak_rss_kib() {
#if defined(__linux__)
  std::ifstream status("/proc/self/status");
  std::string line;
  while (std::getline(status, line)) {
    if (line.rfind("VmHWM:", 0) == 0) {
      const auto first = line.find_first_of("0123456789");
      if (first != std::string::npos) {
        return std::stoull(line.substr(first));
      }
    }
  }
#endif
  return 0;
}

int command_parse(int argc, char** argv) {
  std::string input;
  std::string output = "-";
  std::string audit;
  std::string arrival = "fixed";
  std::size_t chunk_size = 64 * 1024;
  bool discard = false;
  bool show_pending = false;
  bool canonical = false;
  for (int i = 2; i < argc; ++i) {
    const std::string arg = argv[i];
    if (arg == "--input" && i + 1 < argc) input = argv[++i];
    else if (arg == "--out" && i + 1 < argc) output = argv[++i];
    else if (arg == "--audit" && i + 1 < argc) audit = argv[++i];
    else if (arg == "--arrival" && i + 1 < argc) arrival = argv[++i];
    else if (arg == "--chunk-size" && i + 1 < argc)
      chunk_size = static_cast<std::size_t>(std::stoull(argv[++i]));
    else if (arg == "--discard") discard = true;
    else if (arg == "--pending") show_pending = true;
    else if (arg == "--canonical") canonical = true;
    else if (input.empty()) input = arg;
    else throw std::runtime_error("unknown parse argument: " + arg);
  }
  if (input.empty()) throw std::runtime_error("parse requires --input");
  if (chunk_size == 0) chunk_size = 64 * 1024;

  const std::string data = read_text_file(input);
  const bool byte_arrival = arrival == "byte";
  ChunkPlan plan;
  if (!byte_arrival) plan = make_chunk_plan(data, arrival, chunk_size);
  std::ofstream file_output;
  std::ostream* out = &std::cout;
  if (!discard && output != "-") {
    file_output.open(output, std::ios::binary | std::ios::trunc);
    if (!file_output) throw std::runtime_error("cannot open output: " + output);
    out = &file_output;
  }

  std::uint64_t elements = 0;
  std::uint64_t rejects = 0;
  gsb::StreamParser parser(
      {
          [&](const gsb::Element& element) {
            ++elements;
            if (!discard) {
              if (canonical) {
                write_canonical_element(*out, element);
              } else {
                write_element(*out, element);
                write_text_records(*out, element);
              }
            }
          },
          [&](const gsb::Reject& reject) {
            ++rejects;
            if (!discard) write_reject(*out, reject);
          },
          [](const gsb::DocumentAudit&) {},
      },
      {});
  auto feed_one = [&](std::string_view bytes, std::size_t absolute_end) {
    parser.feed(bytes);
    if (show_pending && !discard && absolute_end < data.size()) {
      for (const gsb::Pending& pending : parser.pending()) {
        *out << "{\"type\":\"pending\",\"doc\":" << pending.doc_index
             << ",\"path\":" << gsb::json::escape(pending.path)
             << ",\"phase\":" << gsb::json::escape(pending.phase)
             << ",\"start\":" << pending.range.begin
             << ",\"end\":" << pending.range.end << "}\n";
      }
    }
  };
  if (byte_arrival) {
    for (std::size_t offset = 0; offset < data.size(); ++offset) {
      feed_one(std::string_view(data).substr(offset, 1), offset + 1);
    }
  } else {
    std::size_t previous = 0;
    for (std::size_t end : plan.ends) {
      feed_one(std::string_view(data).substr(previous, end - previous), end);
      previous = end;
    }
  }
  parser.finish();
  if (!audit.empty()) {
    std::ofstream audit_output(audit, std::ios::binary | std::ios::trunc);
    if (!audit_output) throw std::runtime_error("cannot open audit: " + audit);
    write_audit(audit_output, parser.documents());
  }
  if (!discard && !canonical) {
    *out << "{\"type\":\"summary\",\"bytes\":" << data.size()
         << ",\"documents\":" << parser.documents().size()
         << ",\"elements\":" << elements << ",\"rejects\":" << rejects
         << "}\n";
  }
  return 0;
}

int command_generate(int argc, char** argv) {
  gsb::GeneratorOptions options;
  for (int i = 2; i < argc; ++i) {
    const std::string arg = argv[i];
    if (arg == "--out" && i + 1 < argc) options.output_path = argv[++i];
    else if (arg == "--audit" && i + 1 < argc) options.audit_path = argv[++i];
    else if (arg == "--scale" && i + 1 < argc)
      options.scale = std::stoi(argv[++i]);
    else if (arg == "--seed" && i + 1 < argc)
      options.seed = std::stoull(argv[++i]);
    else if (arg == "--minimum-bytes" && i + 1 < argc)
      options.minimum_bytes = std::stoull(argv[++i]);
    else if (arg == "--minimum-documents" && i + 1 < argc)
      options.minimum_documents = std::stoull(argv[++i]);
    else if (arg == "--minimum-elements" && i + 1 < argc)
      options.minimum_elements = std::stoull(argv[++i]);
    else if (arg == "--faults") options.include_syntax_faults = true;
    else throw std::runtime_error("unknown generate argument: " + arg);
  }
  const gsb::GeneratorResult result = gsb::generate_corpus(options);
  std::cout << "{\"ok\":true,\"bytes\":" << result.bytes
            << ",\"documents\":" << result.documents
            << ",\"elements\":" << result.elements
            << ",\"inject_faults\":" << result.inject_faults << "}\n";
  return 0;
}

struct BenchResult {
  double feed_seconds = 0;
  double wall_seconds = 0;
  std::vector<double> block_ms;
  std::uint64_t bytes = 0;
  std::uint64_t documents = 0;
  std::uint64_t elements = 0;
  std::uint64_t rejects = 0;
};

BenchResult run_bench(const std::string& path, std::size_t chunk_size,
                      int repeat) {
  std::ifstream input(path, std::ios::binary);
  if (!input) throw std::runtime_error("cannot open bench input: " + path);
  BenchResult result;
  std::vector<char> buffer(chunk_size);
  for (int run = 0; run < repeat; ++run) {
    if (run > 0) {
      input.clear();
      input.seekg(0, std::ios::beg);
    }
    gsb::StreamParser parser(
        {
            [&](const gsb::Element&) { ++result.elements; },
            [&](const gsb::Reject&) { ++result.rejects; },
            [&](const gsb::DocumentAudit&) { ++result.documents; },
        },
        {});
    const auto wall_begin = Clock::now();
    while (input) {
      input.read(buffer.data(), static_cast<std::streamsize>(buffer.size()));
      const std::streamsize got = input.gcount();
      if (got <= 0) break;
      const auto begin = Clock::now();
      parser.feed(std::string_view(buffer.data(), static_cast<std::size_t>(got)));
      const auto end = Clock::now();
      result.feed_seconds +=
          std::chrono::duration<double>(end - begin).count();
      if (result.block_ms.size() < 200000) {
        result.block_ms.push_back(
            std::chrono::duration<double, std::milli>(end - begin).count());
      }
      result.bytes += static_cast<std::uint64_t>(got);
    }
    parser.finish();
    const auto wall_end = Clock::now();
    result.wall_seconds +=
        std::chrono::duration<double>(wall_end - wall_begin).count();
  }
  return result;
}

double percentile(std::vector<double> values, double fraction) {
  if (values.empty()) return 0;
  std::sort(values.begin(), values.end());
  const std::size_t index = std::min(
      values.size() - 1,
      static_cast<std::size_t>(std::ceil(fraction * values.size())) - 1);
  return values[index];
}

int command_bench(int argc, char** argv) {
  std::string input;
  std::size_t chunk_size = 64 * 1024;
  int repeat = 1;
  for (int i = 2; i < argc; ++i) {
    const std::string arg = argv[i];
    if (arg == "--input" && i + 1 < argc) input = argv[++i];
    else if (arg == "--chunk-size" && i + 1 < argc)
      chunk_size = static_cast<std::size_t>(std::stoull(argv[++i]));
    else if (arg == "--repeat" && i + 1 < argc) repeat = std::stoi(argv[++i]);
    else if (arg == "--discard") {
    } else throw std::runtime_error("unknown bench argument: " + arg);
  }
  if (input.empty()) throw std::runtime_error("bench requires --input");
  if (chunk_size == 0) chunk_size = 64 * 1024;
  if (repeat < 1) repeat = 1;
  BenchResult result = run_bench(input, chunk_size, repeat);
  result.elements /= static_cast<std::uint64_t>(repeat);
  result.documents /= static_cast<std::uint64_t>(repeat);
  result.rejects /= static_cast<std::uint64_t>(repeat);
  const double mib = static_cast<double>(result.bytes) / (1024.0 * 1024.0);
  const double throughput = mib / std::max(1e-9, result.feed_seconds);
  const double wall_throughput = mib / std::max(1e-9, result.wall_seconds);
  std::cout << "{\"bytes\":" << result.bytes
            << ",\"documents\":" << result.documents
            << ",\"elements\":" << result.elements
            << ",\"rejects\":" << result.rejects
            << ",\"chunks\":" << result.block_ms.size()
            << ",\"repeat\":" << repeat
            << ",\"feed_seconds\":" << result.feed_seconds
            << ",\"wall_seconds\":" << result.wall_seconds
            << ",\"throughput_mib_s\":" << throughput
            << ",\"wall_throughput_mib_s\":" << wall_throughput
            << ",\"p50_ms\":" << percentile(result.block_ms, 0.50)
            << ",\"p99_ms\":" << percentile(result.block_ms, 0.99)
            << ",\"max_ms\":"
            << (result.block_ms.empty()
                    ? 0.0
                    : *std::max_element(result.block_ms.begin(),
                                        result.block_ms.end()))
            << ",\"peak_rss_mib\":"
            << (static_cast<double>(peak_rss_kib()) / 1024.0) << "}\n";
  return 0;
}

int command_selftest() {
  const std::string sample =
      "<?xml version=\"1.0\"?><root id=\"r\">A<item id=\"1\" mask=\"x<y>\"/>"
      "T<item id=\"1\">in<sub/>tail</item><!--c--><empty></empty></root>";
  const gsb::ParseResult result = gsb::parse_stream(sample, 1);
  if (result.elements.size() != 5 || result.documents.size() != 1 ||
      !result.elements[1].duplicate_id || !result.elements[2].empty ||
      result.elements[1].tail != "T") {
    std::cerr << "selftest failed\n";
    return 1;
  }
  std::cout << "{\"ok\":true,\"elements\":" << result.elements.size() << "}\n";
  return 0;
}

}  // namespace

int main(int argc, char** argv) {
  try {
    if (argc < 2) {
      std::cerr << "usage: gsb <parse|generate|bench|selftest> ...\n";
      return 2;
    }
    const std::string command = argv[1];
    if (command == "parse") return command_parse(argc, argv);
    if (command == "generate") return command_generate(argc, argv);
    if (command == "bench") return command_bench(argc, argv);
    if (command == "selftest") return command_selftest();
    std::cerr << "unknown command: " << command << "\n";
    return 2;
  } catch (const std::exception& error) {
    std::cerr << "gsb: " << error.what() << "\n";
    return 1;
  }
}
