#include "ocean/checks.hpp"

#include "ocean/json_sink.hpp"
#include "ocean/reference.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <fstream>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace ocean {
namespace {

std::string identityJson(const PendingIdentity& p) {
  std::ostringstream out;
  out << "{\"object_id\":" << p.object_id << ",\"doc_index\":" << p.doc_index
      << ",\"depth\":" << p.depth << ",\"key_start\":" << p.key_token.start
      << ",\"key_end\":" << p.key_token.end << ",\"open_offset\":" << p.open_offset << '}';
  return out.str();
}

bool identityLess(const PendingIdentity& a, const PendingIdentity& b) {
  if (a.doc_index != b.doc_index) return a.doc_index < b.doc_index;
  if (a.open_offset != b.open_offset) return a.open_offset < b.open_offset;
  if (a.depth != b.depth) return a.depth < b.depth;
  if (a.key_token.start != b.key_token.start) return a.key_token.start < b.key_token.start;
  if (a.key_token.end != b.key_token.end) return a.key_token.end < b.key_token.end;
  return a.object_id < b.object_id;
}

bool identityEqual(const PendingIdentity& a, const PendingIdentity& b) {
  return a.object_id == b.object_id && a.doc_index == b.doc_index && a.depth == b.depth &&
         a.key_token.start == b.key_token.start && a.key_token.end == b.key_token.end &&
         a.key_content.start == b.key_content.start &&
         a.key_content.end == b.key_content.end && a.open_offset == b.open_offset;
}

std::string recordBrief(const ObjectRecord& r) {
  std::ostringstream out;
  out << "{doc=" << r.doc_index << ",depth=" << r.depth
      << ",key=[" << r.key_token.start << "," << r.key_token.end << ")"
      << ",open=" << r.open_offset << ",close="
      << (r.end_type == EndType::MatchedBrace ? std::to_string(r.close_offset) : std::string("null"))
      << ",end=" << endTypeName(r.end_type) << ",role=" << r.key_role << '}';
  return out.str();
}

bool recordEqual(const ObjectRecord& a, const ObjectRecord& b) {
  return a.object_id == b.object_id && a.doc_index == b.doc_index && a.depth == b.depth &&
         a.key_token.start == b.key_token.start && a.key_token.end == b.key_token.end &&
         a.key_content.start == b.key_content.start && a.key_content.end == b.key_content.end &&
         a.open_offset == b.open_offset && a.close_offset == b.close_offset &&
         a.end_type == b.end_type && a.key_raw == b.key_raw && a.key_text == b.key_text &&
         a.key_path == b.key_path && a.key_role == b.key_role;
}

bool pendingViewEqual(const PendingView& a, const PendingView& b) {
  return a.object_id == b.object_id && a.doc_index == b.doc_index && a.depth == b.depth &&
         a.key_token.start == b.key_token.start && a.key_token.end == b.key_token.end &&
         a.key_content.start == b.key_content.start && a.key_content.end == b.key_content.end &&
         a.open_offset == b.open_offset && a.key_raw == b.key_raw && a.key_text == b.key_text &&
         a.key_path == b.key_path && a.key_role == b.key_role;
}

bool offsetSanity(const ObjectRecord& r, uint64_t size) {
  if (r.key_token.start > r.key_token.end || r.key_token.end > size) return false;
  if (r.key_content.start > r.key_content.end || r.key_content.end > size) return false;
  if (r.open_offset >= size) return false;
  if (r.end_type == EndType::MatchedBrace) {
    if (r.close_offset >= size || r.close_offset < r.open_offset) return false;
  }
  return true;
}

class VectorRecordSink final : public AccountSink {
 public:
  std::vector<ObjectRecord> records;
  void emit(const ObjectRecord& record) override { records.push_back(record); }
};

void writeTextFile(const std::string& path, const std::string& text) {
  std::ofstream output(path, std::ios::binary | std::ios::trunc);
  if (!output) throw std::runtime_error("cannot write report: " + path);
  output << text;
}

}  // namespace

int runPendingCheck(const std::string& input_path, ChunkMode mode, uint64_t seed,
                   const std::string& report_path) {
  const std::string bytes = readFileBinary(input_path);
  ReferenceResult truth = parseWholeStream(bytes);

  std::vector<const ObjectRecord*> by_open;
  by_open.reserve(truth.records.size());
  for (const auto& record : truth.records) by_open.push_back(&record);
  std::sort(by_open.begin(), by_open.end(), [](const ObjectRecord* a, const ObjectRecord* b) {
    if (a->open_offset != b->open_offset) return a->open_offset < b->open_offset;
    return a->object_id < b->object_id;
  });

  ChunkScheduler scheduler = ChunkScheduler::forPath(input_path, mode, seed);
  std::ifstream input(input_path, std::ios::binary);
  if (!input) throw std::runtime_error("cannot open pending check input: " + input_path);

  CountingSink counting_sink;
  StreamingAttributor kernel(counting_sink);

  struct OracleActive {
    PendingIdentity identity;
    EndType end_type;
    uint64_t close_offset;
  };
  std::vector<OracleActive> active;
  std::vector<PendingIdentity> actual;
  std::vector<PendingIdentity> expected;
  std::string chunk;
  uint64_t position = 0;
  std::size_t open_index = 0;
  uint64_t boundaries = 0;
  uint64_t mismatches = 0;
  std::string first_errors;

  while (position < scheduler.totalBytes()) {
    std::size_t length = scheduler.nextLength(position, &input);
    if (length == 0) break;
    chunk.resize(length);
    input.read(chunk.data(), static_cast<std::streamsize>(length));
    if (!input && input.gcount() != static_cast<std::streamsize>(length)) {
      throw std::runtime_error("short read in pending check");
    }
    kernel.feed(chunk.data(), length);
    position += length;
    ++boundaries;

    while (open_index < by_open.size() && by_open[open_index]->open_offset < position) {
      const ObjectRecord& record = *by_open[open_index++];
      active.push_back({
          PendingIdentity{record.object_id, record.doc_index, record.depth,
                          record.key_token, record.key_content, record.open_offset},
          record.end_type, record.close_offset});
    }
    active.erase(std::remove_if(active.begin(), active.end(),
                                [position](const OracleActive& item) {
                                  return item.end_type == EndType::MatchedBrace &&
                                         item.close_offset < position;
                                }),
                 active.end());

    expected.clear();
    for (const auto& item : active) expected.push_back(item.identity);
    kernel.collectPendingIdentities(actual);

    std::vector<PendingIdentity> actual_sorted = actual;
    std::vector<PendingIdentity> expected_sorted = expected;
    std::sort(actual_sorted.begin(), actual_sorted.end(), identityLess);
    std::sort(expected_sorted.begin(), expected_sorted.end(), identityLess);
    if (actual_sorted.size() != expected_sorted.size() ||
        !std::equal(actual_sorted.begin(), actual_sorted.end(), expected_sorted.begin(),
                    identityEqual)) {
      ++mismatches;
      if (mismatches <= 10) {
        first_errors += "{\"boundary\":" + std::to_string(position) +
                        ",\"actual_count\":" + std::to_string(actual_sorted.size()) +
                        ",\"expected_count\":" + std::to_string(expected_sorted.size()) +
                        ",\"actual\":";
        first_errors += "[";
        for (std::size_t i = 0; i < actual_sorted.size(); ++i) {
          if (i) first_errors += ',';
          first_errors += identityJson(actual_sorted[i]);
        }
        first_errors += "],\"expected\":[";
        for (std::size_t i = 0; i < expected_sorted.size(); ++i) {
          if (i) first_errors += ',';
          first_errors += identityJson(expected_sorted[i]);
        }
        first_errors += "]},\n";
      }
    }
  }

  kernel.finish();
  bool pass = mismatches == 0 && !kernel.hasError();
  std::ostringstream report;
  report << "{\n"
         << "  \"command\": \"pending-check\",\n"
         << "  \"input\": " << jsonQuote(input_path) << ",\n"
         << "  \"mode\": " << jsonQuote(chunkModeName(mode)) << ",\n"
         << "  \"seed\": " << seed << ",\n"
         << "  \"input_bytes\": " << bytes.size() << ",\n"
         << "  \"boundaries_checked\": " << boundaries << ",\n"
         << "  \"truth_records\": " << truth.records.size() << ",\n"
         << "  \"pending_mismatches\": " << mismatches << ",\n"
         << "  \"kernel_error\": " << jsonQuote(kernel.error()) << ",\n"
         << "  \"first_mismatches\": [" << (first_errors.empty() ? "" : "\n" + first_errors)
         << (first_errors.empty() ? "" : "  ") << "],\n"
         << "  \"pass\": " << (pass ? "true" : "false") << "\n"
         << "}\n";
  writeTextFile(report_path, report.str());
  std::cout << "pending-check " << chunkModeName(mode) << ' ' << input_path
            << " boundaries=" << boundaries << " mismatches=" << mismatches << '\n';
  return pass ? 0 : 1;
}

namespace {

struct EdgeCaseResult {
  std::string name;
  std::string mode;
  uint64_t bytes = 0;
  std::size_t truth_records = 0;
  std::size_t actual_records = 0;
  std::size_t record_differences = 0;
  std::size_t pending_differences = 0;
  bool closed_prefix = false;
  bool offset_sanity = false;
  std::string errors;
};

EdgeCaseResult checkFileCase(const std::string& name, const std::string& path,
                            ChunkMode mode, uint64_t seed) {
  EdgeCaseResult result;
  result.name = name;
  result.mode = chunkModeName(mode);
  std::string bytes = readFileBinary(path);
  result.bytes = bytes.size();
  ReferenceResult truth = parseWholeStream(bytes);
  result.truth_records = truth.records.size();

  VectorRecordSink sink;
  std::vector<PendingView> pending;
  PipelineStats stats = runFilePipeline(path, mode, seed, &sink, "", &pending, false);
  result.actual_records = sink.records.size();
  (void)stats;

  std::size_t differences = 0;
  std::string errors;
  std::size_t common = std::min(sink.records.size(), truth.records.size());
  for (std::size_t i = 0; i < common; ++i) {
    if (!recordEqual(sink.records[i], truth.records[i])) {
      ++differences;
      if (errors.size() < 4000) {
        errors += "index " + std::to_string(i) + " actual=" + recordBrief(sink.records[i]) +
                  " truth=" + recordBrief(truth.records[i]) + "\n";
      }
    }
  }
  differences += std::abs(static_cast<long long>(sink.records.size()) -
                          static_cast<long long>(truth.records.size()));
  result.record_differences = differences;

  std::size_t pending_diffs = 0;
  common = std::min(pending.size(), truth.pending.size());
  for (std::size_t i = 0; i < common; ++i) {
    if (!pendingViewEqual(pending[i], truth.pending[i])) ++pending_diffs;
  }
  pending_diffs += std::abs(static_cast<long long>(pending.size()) -
                             static_cast<long long>(truth.pending.size()));
  result.pending_differences = pending_diffs;

  std::size_t truth_closed = 0;
  for (const auto& record : truth.records) {
    if (record.end_type == EndType::MatchedBrace) ++truth_closed;
  }
  bool prefix_ok = sink.records.size() >= truth_closed;
  for (std::size_t i = 0; i < truth_closed && prefix_ok; ++i) {
    if (sink.records[i].end_type != EndType::MatchedBrace ||
        !recordEqual(sink.records[i], truth.records[i])) {
      prefix_ok = false;
    }
  }
  result.closed_prefix = prefix_ok;

  bool sanity = true;
  for (const auto& record : sink.records) sanity = sanity && offsetSanity(record, bytes.size());
  for (const auto& view : pending) {
    sanity = sanity && view.key_token.end <= bytes.size() && view.open_offset < bytes.size();
  }
  result.offset_sanity = sanity;
  result.errors = errors;
  return result;
}

EdgeCaseResult checkZeroAndWhole(const std::string& root_dir) {
  EdgeCaseResult result;
  result.name = "zero_chunks_and_whole_document";
  result.mode = "explicit_zero_plus_whole";

  std::string zero_bytes = readFileBinary(root_dir + "/zero_source.stream");
  result.bytes = zero_bytes.size();
  ReferenceResult truth_zero = parseWholeStream(zero_bytes);
  VectorRecordSink zero_sink;
  StreamingAttributor zero_kernel(zero_sink);
  zero_kernel.feed(nullptr, 0);
  std::size_t pos = 0;
  uint32_t group = 0;
  while (pos < zero_bytes.size()) {
    zero_kernel.feed("", 0);
    std::size_t length = std::min<std::size_t>(zero_bytes.size() - pos, 1 + (group % 7));
    zero_kernel.feed(zero_bytes.data() + pos, length);
    pos += length;
    ++group;
    zero_kernel.feed(nullptr, 0);
    if (group % 3 == 0) zero_kernel.feed("", 0);
  }
  zero_kernel.feed("", 0);
  zero_kernel.finish();

  std::string whole_bytes = readFileBinary(root_dir + "/one_document.stream");
  ReferenceResult truth_whole = parseWholeStream(whole_bytes);
  VectorRecordSink whole_sink;
  StreamingAttributor whole_kernel(whole_sink);
  whole_kernel.feed(whole_bytes.data(), whole_bytes.size());
  whole_kernel.finish();

  std::size_t differences = 0;
  std::string errors;
  auto compare = [&](const char* label, const std::vector<ObjectRecord>& actual,
                     const std::vector<ObjectRecord>& expected) {
    std::size_t common = std::min(actual.size(), expected.size());
    for (std::size_t i = 0; i < common; ++i) {
      if (!recordEqual(actual[i], expected[i])) {
        ++differences;
        if (errors.size() < 4000) {
          errors += std::string(label) + " index " + std::to_string(i) + " actual=" +
                    recordBrief(actual[i]) + " truth=" + recordBrief(expected[i]) + "\n";
        }
      }
    }
    differences += std::abs(static_cast<long long>(actual.size()) -
                            static_cast<long long>(expected.size()));
  };
  compare("zero", zero_sink.records, truth_zero.records);
  compare("whole", whole_sink.records, truth_whole.records);

  bool prefix = true;
  const std::vector<std::pair<const std::vector<ObjectRecord>*,
                              const std::vector<ObjectRecord>*>> prefix_pairs = {
      {&zero_sink.records, &truth_zero.records},
      {&whole_sink.records, &truth_whole.records}};
  for (const auto& pair : prefix_pairs) {
    std::size_t closed = 0;
    for (const auto& record : *pair.second) {
      if (record.end_type == EndType::MatchedBrace) ++closed;
    }
    if (pair.first->size() < closed) prefix = false;
    for (std::size_t i = 0; i < closed && prefix; ++i) {
      if ((*pair.first)[i].end_type != EndType::MatchedBrace ||
          !recordEqual((*pair.first)[i], (*pair.second)[i])) {
        prefix = false;
      }
    }
  }

  bool sanity = true;
  for (const auto& record : zero_sink.records) sanity = sanity && offsetSanity(record, zero_bytes.size());
  for (const auto& record : whole_sink.records) sanity = sanity && offsetSanity(record, whole_bytes.size());

  result.truth_records = truth_zero.records.size() + truth_whole.records.size();
  result.actual_records = zero_sink.records.size() + whole_sink.records.size();
  result.record_differences = differences;
  result.closed_prefix = prefix;
  result.offset_sanity = sanity;
  result.errors = errors;
  return result;
}

std::string edgeResultJson(const EdgeCaseResult& r) {
  std::ostringstream out;
  out << "    {\n"
      << "      \"name\": " << jsonQuote(r.name) << ",\n"
      << "      \"mode\": " << jsonQuote(r.mode) << ",\n"
      << "      \"input_bytes\": " << r.bytes << ",\n"
      << "      \"truth_records\": " << r.truth_records << ",\n"
      << "      \"actual_records\": " << r.actual_records << ",\n"
      << "      \"record_differences\": " << r.record_differences << ",\n"
      << "      \"pending_differences\": " << r.pending_differences << ",\n"
      << "      \"closed_prefix\": " << (r.closed_prefix ? "true" : "false") << ",\n"
      << "      \"offset_sanity\": " << (r.offset_sanity ? "true" : "false") << ",\n"
      << "      \"errors\": " << jsonQuote(r.errors) << "\n"
      << "    }";
  return out.str();
}

}  // namespace

int runEdgeCheck(const std::string& root_dir, const std::string& report_path) {
  std::vector<EdgeCaseResult> results;
  const uint64_t seed = 20261209;

  struct CaseFile {
    std::string label;
    std::string file;
    ChunkMode mode;
  };
  std::vector<CaseFile> cases = {
      {"unexpected_eof/byte", root_dir + "/unexpected_eof.stream", ChunkMode::Byte},
      {"unexpected_eof/half_label", root_dir + "/unexpected_eof.stream", ChunkMode::HalfLabel},
      {"unexpected_eof/utf8_break", root_dir + "/unexpected_eof.stream", ChunkMode::Utf8Break},
      {"unexpected_eof/burst_large", root_dir + "/unexpected_eof.stream", ChunkMode::BurstLarge},
      {"marker_prefix_eof/all_byte", root_dir + "/marker_prefix_eof.stream", ChunkMode::Byte},
      {"marker_prefix_eof/all_half", root_dir + "/marker_prefix_eof.stream", ChunkMode::HalfLabel},
      {"marker_prefix_eof/all_utf8", root_dir + "/marker_prefix_eof.stream", ChunkMode::Utf8Break},
      {"marker_prefix_eof/all_burst", root_dir + "/marker_prefix_eof.stream", ChunkMode::BurstLarge},
      {"missing_marker/byte", root_dir + "/missing_marker.stream", ChunkMode::Byte},
      {"missing_marker/half_label", root_dir + "/missing_marker.stream", ChunkMode::HalfLabel},
      {"missing_marker/utf8_break", root_dir + "/missing_marker.stream", ChunkMode::Utf8Break},
      {"missing_marker/burst_large", root_dir + "/missing_marker.stream", ChunkMode::BurstLarge},
      {"one_document/whole", root_dir + "/one_document.stream", ChunkMode::WholeDocument},
      {"one_document/byte", root_dir + "/one_document.stream", ChunkMode::Byte},
  };
  for (const auto& test : cases) {
    results.push_back(checkFileCase(test.label, test.file, test.mode, seed));
  }
  results.push_back(checkZeroAndWhole(root_dir));

  uint64_t total_differences = 0;
  bool all_pass = true;
  for (const auto& result : results) {
    total_differences += result.record_differences + result.pending_differences;
    all_pass = all_pass && result.record_differences == 0 && result.pending_differences == 0 &&
               result.closed_prefix && result.offset_sanity;
    std::cout << "edge " << result.name << " diffs=" << result.record_differences
              << " pending=" << result.pending_differences << " prefix="
              << (result.closed_prefix ? "ok" : "BAD") << '\n';
  }

  std::ostringstream report;
  report << "{\n  \"command\": \"edge-check\",\n  \"root\": " << jsonQuote(root_dir)
         << ",\n  \"case_count\": " << results.size() << ",\n"
         << "  \"total_differences\": " << total_differences << ",\n"
         << "  \"pass\": " << (all_pass ? "true" : "false") << ",\n"
         << "  \"cases\": [\n";
  for (std::size_t i = 0; i < results.size(); ++i) {
    report << edgeResultJson(results[i]);
    if (i + 1 != results.size()) report << ',';
    report << '\n';
  }
  report << "  ]\n}\n";
  writeTextFile(report_path, report.str());
  return all_pass ? 0 : 1;
}

}  // namespace ocean
