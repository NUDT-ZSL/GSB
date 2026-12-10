#include "segmentledger/ledger.hpp"

#include <algorithm>
#include <cerrno>
#include <cstdint>
#include <cstring>
#include <fcntl.h>
#include <sstream>
#include <sys/stat.h>
#include <unistd.h>

namespace segmentledger {

namespace {

uint32_t HashCode(uint32_t code) {
  uint64_t x = static_cast<uint64_t>(code) + 0x9e3779b97f4a7c15ULL;
  x = (x ^ (x >> 30)) * 0xbf58476d1ce4e5b9ULL;
  x = (x ^ (x >> 27)) * 0x94d049bb133111ebULL;
  x = x ^ (x >> 31);
  return static_cast<uint32_t>(x);
}

__int128 ParseI128(const std::string& text) {
  size_t position = 0;
  bool negative = false;
  if (position < text.size() && (text[position] == '-' || text[position] == '+')) {
    negative = text[position] == '-';
    ++position;
  }
  unsigned __int128 value = 0;
  for (; position < text.size(); ++position) {
    if (text[position] < '0' || text[position] > '9') {
      throw SegmentLedgerError("INVALID_INTEGER", "invalid signed integer: " + text);
    }
    value = value * 10 + static_cast<unsigned>(text[position] - '0');
  }
  return negative ? -static_cast<__int128>(value) : static_cast<__int128>(value);
}

std::string LocationJson(const Location& location) {
  if (!location.valid) return "null";
  std::ostringstream out;
  out << "{"
      << "\"batch_id\":\"" << JsonEscape(location.batch_id) << "\","
      << "\"path\":\"" << JsonEscape(location.path) << "\","
      << "\"batch_sequence\":" << location.batch_sequence << ','
      << "\"global_record_index\":" << location.global_record_index << ','
      << "\"record_index\":" << location.record_index << ','
      << "\"byte_offset\":" << location.byte_offset << '}';
  return out.str();
}

Location ParseLocation(const json::Value* value) {
  Location location;
  if (value == nullptr || value->type != json::Value::Type::Object) return location;
  location.valid = true;
  location.batch_id = value->Find("batch_id") ? value->At("batch_id").AsString() : "";
  location.path = value->Find("path") ? value->At("path").AsString() : "";
  location.batch_sequence = static_cast<uint64_t>(
      value->Find("batch_sequence") ? value->At("batch_sequence").AsInt(0) : 0);
  location.global_record_index = static_cast<uint64_t>(
      value->Find("global_record_index") ? value->At("global_record_index").AsInt(0) : 0);
  location.record_index = static_cast<uint64_t>(
      value->Find("record_index") ? value->At("record_index").AsInt(0) : 0);
  location.byte_offset = static_cast<uint64_t>(
      value->Find("byte_offset") ? value->At("byte_offset").AsInt(0) : 0);
  return location;
}

std::string SegmentJson(const SegmentAccumulator& segment) {
  std::ostringstream out;
  const SegmentDeclaration& declaration = segment.declaration;
  std::string coverage = segment.count == 0 ? "declared_empty"
                                           : (segment.count == 1 ? "single_record" : "observed");
  out << "    {"
      << "\"code\":" << declaration.code << ','
      << "\"name\":\"" << JsonEscape(declaration.name) << "\","
      << "\"kind\":\"" << JsonEscape(declaration.kind) << "\","
      << "\"declaration_index\":" << declaration.declaration_index << ','
      << "\"total_milli\":\"" << Int128ToString(segment.total_milli) << "\","
      << "\"total_value\":\"" << FormatFixedMilli(segment.total_milli) << "\","
      << "\"count\":" << segment.count << ','
      << "\"coverage\":\"" << coverage << "\","
      << "\"batch_count\":" << segment.batch_count << ','
      << "\"first_location\":" << LocationJson(segment.first_location) << ','
      << "\"last_location\":" << LocationJson(segment.last_location) << '}';
  return out.str();
}

std::string BatchJson(const BatchStat& batch) {
  std::ostringstream out;
  out << "{\"batch_id\":\"" << JsonEscape(batch.id) << "\","
      << "\"path\":\"" << JsonEscape(batch.path) << "\","
      << "\"batch_sequence\":" << batch.sequence << ','
      << "\"records\":" << batch.records << ','
      << "\"bytes\":" << batch.bytes << ','
      << "\"elapsed_ns\":" << batch.elapsed_ns << ','
      << "\"rss_kib\":" << batch.rss_kib << '}';
  return out.str();
}

}  // namespace

Ledger::Ledger(Declaration declaration) : declaration_(std::move(declaration)) {
  slots_.reserve(declaration_.segments.size());
  for (const SegmentDeclaration& segment : declaration_.segments) {
    SegmentAccumulator accumulator;
    accumulator.declaration = segment;
    slots_.push_back(std::move(accumulator));
  }

  size_t capacity = 16;
  while (capacity < slots_.size() * 2) capacity <<= 1;
  probe_table_.assign(capacity, -1);
  probe_mask_ = capacity - 1;
  for (size_t index = 0; index < slots_.size(); ++index) {
    size_t position = HashCode(slots_[index].declaration.code) & probe_mask_;
    while (probe_table_[position] != -1) position = (position + 1) & probe_mask_;
    probe_table_[position] = static_cast<int32_t>(index);
  }
}

int Ledger::FindSlot(uint32_t code) const {
  size_t position = HashCode(code) & probe_mask_;
  while (true) {
    int32_t index = probe_table_[position];
    if (index < 0) return -1;
    if (slots_[static_cast<size_t>(index)].declaration.code == code) return index;
    position = (position + 1) & probe_mask_;
  }
}

void Ledger::AddRecord(const Record& record, const Location& location) {
  int slot = FindSlot(record.segment_code);
  if (slot < 0) {
    throw SegmentLedgerError(
        "UNDECLARED_SEGMENT_CODE",
        "record at " + location.batch_id + "#" + std::to_string(location.record_index) +
            " uses segment code " + std::to_string(record.segment_code) +
            " absent from declaration " + declaration_.source_path);
  }
  SegmentAccumulator& segment = slots_[static_cast<size_t>(slot)];
  segment.total_milli += record.load_milli;
  ++segment.count;
  global_total_ += record.load_milli;
  if (!segment.has_last_batch || segment.last_batch_sequence != location.batch_sequence) {
    ++segment.batch_count;
    segment.last_batch_sequence = location.batch_sequence;
    segment.has_last_batch = true;
  }
  if (segment.count == 1) {
    segment.first_location = location;
    segment.last_location = location;
  } else {
    segment.last_location.valid = true;
    segment.last_location.batch_sequence = location.batch_sequence;
    segment.last_location.global_record_index = location.global_record_index;
    segment.last_location.record_index = location.record_index;
    segment.last_location.byte_offset = location.byte_offset;
    if (segment.last_location.batch_id != location.batch_id) {
      segment.last_location.batch_id = location.batch_id;
      segment.last_location.path = location.path;
    }
  }
}

BatchStat Ledger::ProcessBatch(const BatchInput& batch, uint64_t sequence) {
  struct FdGuard {
    int fd;
    ~FdGuard() {
      if (fd >= 0) ::close(fd);
    }
  };

  BatchStat stat;
  stat.id = batch.id;
  stat.path = batch.path;
  stat.sequence = sequence;

  int fd = ::open(batch.path.c_str(), O_RDONLY | O_CLOEXEC);
  if (fd < 0) {
    throw SegmentLedgerError("BATCH_OPEN_FAILED",
                             "cannot open batch " + batch.id + ": " + std::strerror(errno));
  }
  FdGuard guard{fd};

  struct stat file_stat {};
  if (::fstat(fd, &file_stat) != 0) {
    throw SegmentLedgerError("BATCH_STAT_FAILED",
                             "cannot stat batch " + batch.id + ": " + std::strerror(errno));
  }
  stat.bytes = static_cast<uint64_t>(file_stat.st_size);
  if (stat.bytes % kRecordSize != 0) {
    throw SegmentLedgerError("TRUNCATED_RECORD_FILE",
                             "batch " + batch.id + " size " + std::to_string(stat.bytes) +
                                 " is not a multiple of " + std::to_string(kRecordSize));
  }

  std::vector<uint8_t> buffer(65536);
  std::vector<uint8_t> pending;
  pending.reserve(buffer.size() + kRecordSize);
  uint64_t processed = 0;
  uint64_t start = NowNanoseconds();
  Location location;
  location.valid = true;
  location.batch_id = batch.id;
  location.path = batch.path;
  location.batch_sequence = sequence;

  while (true) {
    ssize_t read_count = ::read(fd, buffer.data(), buffer.size());
    if (read_count < 0) {
      if (errno == EINTR) continue;
      throw SegmentLedgerError("BATCH_READ_FAILED",
                               "cannot read batch " + batch.id + ": " + std::strerror(errno));
    }
    if (read_count == 0) break;
    pending.insert(pending.end(), buffer.data(), buffer.data() + read_count);

    size_t complete_bytes = (pending.size() / kRecordSize) * kRecordSize;
    for (size_t offset = 0; offset < complete_bytes; offset += kRecordSize) {
      uint64_t record_index = processed;
      uint64_t byte_offset = record_index * kRecordSize;
      Record record = DecodeRecord(pending.data() + offset, byte_offset);
      location.record_index = record_index;
      location.byte_offset = byte_offset;
      location.global_record_index = total_records_ + record_index;
      AddRecord(record, location);
      ++processed;
    }
    pending.erase(pending.begin(), pending.begin() + static_cast<std::ptrdiff_t>(complete_bytes));
  }

  if (!pending.empty()) {
    throw SegmentLedgerError("TRUNCATED_RECORD_FILE",
                             "batch " + batch.id + " ends with a partial record");
  }

  stat.records = processed;
  stat.elapsed_ns = NowNanoseconds() - start;
  stat.rss_kib = ReadCurrentRssKib();
  total_records_ += processed;
  return stat;
}

std::vector<BatchStat> Ledger::ProcessManifest(const Manifest& manifest) {
  std::vector<BatchStat> stats;
  stats.reserve(manifest.batches.size());
  for (size_t i = 0; i < manifest.batches.size(); ++i) {
    stats.push_back(ProcessBatch(manifest.batches[i], static_cast<uint64_t>(i)));
  }
  return stats;
}

std::string Ledger::ResultJson() const {
  std::vector<size_t> order = OrderedSegmentIndices(declaration_);
  uint64_t empty_count = 0;
  uint64_t observed_count = 0;
  std::vector<uint32_t> missing_codes;
  for (const SegmentAccumulator& segment : slots_) {
    if (segment.count == 0) {
      ++empty_count;
      missing_codes.push_back(segment.declaration.code);
    } else {
      ++observed_count;
    }
  }

  std::ostringstream out;
  out << "{\n"
      << "  \"schema\": \"segment-ledger-result/v1\",\n"
      << "  \"batch_set_id\": \"" << JsonEscape(declaration_.batch_set_id) << "\",\n"
      << "  \"declaration_path\": \"" << JsonEscape(declaration_.source_path) << "\",\n"
      << "  \"sort_rule\": \"" << JsonEscape(declaration_.sort_rule) << "\",\n"
      << "  \"load_scale\": " << declaration_.load_scale << ",\n"
      << "  \"totals\": {\n"
      << "    \"record_count\": " << total_records_ << ",\n"
      << "    \"global_count\": " << total_records_ << ",\n"
      << "    \"global_total_milli\": \"" << Int128ToString(global_total_) << "\",\n"
      << "    \"global_total_value\": \"" << FormatFixedMilli(global_total_) << "\"\n"
      << "  },\n"
      << "  \"segments\": [\n";
  for (size_t i = 0; i < order.size(); ++i) {
    out << SegmentJson(slots_[order[i]]);
    out << (i + 1 == order.size() ? "\n" : ",\n");
  }
  out << "  ],\n"
      << "  \"attribution\": {\n"
      << "    \"declared_segment_count\": " << slots_.size() << ",\n"
      << "    \"observed_segment_count\": " << observed_count << ",\n"
      << "    \"empty_segment_count\": " << empty_count << ",\n"
      << "    \"unique_segment_codes\": " << slots_.size() << ",\n"
      << "    \"duplicate_segment_codes\": 0,\n"
      << "    \"missing_declared_codes\": [";
  for (size_t i = 0; i < missing_codes.size(); ++i) {
    if (i) out << ", ";
    out << missing_codes[i];
  }
  out << "],\n"
      << "    \"undeclared_codes\": []\n"
      << "  },\n"
      << "  \"differences\": [],\n"
      << "  \"difference_count\": 0\n"
      << "}\n";
  return out.str();
}

std::string Ledger::StateJson() const {
  std::ostringstream out;
  out << "{\n"
      << "  \"schema\": \"segment-ledger-state/v1\",\n"
      << "  \"batch_set_id\": \"" << JsonEscape(declaration_.batch_set_id) << "\",\n"
      << "  \"total_records\": " << total_records_ << ",\n"
      << "  \"global_total_milli\": \"" << Int128ToString(global_total_) << "\",\n"
      << "  \"segments\": [\n";
  for (size_t i = 0; i < slots_.size(); ++i) {
    const SegmentAccumulator& segment = slots_[i];
    out << "    {"
        << "\"code\":" << segment.declaration.code << ','
        << "\"total_milli\":\"" << Int128ToString(segment.total_milli) << "\","
        << "\"count\":" << segment.count << ','
        << "\"batch_count\":" << segment.batch_count << ','
        << "\"last_batch_sequence\":" << (segment.has_last_batch
                                              ? static_cast<int64_t>(segment.last_batch_sequence)
                                              : -1)
        << ','
        << "\"first_location\":" << LocationJson(segment.first_location) << ','
        << "\"last_location\":" << LocationJson(segment.last_location) << '}';
    out << (i + 1 == slots_.size() ? "\n" : ",\n");
  }
  out << "  ]\n}\n";
  return out.str();
}

void Ledger::SaveState(const std::string& path) const { WriteFileAtomic(path, StateJson()); }

void Ledger::LoadState(const std::string& path) {
  json::Value root = json::Parse(ReadFileToString(path));
  if (root.Find("batch_set_id")) {
    std::string state_set = root.At("batch_set_id").AsString();
    if (!declaration_.batch_set_id.empty() && !state_set.empty() &&
        state_set != declaration_.batch_set_id) {
      throw SegmentLedgerError("STATE_BATCH_SET_MISMATCH",
                               "state batch set " + state_set + " does not match declaration " +
                                   declaration_.batch_set_id);
    }
  }
  total_records_ = static_cast<uint64_t>(root.At("total_records").AsInt(0));
  global_total_ = ParseI128(root.At("global_total_milli").AsString("0"));
  for (const json::Value& item : root.At("segments").AsArray()) {
    uint32_t code = static_cast<uint32_t>(item.At("code").AsInt());
    int slot = FindSlot(code);
    if (slot < 0) throw SegmentLedgerError("STATE_UNKNOWN_CODE", "state contains unknown code");
    SegmentAccumulator& segment = slots_[static_cast<size_t>(slot)];
    segment.total_milli = ParseI128(item.At("total_milli").AsString("0"));
    segment.count = static_cast<uint64_t>(item.At("count").AsInt(0));
    segment.batch_count = static_cast<uint64_t>(item.Find("batch_count")
                                                     ? item.At("batch_count").AsInt(0)
                                                     : 0);
    int64_t last_sequence = item.Find("last_batch_sequence")
                                ? item.At("last_batch_sequence").AsInt(-1)
                                : -1;
    segment.has_last_batch = last_sequence >= 0;
    segment.last_batch_sequence = static_cast<uint64_t>(std::max<int64_t>(0, last_sequence));
    segment.first_location = ParseLocation(item.Find("first_location"));
    segment.last_location = ParseLocation(item.Find("last_location"));
  }
}

ReconcileReport ReconcileCandidate(const Ledger& expected, const json::Value& candidate_root) {
  struct CandidateRow {
    __int128 total = 0;
    uint64_t count = 0;
    bool has_total = false;
    bool has_count = false;
    Location location;
  };
  std::map<uint32_t, CandidateRow> candidates;
  if (candidate_root.type == json::Value::Type::Object && candidate_root.Find("segments")) {
    for (const json::Value& item : candidate_root.At("segments").AsArray()) {
      uint32_t code = static_cast<uint32_t>(item.At("code").AsInt());
      CandidateRow row;
      if (item.Find("total_milli")) {
        const json::Value& total = item.At("total_milli");
        row.total = total.type == json::Value::Type::String
                        ? ParseI128(total.string_value)
                        : static_cast<__int128>(total.AsInt());
        row.has_total = true;
      }
      if (item.Find("count")) {
        row.count = static_cast<uint64_t>(item.At("count").AsInt());
        row.has_count = true;
      }
      row.location = ParseLocation(item.Find("location"));
      candidates[code] = row;
    }
  } else if (candidate_root.type == json::Value::Type::Object &&
             candidate_root.Find("entries")) {
    for (const json::Value& item : candidate_root.At("entries").AsArray()) {
      uint32_t code = static_cast<uint32_t>(item.At("segment_code").AsInt());
      CandidateRow row;
      if (item.Find("total_milli")) {
        row.total = ParseI128(item.At("total_milli").AsString("0"));
        row.has_total = true;
      }
      if (item.Find("count")) row.count = static_cast<uint64_t>(item.At("count").AsInt());
      row.location = ParseLocation(item.Find("location"));
      candidates[code] = row;
    }
  } else {
    throw SegmentLedgerError("CANDIDATE_INVALID",
                             "candidate JSON must contain segments[] or entries[]");
  }

  ReconcileReport report;
  for (const SegmentAccumulator& expected_segment : expected.segments()) {
    uint32_t code = expected_segment.declaration.code;
    auto found = candidates.find(code);
    SegmentDifference difference;
    difference.code = code;
    difference.name = expected_segment.declaration.name;
    difference.expected_total_milli = expected_segment.total_milli;
    difference.expected_count = expected_segment.count;
    difference.location = expected_segment.last_location.valid
                               ? expected_segment.last_location
                               : expected_segment.first_location;

    if (found == candidates.end()) {
      report.match = false;
      difference.direction = "missing_candidate_segment";
      difference.direction_label = "候选账目漏计该声明分段";
      difference.candidate_total_milli = 0;
      difference.candidate_count = 0;
      difference.difference_milli = -expected_segment.total_milli;
      difference.count_difference = -static_cast<int64_t>(expected_segment.count);
      report.differences.push_back(std::move(difference));
      continue;
    }

    const CandidateRow& candidate = found->second;
    difference.candidate_total_milli = candidate.has_total ? candidate.total : 0;
    difference.candidate_count = candidate.has_count ? candidate.count : 0;
    __int128 total_delta = difference.candidate_total_milli - expected_segment.total_milli;
    int64_t count_delta =
        static_cast<int64_t>(difference.candidate_count) -
        static_cast<int64_t>(expected_segment.count);
    difference.difference_milli = total_delta;
    difference.count_difference = count_delta;
    if (candidate.location.valid) difference.location = candidate.location;

    if (total_delta != 0 || count_delta != 0) {
      report.match = false;
      if (total_delta > 0) {
        difference.direction = "candidate_over_expected";
        difference.direction_label = "候选累计大于独立整段口径";
      } else if (total_delta < 0) {
        difference.direction = "candidate_under_expected";
        difference.direction_label = "候选累计小于独立整段口径";
      } else {
        difference.direction = "coverage_count_mismatch";
        difference.direction_label = "载荷累计一致但覆盖计数不一致";
      }
      report.differences.push_back(std::move(difference));
    }
  }

  for (const auto& [code, candidate] : candidates) {
    if (expected.FindSlot(static_cast<uint32_t>(code)) >= 0) continue;
    report.match = false;
    SegmentDifference difference;
    difference.code = static_cast<uint32_t>(code);
    difference.name = "UNDECLARED-" + std::to_string(code);
    difference.direction = "unexpected_candidate_segment";
    difference.direction_label = "候选包含声明集合之外的分段码";
    difference.expected_total_milli = 0;
    difference.candidate_total_milli = candidate.total;
    difference.difference_milli = candidate.total;
    difference.candidate_count = candidate.count;
    difference.location = candidate.location;
    report.differences.push_back(std::move(difference));
  }

  std::sort(report.differences.begin(), report.differences.end(),
            [](const SegmentDifference& left, const SegmentDifference& right) {
              if (left.location.valid != right.location.valid) return left.location.valid > right.location.valid;
              if (left.location.valid) {
                if (left.location.batch_sequence != right.location.batch_sequence)
                  return left.location.batch_sequence < right.location.batch_sequence;
                if (left.location.byte_offset != right.location.byte_offset)
                  return left.location.byte_offset < right.location.byte_offset;
              }
              return left.code < right.code;
            });
  return report;
}

std::string BuildReconcileJson(const Ledger& expected, const ReconcileReport& report) {
  std::ostringstream out;
  out << "{\n"
      << "  \"schema\": \"segment-ledger-reconcile/v1\",\n"
      << "  \"batch_set_id\": \"" << JsonEscape(expected.declaration().batch_set_id) << "\",\n"
      << "  \"overall_match\": " << (report.match ? "true" : "false") << ",\n"
      << "  \"difference_count\": " << report.differences.size() << ",\n"
      << "  \"differences\": [";
  for (size_t i = 0; i < report.differences.size(); ++i) {
    const SegmentDifference& difference = report.differences[i];
    if (i) out << ',';
    out << "\n    {\n"
        << "      \"segment_code\": " << difference.code << ",\n"
        << "      \"segment_name\": \"" << JsonEscape(difference.name) << "\",\n"
        << "      \"metric\": \"load_total_milli\",\n"
        << "      \"direction\": \"" << JsonEscape(difference.direction) << "\",\n"
        << "      \"direction_label\": \"" << JsonEscape(difference.direction_label) << "\",\n"
        << "      \"expected_total_milli\": \"" << Int128ToString(difference.expected_total_milli)
        << "\",\n"
        << "      \"candidate_total_milli\": \"" << Int128ToString(difference.candidate_total_milli)
        << "\",\n"
        << "      \"difference_milli\": \"" << Int128ToString(difference.difference_milli) << "\",\n"
        << "      \"difference_value\": \"" << FormatFixedMilli(difference.difference_milli)
        << "\",\n"
        << "      \"expected_count\": " << difference.expected_count << ",\n"
        << "      \"candidate_count\": " << difference.candidate_count << ",\n"
        << "      \"count_difference\": " << difference.count_difference << ",\n"
        << "      \"location\": " << LocationJson(difference.location) << "\n"
        << "    }";
  }
  if (!report.differences.empty()) out << '\n';
  out << "  ]\n}\n";
  return out.str();
}

std::string BuildBatchJsonl(const std::vector<BatchStat>& batches) {
  std::string output;
  for (const BatchStat& batch : batches) {
    output += BatchJson(batch);
    output.push_back('\n');
  }
  return output;
}

std::string BuildBatchSummaryJson(const std::vector<BatchStat>& batches, uint64_t peak_rss_kib) {
  uint64_t records = 0;
  uint64_t bytes = 0;
  uint64_t elapsed = 0;
  std::vector<uint64_t> latencies;
  latencies.reserve(batches.size());
  for (const BatchStat& batch : batches) {
    records += batch.records;
    bytes += batch.bytes;
    elapsed += batch.elapsed_ns;
    latencies.push_back(batch.elapsed_ns);
  }
  double elapsed_seconds = static_cast<double>(elapsed) / 1'000'000'000.0;
  std::ostringstream out;
  out << "{\n"
      << "  \"schema\": \"segment-ledger-batch-summary/v1\",\n"
      << "  \"batch_count\": " << batches.size() << ",\n"
      << "  \"total_records\": " << records << ",\n"
      << "  \"total_bytes\": " << bytes << ",\n"
      << "  \"total_elapsed_ns\": " << elapsed << ",\n"
      << "  \"throughput_records_per_second\": "
      << (elapsed_seconds > 0.0 ? static_cast<double>(records) / elapsed_seconds : 0.0) << ",\n"
      << "  \"throughput_mib_per_second\": "
      << (elapsed_seconds > 0.0 ? static_cast<double>(bytes) / elapsed_seconds / 1048576.0 : 0.0)
      << ",\n"
      << "  \"call_latency_ns\": {\n"
      << "    \"mean\": " << MeanDouble(latencies) << ",\n"
      << "    \"p50\": " << PercentileNearestRank(latencies, 0.50) << ",\n"
      << "    \"p95\": " << PercentileNearestRank(latencies, 0.95) << ",\n"
      << "    \"max\": " << PercentileNearestRank(latencies, 1.00) << "\n"
      << "  },\n"
      << "  \"process_peak_rss_kib\": " << peak_rss_kib << ",\n"
      << "  \"process_peak_rss_mib\": " << (static_cast<double>(peak_rss_kib) / 1024.0) << ",\n"
      << "  \"batches\": [\n";
  for (size_t i = 0; i < batches.size(); ++i) {
    out << "    " << BatchJson(batches[i]);
    if (i + 1 != batches.size()) out << ',';
    out << '\n';
  }
  out << "  ]\n}\n";
  return out.str();
}

}  // namespace segmentledger
