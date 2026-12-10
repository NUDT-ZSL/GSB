#include "phyto/parser.hpp"

#include <algorithm>
#include <atomic>
#include <cerrno>
#include <charconv>
#include <cmath>
#include <cstdlib>
#include <fstream>
#include <limits>
#include <mutex>
#include <sstream>
#include <thread>
#include <unordered_map>
#include <unordered_set>

namespace phyto {
namespace {

enum class Field {
  Station,
  Voyage,
  Category,
  Bin,
  Length,
  Count,
  Duplicate,
  Missing,
  LengthVersion,
  Unknown
};

struct Interner {
  std::unordered_map<std::string, std::uint32_t> ids;
  std::vector<std::string>* names = nullptr;

  std::uint32_t intern(const std::string& value) {
    const auto it = ids.find(value);
    if (it != ids.end()) return it->second;
    const auto id = static_cast<std::uint32_t>(names->size());
    ids.emplace(value, id);
    names->push_back(value);
    return id;
  }
};

std::string lower_ascii(std::string value) {
  std::transform(value.begin(), value.end(), value.begin(),
                 [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
  return value;
}

std::string normalize_key(const std::string& value) {
  std::string out;
  out.reserve(value.size());
  for (unsigned char c : value) {
    if (c == '_' || c == '-' || c == ' ' || c == '\t' || c == '\r' || c == '\n' ||
        c == '/' || c == '\\') {
      continue;
    }
    out.push_back(static_cast<char>(std::tolower(c)));
  }
  return out;
}

Field field_from_name(const std::string& original) {
  const std::string key = normalize_key(original);
  if (key == "station" || key == "stationid" || key == "stationno" ||
      key == "stationnumber" || key == "site" || key == "siteid" ||
      key == "站编号" || key == "站位" || key == "站点" || key == "采样站") {
    return Field::Station;
  }
  if (key == "voyage" || key == "voyageid" || key == "voyageno" ||
      key == "voyageseq" || key == "voyagesequence" || key == "cruise" ||
      key == "cruiseid" || key == "航次" || key == "航次序号" || key == "航次编号") {
    return Field::Voyage;
  }
  if (key == "category" || key == "categorylabel" || key == "taxon" ||
      key == "class" || key == "label" || key == "类别" || key == "类别标签" ||
      key == "浮游生物类别") {
    return Field::Category;
  }
  if (key == "lengthbin" || key == "bin" || key == "sequencebin" ||
      key == "sequencelengthbin" || key == "序列长度分箱" || key == "长度分箱" ||
      key == "分箱") {
    return Field::Bin;
  }
  if (key == "effectivelength" || key == "effectivelengthweight" ||
      key == "effectivesequencelength" || key == "weight" ||
      key == "lengthweight" || key == "有效序列长度" || key == "有效长度" ||
      key == "有效序列长度权重") {
    return Field::Length;
  }
  if (key == "count" || key == "observedcount" || key == "observationcount" ||
      key == "observations" || key == "reads" || key == "观测计数" ||
      key == "计数" || key == "序列数") {
    return Field::Count;
  }
  if (key == "duplicate" || key == "duplicateflag" || key == "duplicatereturn" ||
      key == "duplicatereturnflag" || key == "repeat" || key == "repeatflag" ||
      key == "重复回传标识" || key == "重复回传" || key == "重复标记") {
    return Field::Duplicate;
  }
  if (key == "missing" || key == "missingflag" || key == "missingmarker" ||
      key == "miss" || key == "缺测标记" || key == "缺测" || key == "缺失标记") {
    return Field::Missing;
  }
  if (key == "lengthversion" || key == "methodologyversion" ||
      key == "lengthmethodologyversion" || key == "有效长度口径版本" ||
      key == "口径版本") {
    return Field::LengthVersion;
  }
  return Field::Unknown;
}

bool is_metadata_line(const std::string& line, std::string& key, std::string& value) {
  const std::string trimmed = trim_copy(line);
  if (trimmed.empty()) return false;
  std::string body;
  if (trimmed.front() == '#') {
    body = trim_copy(trimmed.substr(1));
  } else if (trimmed.front() == '@') {
    body = trim_copy(trimmed.substr(1));
  } else {
    return false;
  }
  if (body.empty()) return true;
  const auto hash = body.find('#');
  if (hash != std::string::npos) body = trim_copy(body.substr(0, hash));
  auto equal = body.find('=');
  if (equal == std::string::npos) equal = body.find(':');
  if (equal == std::string::npos) {
    std::istringstream in(body);
    std::string first;
    in >> key;
    if (!(in >> value)) return false;
    (void)first;
    return true;
  }
  key = trim_copy(body.substr(0, equal));
  value = trim_copy(body.substr(equal + 1));
  return true;
}

std::vector<std::string> split_delimited(const std::string& line, char delimiter) {
  std::vector<std::string> out;
  std::string current;
  bool quoted = false;
  for (std::size_t i = 0; i < line.size(); ++i) {
    const char c = line[i];
    if (c == '"') {
      if (quoted && i + 1 < line.size() && line[i + 1] == '"') {
        current.push_back('"');
        ++i;
      } else {
        quoted = !quoted;
      }
      continue;
    }
    if (!quoted && c == delimiter) {
      out.push_back(trim_copy(current));
      current.clear();
    } else {
      current.push_back(c);
    }
  }
  out.push_back(trim_copy(current));
  return out;
}

std::vector<std::string> split_whitespace(const std::string& line) {
  std::vector<std::string> out;
  std::string current;
  bool quoted = false;
  for (char c : line) {
    if (c == '"') {
      quoted = !quoted;
      continue;
    }
    if (!quoted && (c == ' ' || c == '\t' || c == '\r')) {
      if (!current.empty()) {
        out.push_back(current);
        current.clear();
      }
    } else {
      current.push_back(c);
    }
  }
  if (!current.empty()) out.push_back(current);
  return out;
}

char detect_delimiter(const std::string& line) {
  const char candidates[] = {'\t', ',', ';', '|'};
  char best = '\0';
  std::size_t best_count = 0;
  for (char candidate : candidates) {
    std::size_t count = 0;
    bool quoted = false;
    for (char c : line) {
      if (c == '"') quoted = !quoted;
      else if (!quoted && c == candidate) ++count;
    }
    if (count > best_count) {
      best = candidate;
      best_count = count;
    }
  }
  return best_count == 0 ? '\0' : best;
}

std::vector<std::string> split_row(const std::string& line, char delimiter) {
  return delimiter == '\0' ? split_whitespace(line) : split_delimited(line, delimiter);
}

bool header_looks_like(const std::vector<std::string>& tokens) {
  std::size_t recognized = 0;
  for (const auto& token : tokens) {
    if (field_from_name(token) != Field::Unknown) ++recognized;
  }
  return recognized >= 3 ||
         (recognized >= 1 && field_from_name(tokens.front()) == Field::Station);
}

struct ByteRange {
  std::size_t begin = 0;
  std::size_t end = 0;
};

bool extract_prefix_context(const std::string& path, std::string& prefix,
                            std::size_t& data_start, std::string& error) {
  std::ifstream input(path, std::ios::binary);
  if (!input) {
    error = "cannot open ledger: " + path;
    return false;
  }
  input.seekg(0, std::ios::end);
  const std::streamoff file_size = input.tellg();
  if (file_size <= 0) {
    error = "empty ledger: " + path;
    return false;
  }
  const std::size_t probe_size =
      std::min<std::size_t>(static_cast<std::size_t>(file_size), 4U * 1024U * 1024U);
  std::string probe(probe_size, '\0');
  input.seekg(0);
  input.read(&probe[0], static_cast<std::streamsize>(probe_size));
  probe.resize(static_cast<std::size_t>(input.gcount()));
  if (probe.empty()) {
    error = "empty ledger: " + path;
    return false;
  }

  std::size_t cursor = 0;
  std::size_t last_metadata_end = 0;
  while (cursor < probe.size()) {
    const std::size_t newline = probe.find('\n', cursor);
    const std::size_t end = newline == std::string::npos ? probe.size() : newline + 1;
    std::string line = probe.substr(cursor, end - cursor);
    if (!line.empty() && line.back() == '\n') line.pop_back();
    if (!line.empty() && line.back() == '\r') line.pop_back();
    if (cursor == 0 && line.size() >= 3 &&
        static_cast<unsigned char>(line[0]) == 0xef &&
        static_cast<unsigned char>(line[1]) == 0xbb &&
        static_cast<unsigned char>(line[2]) == 0xbf) {
      line.erase(0, 3);
    }
    const std::string trimmed = trim_copy(line);
    std::string key;
    std::string value;
    if (trimmed.empty() || is_metadata_line(trimmed, key, value)) {
      last_metadata_end = end;
      cursor = end;
      if (newline == std::string::npos) break;
      continue;
    }
    const char delimiter = detect_delimiter(trimmed);
    const auto tokens = split_row(trimmed, delimiter);
    if (header_looks_like(tokens)) {
      data_start = end;
      prefix = probe.substr(0, end);
    } else {
      data_start = cursor;
      prefix = probe.substr(0, last_metadata_end);
    }
    return true;
  }
  error = "could not locate ledger data within prefix probe";
  return false;
}

bool build_byte_ranges(const std::string& path, std::size_t data_start,
                       std::size_t chunk_size, std::vector<ByteRange>& ranges,
                       std::string& error) {
  std::ifstream input(path, std::ios::binary);
  if (!input) {
    error = "cannot open ledger: " + path;
    return false;
  }
  input.seekg(0, std::ios::end);
  const std::streamoff end_off = input.tellg();
  if (end_off < 0) {
    error = "cannot size ledger: " + path;
    return false;
  }
  const std::size_t file_size = static_cast<std::size_t>(end_off);
  std::size_t begin = data_start;
  while (begin < file_size) {
    std::size_t end = std::min(file_size, begin + chunk_size);
    if (end < file_size) {
      input.clear();
      input.seekg(static_cast<std::streamoff>(end - 1));
      char c = '\0';
      input.get(c);
      if (c != '\n') {
        std::string discard;
        std::getline(input, discard);
        const std::streamoff after = input.tellg();
        end = after < 0 ? file_size : static_cast<std::size_t>(after);
      }
    }
    if (end <= begin) break;
    ranges.push_back(ByteRange{begin, end});
    begin = end;
  }
  if (ranges.empty()) {
    error = "ledger has no readable data range";
    return false;
  }
  return true;
}

bool read_byte_range(const std::string& path, const ByteRange& range,
                     std::string& chunk, std::string& error) {
  std::ifstream input(path, std::ios::binary);
  if (!input) {
    error = "cannot open ledger: " + path;
    return false;
  }
  chunk.resize(range.end - range.begin);
  input.seekg(static_cast<std::streamoff>(range.begin));
  input.read(&chunk[0], static_cast<std::streamsize>(chunk.size()));
  if (static_cast<std::size_t>(input.gcount()) != chunk.size()) {
    error = "short read from ledger: " + path;
    return false;
  }
  return true;
}

void sort_length_versions(std::vector<std::string>& versions) {
  std::sort(versions.begin(), versions.end(), [](const std::string& a, const std::string& b) {
    return canonical_order_key(a) < canonical_order_key(b);
  });
  versions.erase(std::unique(versions.begin(), versions.end()), versions.end());
}

std::uint32_t id_for_name(const std::string& name, std::vector<std::string>& names,
                          std::unordered_map<std::string, std::uint32_t>& ids) {
  const auto found = ids.find(name);
  if (found != ids.end()) return found->second;
  const auto id = static_cast<std::uint32_t>(names.size());
  names.push_back(name);
  ids.emplace(name, id);
  return id;
}

using CellMap =
    std::unordered_map<CellKey, CellStats, CellKeyHash, CellKeyEqual>;
using NameIdMap = std::unordered_map<std::string, std::uint32_t>;

void merge_parsed_state_into_cells(ParsedState& destination, ParsedState&& source,
                                   CellMap& cells, NameIdMap& station_ids,
                                   NameIdMap& category_ids, NameIdMap& voyage_ids) {
  for (std::size_t i = 0; i < source.keys.size(); ++i) {
    const CellKey local_key = source.keys[i];
    if (local_key.station >= source.stations.size() ||
        local_key.category >= source.categories.size() ||
        local_key.voyage >= source.voyages.size()) {
      continue;
    }
    CellKey key;
    key.station = id_for_name(source.stations[local_key.station],
                              destination.stations, station_ids);
    key.category = id_for_name(source.categories[local_key.category],
                               destination.categories, category_ids);
    key.voyage = id_for_name(source.voyages[local_key.voyage],
                             destination.voyages, voyage_ids);
    CellStats& target = cells[key];
    const CellStats& input = source.cells[i];
    target.included_records += input.included_records;
    target.count += input.count;
    target.weighted += input.weighted;
    target.weighted_sq += input.weighted_sq;
    target.duplicate_records += input.duplicate_records;
    target.missing_records += input.missing_records;
    target.imputed_records += input.imputed_records;
    target.boundary_records += input.boundary_records;
    target.extreme_records += input.extreme_records;
    target.invalid_records += input.invalid_records;
    if (input.has_length) {
      if (!target.has_length) {
        target.min_length_fp = input.min_length_fp;
        target.max_length_fp = input.max_length_fp;
        target.has_length = true;
      } else {
        target.min_length_fp = std::min(target.min_length_fp, input.min_length_fp);
        target.max_length_fp = std::max(target.max_length_fp, input.max_length_fp);
      }
    }
  }

  destination.rows_seen += source.rows_seen;
  destination.rows_included += source.rows_included;
  destination.rows_duplicate += source.rows_duplicate;
  destination.rows_missing += source.rows_missing;
  destination.rows_imputed += source.rows_imputed;
  destination.rows_invalid += source.rows_invalid;
  destination.digest_sum += source.digest_sum;
  destination.digest_xor ^= source.digest_xor;
  destination.duplicate_digest_sum += source.duplicate_digest_sum;
  destination.duplicate_digest_xor ^= source.duplicate_digest_xor;
  if (destination.metadata.length_version.empty()) {
    destination.metadata.length_version = source.metadata.length_version;
  }
  if (destination.metadata.category_version.empty()) {
    destination.metadata.category_version = source.metadata.category_version;
  }
  if (destination.metadata.length_scale_label.empty()) {
    destination.metadata.length_scale_label = source.metadata.length_scale_label;
  }
  destination.mixed_length_versions.insert(destination.mixed_length_versions.end(),
                                           source.mixed_length_versions.begin(),
                                           source.mixed_length_versions.end());
  sort_length_versions(destination.mixed_length_versions);
}

void finalise_cell_vectors(ParsedState& destination, CellMap& cells) {
  destination.cells.clear();
  destination.keys.clear();
  destination.cells.reserve(cells.size());
  destination.keys.reserve(cells.size());
  for (auto& entry : cells) {
    entry.second.duplicate_without_primary =
        entry.second.included_records == 0 ? entry.second.duplicate_records : 0;
    destination.keys.push_back(entry.first);
    destination.cells.push_back(entry.second);
  }
}

u64 mix64(u64 value) {
  value += 0x9e3779b97f4a7c15ULL;
  value = (value ^ (value >> 30)) * 0xbf58476d1ce4e5b9ULL;
  value = (value ^ (value >> 27)) * 0x94d049bb133111ebULL;
  return value ^ (value >> 31);
}

u64 hash_text(u64 seed, const std::string& text) {
  for (unsigned char c : text) {
    seed ^= static_cast<u64>(c);
    seed *= 1099511628211ULL;
  }
  seed ^= 0xffU;
  seed *= 1099511628211ULL;
  return seed;
}

void combine_digest(u64& sum, u64& xr, u64 hash) {
  const u64 mixed = mix64(hash);
  sum += mixed;
  const unsigned shift = static_cast<unsigned>(mixed & 63U);
  const u64 rotated = (mixed << shift) | (mixed >> ((64U - shift) & 63U));
  xr ^= rotated;
}

u64 record_hash(const Record& record, bool duplicate, bool imputed) {
  u64 h = 1469598103934665603ULL;
  h = hash_text(h, record.station);
  h = hash_text(h, record.voyage);
  h = hash_text(h, record.category);
  h = hash_text(h, record.bin);
  h = hash_text(h, record.length_version);
  h = hash_text(h, std::to_string(record.length_fp));
  h = hash_text(h, std::to_string(record.count));
  h = hash_text(h, duplicate ? "D" : "P");
  h = hash_text(h, record.missing ? "M" : "C");
  h = hash_text(h, imputed ? "I" : "O");
  return h;
}

}  // namespace

std::string trim_copy(const std::string& text) {
  std::size_t begin = 0;
  while (begin < text.size() &&
         (text[begin] == ' ' || text[begin] == '\t' || text[begin] == '\r' ||
          text[begin] == '\n')) {
    ++begin;
  }
  std::size_t end = text.size();
  while (end > begin &&
         (text[end - 1] == ' ' || text[end - 1] == '\t' || text[end - 1] == '\r' ||
          text[end - 1] == '\n')) {
    --end;
  }
  return text.substr(begin, end - begin);
}

std::string canonical_order_key(const std::string& value) {
  std::string out;
  out.reserve(value.size() + 8);
  std::size_t i = 0;
  while (i < value.size()) {
    const unsigned char c = static_cast<unsigned char>(value[i]);
    if (std::isdigit(c)) {
      std::size_t j = i;
      while (j < value.size() && std::isdigit(static_cast<unsigned char>(value[j]))) ++j;
      std::string digits = value.substr(i, j - i);
      const std::size_t first_nonzero = digits.find_first_not_of('0');
      if (first_nonzero == std::string::npos) digits = "0";
      else digits = digits.substr(first_nonzero);
      out.push_back('\x01');
      out.append(20 - std::min<std::size_t>(20, digits.size()), '0');
      out.append(digits);
      out.push_back('\x02');
      i = j;
    } else {
      out.push_back(static_cast<char>(std::tolower(c)));
      ++i;
    }
  }
  return out;
}

bool parse_decimal_fp(const std::string& text, i64& out, std::string* error) {
  const std::string value = trim_copy(text);
  if (value.empty()) {
    if (error) *error = "empty numeric value";
    return false;
  }
  errno = 0;
  char* end = nullptr;
  const long double parsed = std::strtold(value.c_str(), &end);
  if (errno != 0 || end == value.c_str() || *end != '\0' || !std::isfinite(parsed) ||
      parsed < 0.0L) {
    if (error) *error = "invalid non-negative numeric value: " + value;
    return false;
  }
  const long double scaled = parsed * static_cast<long double>(kLengthScale);
  if (scaled > static_cast<long double>(std::numeric_limits<i64>::max())) {
    if (error) *error = "numeric value too large: " + value;
    return false;
  }
  out = static_cast<i64>(std::llround(scaled));
  return out > 0;
}

bool parse_integer(const std::string& text, i64& out) {
  const std::string value = trim_copy(text);
  if (value.empty()) return false;
  errno = 0;
  char* end = nullptr;
  const long long parsed = std::strtoll(value.c_str(), &end, 10);
  if (errno != 0 || end == value.c_str() || *end != '\0') return false;
  out = static_cast<i64>(parsed);
  return true;
}

bool parse_bool_flag(const std::string& text, bool& out) {
  const std::string value = normalize_key(text);
  if (value.empty() || value == "0" || value == "false" || value == "f" ||
      value == "no" || value == "n" || value == "否" || value == "无") {
    out = false;
    return true;
  }
  if (value == "1" || value == "true" || value == "t" || value == "yes" ||
      value == "y" || value == "是" || value == "有" || value == "duplicate") {
    out = true;
    return true;
  }
  i64 numeric = 0;
  if (parse_integer(value, numeric)) {
    out = numeric != 0;
    return true;
  }
  return false;
}

LedgerParser::LedgerParser(ParseConfig config) : config_(std::move(config)) {}

bool LedgerParser::parse_file(const std::string& path, ParsedState& out, std::string& error) {
  std::ifstream probe(path, std::ios::binary | std::ios::ate);
  if (!probe) {
    error = "cannot open ledger: " + path;
    return false;
  }
  const std::streamoff file_size = probe.tellg();
  constexpr std::size_t kParallelThreshold = 256U * 1024U;
  constexpr std::size_t kChunkSize = 256U * 1024U;
  constexpr std::size_t kMaxParseThreads = 18;
  if (file_size >= static_cast<std::streamoff>(kParallelThreshold)) {
    std::string prefix;
    std::size_t data_start = 0;
    std::vector<ByteRange> ranges;
    std::string setup_error;
    if (extract_prefix_context(path, prefix, data_start, setup_error) &&
        build_byte_ranges(path, data_start, kChunkSize, ranges, setup_error) &&
        ranges.size() > 1) {
      unsigned hardware = std::thread::hardware_concurrency();
      if (hardware == 0) hardware = 2;
      const std::size_t requested = std::min<std::size_t>(
          kMaxParseThreads, std::max<std::size_t>(2, ranges.size()));
      const std::size_t thread_count =
          std::min<std::size_t>(static_cast<std::size_t>(hardware), requested);
      std::vector<std::string> thread_errors(thread_count);
      std::vector<char> thread_ok(thread_count, 1);
      std::atomic<std::size_t> next_range{0};
      std::atomic<u64> rows_added{0};
      std::mutex merge_mutex;
      CellMap merged_cells;
      merged_cells.reserve(out.cells.size() + ranges.size() * 64U);
      for (std::size_t i = 0; i < out.keys.size() && i < out.cells.size(); ++i) {
        merged_cells[out.keys[i]] = out.cells[i];
      }
      NameIdMap station_ids;
      NameIdMap category_ids;
      NameIdMap voyage_ids;
      station_ids.reserve(out.stations.size());
      category_ids.reserve(out.categories.size());
      voyage_ids.reserve(out.voyages.size());
      for (std::size_t i = 0; i < out.stations.size(); ++i) {
        station_ids.emplace(out.stations[i], static_cast<std::uint32_t>(i));
      }
      for (std::size_t i = 0; i < out.categories.size(); ++i) {
        category_ids.emplace(out.categories[i], static_cast<std::uint32_t>(i));
      }
      for (std::size_t i = 0; i < out.voyages.size(); ++i) {
        voyage_ids.emplace(out.voyages[i], static_cast<std::uint32_t>(i));
      }
      const LengthSpec length_spec_template = out.length_spec;
      const LedgerMetadata metadata_template = out.metadata;
      std::vector<std::thread> workers;
      workers.reserve(thread_count);
      for (std::size_t thread_index = 0; thread_index < thread_count; ++thread_index) {
        workers.emplace_back([&, thread_index]() {
          while (thread_ok[thread_index] != 0) {
            const std::size_t index = next_range.fetch_add(1);
            if (index >= ranges.size()) break;
            std::string data;
            if (!read_byte_range(path, ranges[index], data, thread_errors[thread_index])) {
              thread_ok[thread_index] = 0;
              break;
            }
            const std::string chunk = prefix + data;
            ParsedState local;
            local.length_spec = length_spec_template;
            local.metadata = metadata_template;
            std::istringstream input(std::move(chunk));
            std::string parse_error;
            const bool parsed = parse_stream(input, local, parse_error);
            if (!parsed) {
              if (local.rows_seen == 0 && parse_error == "ledger contains no data rows") {
                continue;
              }
              thread_errors[thread_index] = parse_error;
              thread_ok[thread_index] = 0;
              continue;
            }
            rows_added.fetch_add(local.rows_seen);
            std::lock_guard<std::mutex> lock(merge_mutex);
            merge_parsed_state_into_cells(out, std::move(local), merged_cells,
                                          station_ids, category_ids, voyage_ids);
          }
        });
      }
      for (auto& worker : workers) worker.join();
      for (std::size_t i = 0; i < thread_count; ++i) {
        if (thread_ok[i] == 0) {
          error = thread_errors[i].empty() ? "parallel ledger parse failed"
                                           : thread_errors[i];
          return false;
        }
      }
      if (rows_added.load() == 0) {
        error = "ledger contains no data rows";
        return false;
      }
      finalise_cell_vectors(out, merged_cells);
      return true;
    }
  }

  std::ifstream input(path);
  if (!input) {
    error = "cannot open ledger: " + path;
    return false;
  }
  return parse_stream(input, out, error);
}

bool LedgerParser::parse_stream(std::istream& input, ParsedState& out, std::string& error) {
  Interner station_interner{ {}, &out.stations };
  Interner category_interner{ {}, &out.categories };
  Interner voyage_interner{ {}, &out.voyages };
  for (const auto& station : out.stations) {
    station_interner.ids.emplace(station, static_cast<std::uint32_t>(station_interner.ids.size()));
  }
  for (const auto& category : out.categories) {
    category_interner.ids.emplace(category,
                                  static_cast<std::uint32_t>(category_interner.ids.size()));
  }
  for (const auto& voyage : out.voyages) {
    voyage_interner.ids.emplace(voyage, static_cast<std::uint32_t>(voyage_interner.ids.size()));
  }

  std::unordered_map<CellKey, CellStats, CellKeyHash, CellKeyEqual> cell_map;
  cell_map.reserve(4096);
  for (std::size_t i = 0; i < out.keys.size() && i < out.cells.size(); ++i) {
    cell_map[out.keys[i]] = out.cells[i];
  }
  std::unordered_set<std::string> length_versions;
  if (!out.metadata.length_version.empty()) length_versions.insert(out.metadata.length_version);

  char delimiter = '\0';
  bool delimiter_known = false;
  bool header_seen = false;
  bool data_started = false;
  Field fields[16] = {};
  int field_count = 0;
  std::string line;
  u64 line_number = 0;

  auto register_metadata = [&](const std::string& key, const std::string& value) {
    const std::string normalized = normalize_key(key);
    if (normalized.find("lengthversion") != std::string::npos ||
        normalized.find("methodologyversion") != std::string::npos ||
        normalized == "有效长度口径版本" || normalized == "口径版本") {
      out.metadata.length_version = value;
      length_versions.insert(value);
    } else if (normalized.find("categoryversion") != std::string::npos ||
               normalized == "类别体系版本") {
      out.metadata.category_version = value;
      out.category_spec.version = value;
    } else if (normalized.find("lengthscale") != std::string::npos ||
               normalized == "长度尺度" || normalized == "有效长度尺度") {
      out.metadata.length_scale_label = value;
    }
  };

  while (std::getline(input, line)) {
    ++line_number;
    if (!line.empty() && line.back() == '\r') line.pop_back();
    if (line_number == 1 && line.size() >= 3 &&
        static_cast<unsigned char>(line[0]) == 0xef &&
        static_cast<unsigned char>(line[1]) == 0xbb &&
        static_cast<unsigned char>(line[2]) == 0xbf) {
      line.erase(0, 3);
    }
    const std::string trimmed = trim_copy(line);
    if (trimmed.empty()) continue;

    std::string meta_key;
    std::string meta_value;
    if (is_metadata_line(trimmed, meta_key, meta_value)) {
      if (!meta_key.empty() && !meta_value.empty()) register_metadata(meta_key, meta_value);
      continue;
    }

    if (!delimiter_known) {
      delimiter = detect_delimiter(trimmed);
      delimiter_known = true;
    }

    std::vector<std::string> tokens = split_row(trimmed, delimiter);
    if (tokens.empty()) continue;

    if (!header_seen && !data_started && header_looks_like(tokens)) {
      header_seen = true;
      field_count = static_cast<int>(std::min<std::size_t>(tokens.size(), 16));
      for (int i = 0; i < field_count; ++i) {
        fields[i] = field_from_name(tokens[static_cast<std::size_t>(i)]);
      }
      continue;
    }

    data_started = true;
    if (!header_seen) {
      field_count = static_cast<int>(std::min<std::size_t>(tokens.size(), 16));
      const Field positional[] = {
        Field::Station, Field::Voyage, Field::Category, Field::Bin, Field::Length,
        Field::Count, Field::Duplicate, Field::Missing, Field::LengthVersion
      };
      for (int i = 0; i < field_count; ++i) {
        fields[i] = i < static_cast<int>(sizeof(positional) / sizeof(positional[0]))
                        ? positional[i]
                        : Field::Unknown;
      }
    }
    if (config_.strict_fields && tokens.size() < 8) {
      error = "strict-fields: row " + std::to_string(line_number) +
              " has fewer than 8 fields";
      return false;
    }

    auto value_for = [&](Field field) -> const std::string* {
      for (int i = 0; i < field_count; ++i) {
        if (fields[i] == field && i < static_cast<int>(tokens.size())) {
          return &tokens[static_cast<std::size_t>(i)];
        }
      }
      return nullptr;
    };

    const std::string* station_text = value_for(Field::Station);
    const std::string* voyage_text = value_for(Field::Voyage);
    const std::string* category_text = value_for(Field::Category);
    const std::string* bin_text = value_for(Field::Bin);
    const std::string* length_text = value_for(Field::Length);
    const std::string* count_text = value_for(Field::Count);
    const std::string* duplicate_text = value_for(Field::Duplicate);
    const std::string* missing_text = value_for(Field::Missing);
    const std::string* version_text = value_for(Field::LengthVersion);

    ++out.rows_seen;
    if (!station_text || !voyage_text || !category_text || !bin_text) {
      ++out.rows_invalid;
      continue;
    }

    Record record;
    record.station = trim_copy(*station_text);
    record.voyage = trim_copy(*voyage_text);
    record.category = trim_copy(*category_text);
    record.bin = trim_copy(*bin_text);
    if (record.station.empty() || record.voyage.empty() || record.category.empty()) {
      ++out.rows_invalid;
      continue;
    }
    if (record.bin.empty()) record.bin = "unbinned";
    if (version_text && !trim_copy(*version_text).empty()) {
      record.length_version = trim_copy(*version_text);
    } else {
      record.length_version = out.metadata.length_version;
    }
    if (!record.length_version.empty()) length_versions.insert(record.length_version);

    if (duplicate_text) {
      bool parsed = false;
      if (parse_bool_flag(*duplicate_text, parsed)) record.duplicate = parsed;
    }
    if (missing_text) {
      bool parsed = false;
      if (parse_bool_flag(*missing_text, parsed)) record.missing = parsed;
      else {
        record.missing = true;
        ++out.rows_invalid;
      }
    }

    if (length_text) {
      std::string numeric_error;
      if (!parse_decimal_fp(*length_text, record.length_fp, &numeric_error)) {
        record.length_fp = out.length_spec.missing_length_fp;
        record.imputed_length = true;
        record.missing = true;
        ++out.rows_invalid;
      }
    } else {
      record.length_fp = out.length_spec.missing_length_fp;
      record.imputed_length = true;
      record.missing = true;
      ++out.rows_invalid;
    }

    if (count_text) {
      if (!parse_integer(*count_text, record.count) || record.count < 0) {
        record.count = 0;
        record.imputed_count = true;
        record.missing = true;
        ++out.rows_invalid;
      }
    } else {
      record.count = 0;
      record.imputed_count = true;
      record.missing = true;
      ++out.rows_invalid;
    }

    if (out.length_spec.extreme_length_fp > 0 &&
        record.length_fp >= out.length_spec.extreme_length_fp) {
      record.boundary = true;
    }
    if (lower_ascii(record.bin).find("extreme") != std::string::npos ||
        record.bin.find("极端") != std::string::npos) {
      record.boundary = true;
    }
    for (i64 boundary : out.length_spec.bin_boundaries_fp) {
      if (record.length_fp == boundary) {
        record.boundary = true;
        break;
      }
    }
    for (const auto& boundary_label : out.length_spec.boundary_labels) {
      if (record.bin == boundary_label || normalize_key(record.bin) == normalize_key(boundary_label)) {
        record.boundary = true;
        break;
      }
    }

    if (record.duplicate) {
      ++out.rows_duplicate;
      combine_digest(out.duplicate_digest_sum, out.duplicate_digest_xor,
                     record_hash(record, true, record.imputed_length || record.imputed_count));
    }
    if (record.missing) ++out.rows_missing;
    if (record.imputed_length || record.imputed_count) ++out.rows_imputed;

    const std::uint32_t station_id = station_interner.intern(record.station);
    const std::uint32_t category_id = category_interner.intern(record.category);
    const std::uint32_t voyage_id = voyage_interner.intern(record.voyage);
    CellKey key{station_id, category_id, voyage_id};
    CellStats& cell = cell_map[key];

    if (record.duplicate) {
      ++cell.duplicate_records;
      continue;
    }

    ++out.rows_included;
    ++cell.included_records;
    cell.count += record.count;
    cell.weighted += static_cast<i128>(record.count) * static_cast<i128>(record.length_fp);
    // The second moment is used only for a bounded design effect. Cap its
    // input so a syntactically legal but absurd length cannot overflow i128;
    // the first moment and the published point estimate always use the exact
    // recorded length.
    constexpr i64 kMomentLengthCapFp = 1000000000000000LL;
    const i64 moment_length = std::min(record.length_fp, kMomentLengthCapFp);
    cell.weighted_sq += static_cast<i128>(record.count) *
                        static_cast<i128>(moment_length) *
                        static_cast<i128>(moment_length);
    if (record.missing) ++cell.missing_records;
    if (record.imputed_length || record.imputed_count) ++cell.imputed_records;
    if (record.boundary) ++cell.boundary_records;
    if (out.length_spec.extreme_length_fp > 0 &&
        record.length_fp >= out.length_spec.extreme_length_fp) {
      ++cell.extreme_records;
    }
    if (!cell.has_length) {
      cell.min_length_fp = record.length_fp;
      cell.max_length_fp = record.length_fp;
      cell.has_length = true;
    } else {
      cell.min_length_fp = std::min(cell.min_length_fp, record.length_fp);
      cell.max_length_fp = std::max(cell.max_length_fp, record.length_fp);
    }
    combine_digest(out.digest_sum, out.digest_xor,
                   record_hash(record, false, record.imputed_length || record.imputed_count));
  }

  if (out.rows_seen == 0) {
    error = "ledger contains no data rows";
    return false;
  }

  out.cells.clear();
  out.keys.clear();
  out.cells.reserve(cell_map.size());
  out.keys.reserve(cell_map.size());
  for (auto& entry : cell_map) {
    entry.second.duplicate_without_primary =
        entry.second.included_records == 0 ? entry.second.duplicate_records : 0;
    out.keys.push_back(entry.first);
    out.cells.push_back(entry.second);
  }
  if (cell_map.empty() && out.rows_invalid > 0) {
    error = "no valid ledger rows could be parsed";
    return false;
  }

  std::vector<std::string> sorted_versions(length_versions.begin(), length_versions.end());
  std::sort(sorted_versions.begin(), sorted_versions.end(), [](const std::string& a,
                                                               const std::string& b) {
    return canonical_order_key(a) < canonical_order_key(b);
  });
  out.mixed_length_versions = std::move(sorted_versions);
  return true;
}

bool LedgerParser::load_taxonomy(const std::string& path, ParsedState& out, std::string& error) {
  std::ifstream input(path);
  if (!input) {
    error = "cannot open taxonomy: " + path;
    return false;
  }
  std::unordered_set<std::string> seen;
  for (const auto& category : out.category_spec.categories) seen.insert(category);
  std::string line;
  std::vector<std::string> categories;
  while (std::getline(input, line)) {
    const std::string trimmed = trim_copy(line);
    if (trimmed.empty() || trimmed.front() == '#') continue;
    std::string key;
    std::string value;
    const auto equal = trimmed.find('=');
    const auto colon = trimmed.find(':');
    const auto split = equal != std::string::npos ? equal : colon;
    if (split != std::string::npos) {
      key = normalize_key(trim_copy(trimmed.substr(0, split)));
      value = trim_copy(trimmed.substr(split + 1));
    }
    if (key.find("version") != std::string::npos || key == "版本" ||
        key == "类别体系版本") {
      out.category_spec.version = value;
      out.metadata.category_version = value;
      continue;
    }
    if (key.find("note") != std::string::npos || key.find("description") != std::string::npos ||
        key == "说明" || key == "备注") {
      out.category_spec.notes.push_back(value);
      continue;
    }
    if (split != std::string::npos && !key.empty()) {
      if (key.empty() || key == "category" || key == "类别" || key == "taxon") {
        categories.push_back(value);
      }
      continue;
    }
    char delimiter = detect_delimiter(trimmed);
    if (delimiter == '\0') {
      categories.push_back(trimmed);
    } else {
      const auto tokens = split_delimited(trimmed, delimiter);
      if (!tokens.empty() && !tokens.front().empty()) categories.push_back(tokens.front());
    }
  }
  for (const auto& category : categories) {
    if (!category.empty() && seen.insert(category).second) {
      out.category_spec.categories.push_back(category);
    }
  }
  std::sort(out.category_spec.categories.begin(), out.category_spec.categories.end(),
            [](const std::string& a, const std::string& b) {
    return canonical_order_key(a) < canonical_order_key(b);
  });
  return true;
}

bool LedgerParser::load_length_spec(const std::string& path, ParsedState& out, std::string& error) {
  std::ifstream input(path);
  if (!input) {
    error = "cannot open length spec: " + path;
    return false;
  }
  std::string line;
  while (std::getline(input, line)) {
    const std::string trimmed = trim_copy(line);
    if (trimmed.empty()) continue;
    std::string body = trimmed;
    if (body.front() == '#') {
      body = trim_copy(body.substr(1));
      if (body.empty() || body.find('=') == std::string::npos) continue;
    }
    const auto equal = body.find('=');
    const auto colon = body.find(':');
    const auto split = equal != std::string::npos ? equal : colon;
    if (split == std::string::npos) {
      out.length_spec.notes.push_back(body);
      continue;
    }
    const std::string key = normalize_key(trim_copy(body.substr(0, split)));
    const std::string value = trim_copy(body.substr(split + 1));
    if (key == "version" || key == "lengthversion" || key == "有效长度口径版本" ||
        key == "口径版本") {
      out.length_spec.version = value;
      if (out.metadata.length_version.empty()) out.metadata.length_version = value;
    } else if (key == "basis" || key == "口径" || key == "汇总口径" ||
               key == "effectivebasis") {
      out.length_spec.basis = value;
    } else if (key == "description" || key == "说明" || key == "口径说明") {
      out.length_spec.description = value;
    } else if (key == "missinglength" || key == "缺测有效长度" ||
               key == "缺测长度" || key == "defaultlength") {
      i64 parsed = 0;
      if (parse_decimal_fp(value, parsed)) out.length_spec.missing_length_fp = parsed;
      else {
        error = "invalid missing_length in length spec: " + value;
        return false;
      }
    } else if (key == "extremelength" || key == "极端长序列阈值" ||
               key == "极端长度阈值") {
      i64 parsed = 0;
      if (parse_decimal_fp(value, parsed)) out.length_spec.extreme_length_fp = parsed;
      else {
        error = "invalid extreme_length in length spec: " + value;
        return false;
      }
    } else if (key == "binboundary" || key == "binboundaries" ||
               key == "boundaries" || key == "分箱边界" ||
               key == "序列长度分箱边界") {
      out.length_spec.bin_boundaries_fp.clear();
      char delimiter = value.find(',') != std::string::npos ? ','
                      : value.find(';') != std::string::npos ? ';'
                      : value.find('|') != std::string::npos ? '|'
                      : '\0';
      std::vector<std::string> tokens;
      if (delimiter == '\0') {
        std::istringstream in(value);
        std::string token;
        while (in >> token) tokens.push_back(token);
      } else {
        tokens = split_delimited(value, delimiter);
      }
      for (const auto& token : tokens) {
        i64 parsed = 0;
        if (parse_decimal_fp(token, parsed)) out.length_spec.bin_boundaries_fp.push_back(parsed);
      }
      std::sort(out.length_spec.bin_boundaries_fp.begin(),
                out.length_spec.bin_boundaries_fp.end());
    } else if (key == "boundarylabel" || key == "boundarylabels" ||
               key == "分箱边界标签") {
      char delimiter = value.find(',') != std::string::npos ? ',' : '\0';
      if (delimiter == '\0') {
        out.length_spec.boundary_labels.push_back(value);
      } else {
        for (const auto& token : split_delimited(value, delimiter)) {
          if (!token.empty()) out.length_spec.boundary_labels.push_back(token);
        }
      }
    } else {
      out.length_spec.notes.push_back(trimmed);
    }
  }
  if (out.length_spec.version.empty()) out.length_spec.version = "effective-length-v1";
  if (out.metadata.length_version.empty()) out.metadata.length_version = out.length_spec.version;
  return true;
}

bool LedgerParser::load_previous_report(const std::string& path, PriorReport& out,
                                        std::string& error) {
  std::ifstream input(path);
  if (!input) {
    error = "cannot open previous report: " + path;
    return false;
  }
  std::ostringstream buffer;
  buffer << input.rdbuf();
  const std::string text = buffer.str();
  out.path = path;

  auto extract = [&](const std::vector<std::string>& keys) -> std::string {
    for (const auto& key : keys) {
      const std::string needle = "\"" + key + "\"";
      std::size_t pos = text.find(needle);
      while (pos != std::string::npos) {
        pos = text.find(':', pos + needle.size());
        if (pos == std::string::npos) break;
        ++pos;
        while (pos < text.size() && std::isspace(static_cast<unsigned char>(text[pos]))) ++pos;
        if (pos >= text.size() || text[pos] != '"') {
          pos = text.find(needle, pos);
          continue;
        }
        const std::size_t end = text.find('"', pos + 1);
        if (end == std::string::npos) return {};
        return text.substr(pos + 1, end - pos - 1);
      }
    }
    return {};
  };

  out.methodology_version = extract({"methodology_version", "length_version", "version"});
  out.category_version = extract({"category_version", "taxonomy_version"});
  if (out.methodology_version.empty() && out.category_version.empty()) {
    error = "previous report does not contain a methodology version";
    return false;
  }
  return true;
}

}  // namespace phyto
