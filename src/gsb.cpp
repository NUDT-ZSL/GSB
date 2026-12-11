#include <algorithm>
#include <array>
#include <cerrno>
#include <charconv>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <limits>
#include <map>
#include <string>
#include <string_view>
#include <sys/resource.h>
#include <unistd.h>
#include <vector>

namespace {

constexpr std::array<const char*, 7> kFieldNames = {
    "batch", "band", "channel_total", "mask", "powers", "arrival", "range"};

constexpr const char* kCategoryMissingField = "MISSING_FIELD";
constexpr const char* kCategoryExtraField = "EXTRA_FIELD";
constexpr const char* kCategoryInvalidField = "INVALID_FIELD";
constexpr const char* kCategoryMaskLength = "MASK_LENGTH_MISMATCH";
constexpr const char* kCategoryMaskChar = "INVALID_MASK_CHAR";
constexpr const char* kCategoryInvalidPower = "INVALID_POWER";
constexpr const char* kCategoryPowerCount = "POWER_COUNT_MISMATCH";

struct FieldSet {
  std::array<std::string_view, 7> fields{};
  std::size_t count = 0;
  bool extra = false;
};

FieldSet split_tsv(std::string_view line) {
  FieldSet result;
  std::size_t start = 0;
  for (std::size_t i = 0; i <= line.size(); ++i) {
    if (i != line.size() && line[i] != '\t') {
      continue;
    }
    std::string_view field = line.substr(start, i - start);
    if (result.count < result.fields.size()) {
      result.fields[result.count++] = field;
    } else {
      result.extra = true;
    }
    start = i + 1;
  }
  return result;
}

bool parse_u64(std::string_view text, std::uint64_t& value) {
  if (text.empty()) {
    return false;
  }
  const char* begin = text.data();
  const char* end = begin + text.size();
  auto parsed = std::from_chars(begin, end, value);
  return parsed.ec == std::errc() && parsed.ptr == end;
}

bool parse_i64(std::string_view text, std::int64_t& value) {
  if (text.empty()) {
    return false;
  }
  std::string_view digits = text;
  bool explicit_plus = false;
  if (digits.front() == '+') {
    explicit_plus = true;
    digits.remove_prefix(1);
  }
  if (digits.empty()) {
    return false;
  }
  if (explicit_plus) {
    std::uint64_t magnitude = 0;
    if (!parse_u64(digits, magnitude) ||
        magnitude > static_cast<std::uint64_t>(
                        std::numeric_limits<std::int64_t>::max())) {
      return false;
    }
    value = static_cast<std::int64_t>(magnitude);
    return true;
  }
  const char* begin = text.data();
  const char* end = begin + text.size();
  auto parsed = std::from_chars(begin, end, value);
  return parsed.ec == std::errc() && parsed.ptr == end;
}

bool is_power_separator(char c) {
  return c == ',' || c == ' ' || c == '\t' || c == '\r' || c == '\n';
}

struct ParsedRecord {
  bool accepted = false;

  std::string_view batch;
  std::string_view band;
  std::string_view range;
  bool has_batch = false;
  bool has_band = false;
  bool has_range = false;

  std::uint64_t channel_total = 0;
  bool has_channel_total = false;
  std::uint64_t arrival = 0;
  bool has_arrival = false;
  std::uint64_t mask_length = 0;
  std::uint64_t power_count = 0;

  std::vector<std::int64_t> powers;
  std::vector<std::uint64_t> indices;

  const char* reject_category = nullptr;
  const char* reject_field = nullptr;
  std::string reject_detail;
  std::size_t reject_offset = 0;
  bool has_reject_offset = false;

  void reset() {
    accepted = false;
    batch = {};
    band = {};
    range = {};
    has_batch = false;
    has_band = false;
    has_range = false;
    channel_total = 0;
    has_channel_total = false;
    arrival = 0;
    has_arrival = false;
    mask_length = 0;
    power_count = 0;
    powers.clear();
    indices.clear();
    reject_category = nullptr;
    reject_field = nullptr;
    reject_detail.clear();
    reject_offset = 0;
    has_reject_offset = false;
  }

  void reject(const char* category, const char* field, std::string detail) {
    accepted = false;
    reject_category = category;
    reject_field = field;
    reject_detail = std::move(detail);
  }
};

std::string byte_hex(unsigned char value) {
  static constexpr char kHex[] = "0123456789abcdef";
  std::string result = "0x00";
  result[2] = kHex[(value >> 4U) & 0x0fU];
  result[3] = kHex[value & 0x0fU];
  return result;
}

void parse_record(std::string_view line, ParsedRecord& record) {
  record.reset();
  const FieldSet fields = split_tsv(line);

  if (fields.count > 0) {
    record.batch = fields.fields[0];
    record.has_batch = !record.batch.empty();
  }
  if (fields.count > 1) {
    record.band = fields.fields[1];
    record.has_band = !record.band.empty();
  }
  if (fields.count > 6) {
    record.range = fields.fields[6];
    record.has_range = !record.range.empty();
  }

  if (fields.extra) {
    record.reject(kCategoryExtraField, "record",
                  "record has more than 7 tab-separated fields");
    record.reject_offset = line.size();
    record.has_reject_offset = true;
    return;
  }
  if (fields.count < 7) {
    const char* missing = kFieldNames[std::min<std::size_t>(fields.count, 6)];
    record.reject(kCategoryMissingField, missing,
                  "record has " + std::to_string(fields.count) +
                      " of 7 fields; first missing field is '" + missing + "'");
    record.reject_offset = line.size();
    record.has_reject_offset = true;
    return;
  }

  if (!record.has_batch) {
    record.reject(kCategoryMissingField, "batch", "batch field is empty");
    record.reject_offset =
        static_cast<std::size_t>(fields.fields[0].data() - line.data());
    record.has_reject_offset = true;
    return;
  }
  if (!record.has_band) {
    record.reject(kCategoryMissingField, "band", "band field is empty");
    record.reject_offset =
        static_cast<std::size_t>(fields.fields[1].data() - line.data());
    record.has_reject_offset = true;
    return;
  }

  const std::string_view total_text = fields.fields[2];
  const bool total_present = !total_text.empty();
  const bool total_valid =
      total_present && parse_u64(total_text, record.channel_total);
  const std::string_view arrival_text = fields.fields[5];
  const bool arrival_present = !arrival_text.empty();
  const bool arrival_valid =
      arrival_present && parse_u64(arrival_text, record.arrival);
  record.has_channel_total = total_valid;
  record.has_arrival = arrival_valid;

  if (!total_present) {
    record.reject(kCategoryMissingField, "channel_total",
                  "channel_total field is empty");
    record.reject_offset =
        static_cast<std::size_t>(total_text.data() - line.data());
    record.has_reject_offset = true;
    return;
  }
  if (!total_valid) {
    record.reject(kCategoryInvalidField, "channel_total",
                  "channel_total is not a non-negative decimal integer");
    record.reject_offset =
        static_cast<std::size_t>(total_text.data() - line.data());
    record.has_reject_offset = true;
    return;
  }

  if (!arrival_present) {
    record.reject(kCategoryMissingField, "arrival", "arrival field is empty");
    record.reject_offset =
        static_cast<std::size_t>(arrival_text.data() - line.data());
    record.has_reject_offset = true;
    return;
  }
  if (!arrival_valid) {
    record.reject(kCategoryInvalidField, "arrival",
                  "arrival is not a non-negative decimal integer");
    record.reject_offset =
        static_cast<std::size_t>(arrival_text.data() - line.data());
    record.has_reject_offset = true;
    return;
  }

  if (!record.has_range) {
    record.reject(kCategoryMissingField, "range", "range field is empty");
    record.reject_offset =
        static_cast<std::size_t>(fields.fields[6].data() - line.data());
    record.has_reject_offset = true;
    return;
  }

  const std::string_view mask = fields.fields[3];
  record.mask_length = mask.size();
  for (std::size_t i = 0; i < mask.size(); ++i) {
    if (mask[i] != '0' && mask[i] != '1') {
      record.reject(kCategoryMaskChar, "mask",
                    "mask contains non-0/1 byte " +
                        byte_hex(static_cast<unsigned char>(mask[i])) +
                        " at mask offset " + std::to_string(i));
      record.reject_offset =
          static_cast<std::size_t>(mask.data() - line.data()) + i;
      record.has_reject_offset = true;
      return;
    }
  }

  // An empty mask is the explicitly supported zero-valid-channel encoding.
  // Non-empty masks must exactly describe channel_total bits.
  if (!mask.empty() &&
      mask.size() != static_cast<std::size_t>(record.channel_total)) {
    record.reject(kCategoryMaskLength, "mask",
                  "mask length " + std::to_string(mask.size()) +
                      " != channel_total " +
                      std::to_string(record.channel_total));
    record.reject_offset =
        static_cast<std::size_t>(mask.data() - line.data());
    record.has_reject_offset = true;
    return;
  }

  std::uint64_t valid_count = 0;
  for (char bit : mask) {
    valid_count += static_cast<std::uint64_t>(bit == '1');
  }
  record.powers.reserve(static_cast<std::size_t>(
      std::min<std::uint64_t>(valid_count, 1U << 20U)));
  record.indices.reserve(record.powers.capacity());

  const std::string_view powers_text = fields.fields[4];
  if (powers_text.empty() && record.channel_total != 0) {
    record.reject(kCategoryMissingField, "powers",
                  "powers field is empty while channel_total is " +
                      std::to_string(record.channel_total));
    record.reject_offset =
        static_cast<std::size_t>(powers_text.data() - line.data());
    record.has_reject_offset = true;
    return;
  }

  std::size_t pos = 0;
  std::uint64_t token_index = 0;
  while (pos < powers_text.size()) {
    while (pos < powers_text.size() &&
           is_power_separator(powers_text[pos])) {
      ++pos;
    }
    if (pos == powers_text.size()) {
      break;
    }
    const std::size_t token_start = pos;
    while (pos < powers_text.size() &&
           !is_power_separator(powers_text[pos])) {
      ++pos;
    }
    const std::string_view token =
        powers_text.substr(token_start, pos - token_start);
    std::int64_t power = 0;
    if (!parse_i64(token, power)) {
      record.reject(kCategoryInvalidPower, "powers",
                    "power token " + std::to_string(token_index) +
                        " is not a signed 64-bit integer: '" +
                        std::string(token) + "'");
      record.reject_offset =
          static_cast<std::size_t>(powers_text.data() - line.data()) +
          token_start;
      record.has_reject_offset = true;
      return;
    }
    if (token_index < record.channel_total &&
        token_index < mask.size() && mask[static_cast<std::size_t>(token_index)] == '1') {
      record.powers.push_back(power);
      record.indices.push_back(token_index);
    }
    ++token_index;
  }

  record.power_count = token_index;
  if (token_index != record.channel_total) {
    record.reject(kCategoryPowerCount, "powers",
                  "power count " + std::to_string(token_index) +
                      " != channel_total " +
                      std::to_string(record.channel_total));
    record.reject_offset =
        static_cast<std::size_t>(powers_text.data() - line.data()) +
        powers_text.size();
    record.has_reject_offset = true;
    return;
  }

  record.accepted = true;
}

bool append_json_string(std::string& out, std::string_view value) {
  static constexpr char kHex[] = "0123456789abcdef";
  out.push_back('"');
  for (unsigned char c : value) {
    switch (c) {
      case '"':
        out += "\\\"";
        break;
      case '\\':
        out += "\\\\";
        break;
      case '\b':
        out += "\\b";
        break;
      case '\f':
        out += "\\f";
        break;
      case '\n':
        out += "\\n";
        break;
      case '\r':
        out += "\\r";
        break;
      case '\t':
        out += "\\t";
        break;
      default:
        if (c < 0x20U) {
          out += "\\u00";
          out.push_back(kHex[(c >> 4U) & 0x0fU]);
          out.push_back(kHex[c & 0x0fU]);
        } else {
          out.push_back(static_cast<char>(c));
        }
        break;
    }
  }
  out.push_back('"');
  return true;
}

void append_u64(std::string& out, std::uint64_t value) {
  char buffer[32];
  auto result = std::to_chars(buffer, buffer + sizeof(buffer), value);
  out.append(buffer, result.ptr);
}

void append_i64(std::string& out, std::int64_t value) {
  char buffer[32];
  auto result = std::to_chars(buffer, buffer + sizeof(buffer), value);
  out.append(buffer, result.ptr);
}

void append_i128(std::string& out, __int128 value) {
  if (value == 0) {
    out.push_back('0');
    return;
  }
  bool negative = value < 0;
  unsigned __int128 magnitude =
      negative ? static_cast<unsigned __int128>(-(value + 1)) + 1U
               : static_cast<unsigned __int128>(value);
  char buffer[64];
  char* cursor = buffer + sizeof(buffer);
  while (magnitude != 0) {
    *--cursor = static_cast<char>('0' + static_cast<unsigned>(magnitude % 10U));
    magnitude /= 10U;
  }
  if (negative) {
    *--cursor = '-';
  }
  out.append(cursor, buffer + sizeof(buffer));
}

void append_nullable_string(std::string& out, bool present,
                            std::string_view value) {
  if (present) {
    append_json_string(out, value);
  } else {
    out += "null";
  }
}

void append_nullable_u64(std::string& out, bool present, std::uint64_t value) {
  if (present) {
    append_u64(out, value);
  } else {
    out += "null";
  }
}

struct IoFile {
  std::FILE* file = nullptr;
  bool owns = false;
  bool failed = false;
  std::uint64_t bytes_written = 0;

  bool open(const std::string& path) {
    if (path == "-" || path.empty()) {
      file = stdout;
      owns = false;
    } else {
      file = std::fopen(path.c_str(), "wb");
      owns = true;
    }
    if (file == nullptr) {
      return false;
    }
    std::setvbuf(file, nullptr, _IOFBF, 2U << 20U);
    return true;
  }

  bool write(std::string_view data) {
    if (failed || data.empty()) {
      return !failed;
    }
    const std::size_t written =
        std::fwrite(data.data(), 1, data.size(), file);
    bytes_written += written;
    if (written != data.size()) {
      failed = true;
      return false;
    }
    return true;
  }

  bool flush() {
    if (failed || file == nullptr) {
      return !failed;
    }
    if (std::fflush(file) != 0) {
      failed = true;
      return false;
    }
    return true;
  }

  void close() {
    if (file == nullptr) {
      return;
    }
    flush();
    if (owns) {
      std::fclose(file);
    }
    file = nullptr;
  }
};

struct InputSource {
  std::vector<std::string> paths;
  std::size_t next_path = 0;
  std::FILE* file = nullptr;
  bool stdin_open = false;
  std::vector<char> buffer;
  std::size_t buffer_pos = 0;
  std::size_t buffer_len = 0;
  std::uint64_t offset = 0;
  bool failed = false;
  std::string error;

  explicit InputSource(std::vector<std::string> input_paths)
      : paths(std::move(input_paths)), buffer(1U << 20U) {
    if (paths.empty()) {
      paths.emplace_back("-");
    }
  }

  ~InputSource() { close_current(); }

  void close_current() {
    if (file != nullptr && file != stdin) {
      std::fclose(file);
    }
    file = nullptr;
    stdin_open = false;
  }

  bool open_next() {
    close_current();
    while (next_path < paths.size()) {
      const std::string& path = paths[next_path++];
      if (path == "-") {
        file = stdin;
        stdin_open = true;
      } else {
        file = std::fopen(path.c_str(), "rb");
      }
      if (file == nullptr) {
        failed = true;
        error = "cannot open input '" + path + "': " + std::strerror(errno);
        return false;
      }
      buffer_pos = 0;
      buffer_len = 0;
      return true;
    }
    return false;
  }

  bool fill_buffer() {
    for (;;) {
      if (file == nullptr && !open_next()) {
        return false;
      }
      buffer_len = std::fread(buffer.data(), 1, buffer.size(), file);
      buffer_pos = 0;
      if (buffer_len != 0) {
        return true;
      }
      if (std::ferror(file)) {
        failed = true;
        error = "error while reading input";
        close_current();
        return false;
      }
      if (std::feof(file)) {
        close_current();
        if (next_path < paths.size()) {
          continue;
        }
      }
      return false;
    }
  }

  bool read_line(std::string& line, std::uint64_t& start_offset,
                 std::uint64_t& byte_length) {
    line.clear();
    start_offset = offset;
    bool saw_data = false;
    for (;;) {
      if (buffer_pos == buffer_len && !fill_buffer()) {
        if (!saw_data) {
          return false;
        }
        byte_length = offset - start_offset;
        return true;
      }
      saw_data = true;
      const char* begin = buffer.data() + buffer_pos;
      const char* newline = static_cast<const char*>(
          std::memchr(begin, '\n', buffer_len - buffer_pos));
      if (newline == nullptr) {
        const std::size_t length = buffer_len - buffer_pos;
        line.append(begin, length);
        offset += length;
        buffer_pos = buffer_len;
        continue;
      }
      const std::size_t length =
          static_cast<std::size_t>(newline - begin);
      line.append(begin, length);
      offset += length + 1;
      buffer_pos += length + 1;
      byte_length = offset - start_offset;
      return true;
    }
  }
};

std::uint64_t process_peak_rss_kib() {
  struct rusage usage {};
  if (getrusage(RUSAGE_SELF, &usage) != 0) {
    return 0;
  }
  if (usage.ru_maxrss < 0) {
    return 0;
  }
  return static_cast<std::uint64_t>(usage.ru_maxrss);
}

class LatencyHistogram {
 public:
  static constexpr std::uint64_t kSubBins = 8;
  static constexpr std::uint64_t kMaxExponent = 42;
  static constexpr std::size_t kBinCount =
      static_cast<std::size_t>((kMaxExponent + 1) * kSubBins);

  void add(std::uint64_t nanoseconds) {
    ++count_;
    const std::size_t bin = bin_for(nanoseconds);
    if (bins_[bin] != std::numeric_limits<std::uint32_t>::max()) {
      ++bins_[bin];
    }
    if (nanoseconds > max_) {
      max_ = nanoseconds;
    }
  }

  std::uint64_t count() const { return count_; }
  std::uint64_t max() const { return max_; }

  std::uint64_t quantile_upper_bound(double quantile) const {
    if (count_ == 0) {
      return 0;
    }
    const std::uint64_t target = static_cast<std::uint64_t>(
        std::ceil(quantile * static_cast<double>(count_)));
    std::uint64_t cumulative = 0;
    for (std::size_t i = 0; i < bins_.size(); ++i) {
      cumulative += bins_[i];
      if (cumulative >= target) {
        return std::min(bin_upper_edge(i), max_);
      }
    }
    return max_;
  }

 private:
  static std::size_t bin_for(std::uint64_t nanoseconds) {
    if (nanoseconds < 2) {
      return static_cast<std::size_t>(nanoseconds);
    }
    unsigned exponent = 63U - static_cast<unsigned>(__builtin_clzll(nanoseconds));
    if (exponent > kMaxExponent) {
      return kBinCount - 1;
    }
    const std::uint64_t base = std::uint64_t{1} << exponent;
    const std::uint64_t remainder = nanoseconds - base;
    const std::uint64_t sub =
        (remainder * kSubBins) >> exponent;
    return static_cast<std::size_t>(exponent * kSubBins +
                                    std::min(sub, kSubBins - 1));
  }

  static std::uint64_t bin_upper_edge(std::size_t bin) {
    if (bin == kBinCount - 1) {
      return std::numeric_limits<std::uint64_t>::max();
    }
    if (bin < 2) {
      return bin == 0 ? 1 : 2;
    }
    const std::uint64_t exponent = bin / kSubBins;
    const std::uint64_t sub = bin % kSubBins;
    const std::uint64_t base = std::uint64_t{1} << exponent;
    return base + ((sub + 1) * base) / kSubBins;
  }

  std::array<std::uint32_t, kBinCount> bins_{};
  std::uint64_t count_ = 0;
  std::uint64_t max_ = 0;
};

struct BatchStats {
  std::uint64_t blocks = 0;
  std::uint64_t bytes = 0;
  LatencyHistogram latency;
  std::uint64_t peak_rss_kib = 0;
};

struct BandStats {
  std::uint64_t blocks = 0;
  std::uint64_t declared_channels = 0;
  std::uint64_t valid_channels = 0;
  std::uint64_t zero_valid_blocks = 0;
  std::uint64_t nonempty_mask_blocks = 0;
  std::uint64_t declared_index_min = 0;
  std::uint64_t declared_index_max = 0;
  bool has_declared_index_span = false;
  std::uint64_t valid_index_min = 0;
  std::uint64_t valid_index_max = 0;
  bool has_valid_index_span = false;
  std::uint64_t zero_power_channels = 0;
  std::uint64_t nonzero_power_channels = 0;
  std::int64_t power_min = 0;
  std::int64_t power_max = 0;
  bool has_power = false;
  __int128 power_sum = 0;
};

struct GlobalStats {
  std::uint64_t blocks = 0;
  std::uint64_t bytes = 0;
  std::uint64_t accepted = 0;
  std::uint64_t rejected = 0;
  std::uint64_t accepted_channels = 0;
  std::uint64_t valid_channels = 0;
  LatencyHistogram latency;
  std::uint64_t peak_rss_kib = 0;
  std::map<std::string, std::uint64_t> reject_categories;
};

struct AnalyzeOptions {
  std::vector<std::string> inputs;
  std::string output_path;
  std::string resend_path;
  std::string summary_path;
  std::uint64_t batch_size = 4096;
  bool quiet = false;
};

unsigned __int128 absolute_i128(__int128 value) {
  return value < 0 ? static_cast<unsigned __int128>(-(value + 1)) + 1U
                   : static_cast<unsigned __int128>(value);
}

int update_band_stats(BandStats& stats, const ParsedRecord& record) {
  ++stats.blocks;
  stats.declared_channels += record.channel_total;
  stats.valid_channels += record.powers.size();
  if (record.powers.empty()) {
    ++stats.zero_valid_blocks;
  }
  if (record.mask_length != 0) {
    ++stats.nonempty_mask_blocks;
  }

  if (record.channel_total != 0) {
    if (!stats.has_declared_index_span) {
      stats.declared_index_min = 0;
      stats.declared_index_max = record.channel_total - 1;
      stats.has_declared_index_span = true;
    } else {
      stats.declared_index_max =
          std::max(stats.declared_index_max, record.channel_total - 1);
    }
  }

  if (!record.indices.empty()) {
    if (!stats.has_valid_index_span) {
      stats.valid_index_min = record.indices.front();
      stats.valid_index_max = record.indices.back();
      stats.has_valid_index_span = true;
    } else {
      stats.valid_index_min =
          std::min(stats.valid_index_min, record.indices.front());
      stats.valid_index_max =
          std::max(stats.valid_index_max, record.indices.back());
    }
  }

  for (std::int64_t power : record.powers) {
    if (!stats.has_power) {
      stats.power_min = power;
      stats.power_max = power;
      stats.has_power = true;
    } else {
      stats.power_min = std::min(stats.power_min, power);
      stats.power_max = std::max(stats.power_max, power);
    }
    stats.power_sum += static_cast<__int128>(power);
    if (power == 0) {
      ++stats.zero_power_channels;
    } else {
      ++stats.nonzero_power_channels;
    }
  }
  return 0;
}

void append_common_block_prefix(std::string& out, const ParsedRecord& record,
                                std::uint64_t record_start,
                                std::uint64_t record_no) {
  out += "{\"kind\":\"block\",\"batch\":";
  append_nullable_string(out, record.has_batch, record.batch);
  out += ",\"band\":";
  append_nullable_string(out, record.has_band, record.band);
  out += ",\"record_start\":";
  append_u64(out, record_start);
  out += ",\"record_no\":";
  append_u64(out, record_no);
  out += ",\"arrival\":";
  append_nullable_u64(out, record.has_arrival, record.arrival);
  out += ",\"range\":";
  append_nullable_string(out, record.has_range, record.range);
}

void emit_accepted_event(std::string& out, const ParsedRecord& record,
                         std::uint64_t record_start,
                         std::uint64_t record_no) {
  out.clear();
  append_common_block_prefix(out, record, record_start, record_no);
  out += ",\"status\":\"accepted\",\"channel_total\":";
  append_u64(out, record.channel_total);
  out += ",\"valid_count\":";
  append_u64(out, record.powers.size());
  out += ",\"powers\":[";
  for (std::size_t i = 0; i < record.powers.size(); ++i) {
    if (i != 0) {
      out.push_back(',');
    }
    append_i64(out, record.powers[i]);
  }
  out += "],\"indices\":[";
  for (std::size_t i = 0; i < record.indices.size(); ++i) {
    if (i != 0) {
      out.push_back(',');
    }
    append_u64(out, record.indices[i]);
  }
  out += "]}\n";
}

void emit_rejected_event(std::string& out, const ParsedRecord& record,
                         std::uint64_t record_start,
                         std::uint64_t record_no) {
  out.clear();
  append_common_block_prefix(out, record, record_start, record_no);
  out += ",\"status\":\"rejected\",\"channel_total\":";
  append_nullable_u64(out, record.has_channel_total, record.channel_total);
  out += ",\"reject_category\":";
  append_json_string(out, record.reject_category);
  out += ",\"reject_field\":";
  append_json_string(out, record.reject_field == nullptr ? "record"
                                                         : record.reject_field);
  out += ",\"reject_offset\":";
  append_nullable_u64(out, record.has_reject_offset, record.reject_offset);
  out += ",\"reject_detail\":";
  append_json_string(out, record.reject_detail);
  out += "}\n";
}

void emit_resend_event(std::string& out, const ParsedRecord& record,
                       std::uint64_t record_start, std::uint64_t record_no) {
  out.clear();
  out += "{\"kind\":\"resend\",\"batch\":";
  append_nullable_string(out, record.has_batch, record.batch);
  out += ",\"band\":";
  append_nullable_string(out, record.has_band, record.band);
  out += ",\"record_start\":";
  append_u64(out, record_start);
  out += ",\"record_no\":";
  append_u64(out, record_no);
  out += ",\"arrival\":";
  append_nullable_u64(out, record.has_arrival, record.arrival);
  out += ",\"reject_category\":";
  append_json_string(out, record.reject_category);
  out += ",\"reject_field\":";
  append_json_string(out, record.reject_field == nullptr ? "record"
                                                         : record.reject_field);
  out += "}\n";
}

void append_ns_and_ms(std::string& out, const char* ns_key,
                      std::uint64_t nanoseconds) {
  out += ",\"";
  out += ns_key;
  out += "\":";
  append_u64(out, nanoseconds);
  const double milliseconds =
      static_cast<double>(nanoseconds) / 1000000.0;
  char buffer[64];
  const int length = std::snprintf(buffer, sizeof(buffer), "%.6f", milliseconds);
  out += ",\"";
  const std::size_t key_length = std::strlen(ns_key);
  if (key_length >= 3 && std::strcmp(ns_key + key_length - 3, "_ns") == 0) {
    out.append(ns_key, key_length - 3);
    out += "_ms\":";
  } else {
    out += ns_key;
    out += "_ms\":";
  }
  out.append(buffer, static_cast<std::size_t>(length));
}

void emit_band_summary(std::string& out, const std::string& band,
                       const BandStats& stats) {
  out.clear();
  out += "{\"kind\":\"band\",\"band\":";
  append_json_string(out, band);
  out += ",\"accepted_blocks\":";
  append_u64(out, stats.blocks);
  out += ",\"declared_channels\":";
  append_u64(out, stats.declared_channels);
  out += ",\"participating_valid_channels\":";
  append_u64(out, stats.valid_channels);
  out += ",\"declared_index_span\":";
  if (stats.has_declared_index_span) {
    out += "{\"min\":";
    append_u64(out, stats.declared_index_min);
    out += ",\"max\":";
    append_u64(out, stats.declared_index_max);
    out += "}";
  } else {
    out += "null";
  }
  out += ",\"valid_index_span\":";
  if (stats.has_valid_index_span) {
    out += "{\"min\":";
    append_u64(out, stats.valid_index_min);
    out += ",\"max\":";
    append_u64(out, stats.valid_index_max);
    out += "}";
  } else {
    out += "null";
  }
  out += ",\"zero_valid_blocks\":";
  append_u64(out, stats.zero_valid_blocks);
  out += ",\"nonempty_mask_blocks\":";
  append_u64(out, stats.nonempty_mask_blocks);
  out += ",\"power_occupancy\":{\"sum\":";
  append_i128(out, stats.power_sum);
  out += ",\"min\":";
  if (stats.has_power) {
    append_i64(out, stats.power_min);
  } else {
    out += "null";
  }
  out += ",\"max\":";
  if (stats.has_power) {
    append_i64(out, stats.power_max);
  } else {
    out += "null";
  }
  out += ",\"mean\":";
  if (stats.valid_channels != 0) {
    long double mean = 0;
    if (stats.power_sum >= 0) {
      mean = static_cast<long double>(stats.power_sum) /
             static_cast<long double>(stats.valid_channels);
    } else {
      mean = -static_cast<long double>(absolute_i128(stats.power_sum)) /
             static_cast<long double>(stats.valid_channels);
    }
    char buffer[64];
    std::snprintf(buffer, sizeof(buffer), "%.6Lf", mean);
    out += buffer;
  } else {
    out += "null";
  }
  out += ",\"zero_power_channels\":";
  append_u64(out, stats.zero_power_channels);
  out += ",\"nonzero_power_channels\":";
  append_u64(out, stats.nonzero_power_channels);
  out += "},\"valid_ratio\":";
  if (stats.declared_channels == 0) {
    out += "null";
  } else {
    char buffer[64];
    std::snprintf(
        buffer, sizeof(buffer), "%.9f",
        static_cast<double>(stats.valid_channels) /
            static_cast<double>(stats.declared_channels));
    out += buffer;
  }
  out += "}\n";
}

void emit_batch_summary(std::string& out, const std::string& batch,
                        const BatchStats& stats,
                        std::uint64_t global_peak_rss_kib) {
  out.clear();
  out += "{\"kind\":\"batch\",\"batch\":";
  append_json_string(out, batch);
  out += ",\"blocks\":";
  append_u64(out, stats.blocks);
  out += ",\"bytes\":";
  append_u64(out, stats.bytes);
  const std::uint64_t p95 = stats.latency.quantile_upper_bound(0.95);
  append_ns_and_ms(out, "p95_ns", p95);
  append_ns_and_ms(out, "max_ns", stats.latency.max());
  out += ",\"peak_rss_kib\":";
  append_u64(out, std::max(stats.peak_rss_kib, global_peak_rss_kib));
  out += "}\n";
}

void emit_final_summary(std::string& out, const GlobalStats& stats,
                        std::uint64_t elapsed_ns) {
  out.clear();
  out += "{\"kind\":\"summary\",\"blocks\":";
  append_u64(out, stats.blocks);
  out += ",\"accepted_blocks\":";
  append_u64(out, stats.accepted);
  out += ",\"rejected_blocks\":";
  append_u64(out, stats.rejected);
  out += ",\"bytes\":";
  append_u64(out, stats.bytes);
  out += ",\"accepted_channel_total\":";
  append_u64(out, stats.accepted_channels);
  out += ",\"participating_valid_channels\":";
  append_u64(out, stats.valid_channels);
  append_ns_and_ms(out, "p95_ns", stats.latency.quantile_upper_bound(0.95));
  append_ns_and_ms(out, "max_ns", stats.latency.max());
  out += ",\"peak_rss_kib\":";
  append_u64(out, stats.peak_rss_kib);
  out += ",\"elapsed_ns\":";
  append_u64(out, elapsed_ns);
  double mib_per_second = 0.0;
  if (elapsed_ns != 0) {
    mib_per_second =
        (static_cast<double>(stats.bytes) / (1024.0 * 1024.0)) /
        (static_cast<double>(elapsed_ns) / 1000000000.0);
  }
  char buffer[64];
  std::snprintf(buffer, sizeof(buffer), "%.6f", mib_per_second);
  out += ",\"throughput_mib_s\":";
  out += buffer;
  out += ",\"rejection_categories\":{";
  bool first = true;
  for (const auto& [category, count] : stats.reject_categories) {
    if (!first) {
      out.push_back(',');
    }
    first = false;
    append_json_string(out, category);
    out.push_back(':');
    append_u64(out, count);
  }
  out += "}}\n";
}

bool emit_all_summaries(IoFile& summary, std::string& scratch,
                        const std::map<std::string, BandStats>& bands,
                        const std::map<std::string, BatchStats>& batches,
                        const GlobalStats& global,
                        std::uint64_t elapsed_ns) {
  for (const auto& [band, stats] : bands) {
    emit_band_summary(scratch, band, stats);
    if (!summary.write(scratch)) {
      return false;
    }
  }
  for (const auto& [batch, stats] : batches) {
    emit_batch_summary(scratch, batch, stats, global.peak_rss_kib);
    if (!summary.write(scratch)) {
      return false;
    }
  }
  emit_final_summary(scratch, global, elapsed_ns);
  return summary.write(scratch);
}

int run_analyze(const AnalyzeOptions& options) {
  const std::string effective_output =
      options.output_path.empty() ? "-" : options.output_path;
  if (!options.summary_path.empty() &&
      options.summary_path == effective_output) {
    std::fprintf(stderr,
                 "gsb: --output and --summary-output must be different files\n");
    return 2;
  }
  if (!options.resend_path.empty() &&
      options.resend_path == effective_output) {
    std::fprintf(stderr,
                 "gsb: --output and --resend-output must be different files\n");
    return 2;
  }
  if (!options.resend_path.empty() &&
      options.resend_path == options.summary_path) {
    std::fprintf(stderr,
                 "gsb: --resend-output and --summary-output must be different "
                 "files\n");
    return 2;
  }

  IoFile output;
  if (!output.open(effective_output)) {
    std::fprintf(stderr, "gsb: cannot open output '%s': %s\n",
                 effective_output.c_str(), std::strerror(errno));
    return 2;
  }

  IoFile resend;
  if (!options.resend_path.empty()) {
    if (!resend.open(options.resend_path)) {
      std::fprintf(stderr, "gsb: cannot open resend output '%s': %s\n",
                   options.resend_path.c_str(), std::strerror(errno));
      output.close();
      return 2;
    }
  }

  IoFile summary;
  bool summary_is_output = options.summary_path.empty();
  if (summary_is_output) {
    summary.file = output.file;
    summary.owns = false;
  } else if (!summary.open(options.summary_path)) {
    std::fprintf(stderr, "gsb: cannot open summary output '%s': %s\n",
                 options.summary_path.c_str(), std::strerror(errno));
    resend.close();
    output.close();
    return 2;
  }

  InputSource input(options.inputs);
  std::string line;
  line.reserve(1U << 16U);
  std::string event;
  event.reserve(1U << 16U);
  std::string summary_scratch;
  summary_scratch.reserve(1U << 12U);

  ParsedRecord record;
  GlobalStats global;
  std::map<std::string, BatchStats> batches;
  std::map<std::string, BandStats> bands;

  const auto run_start = std::chrono::steady_clock::now();
  global.peak_rss_kib = process_peak_rss_kib();
  std::uint64_t record_no = 0;
  bool first_record = true;
  bool output_ok = true;

  std::uint64_t start_offset = 0;
  std::uint64_t record_bytes = 0;
  while (input.read_line(line, start_offset, record_bytes)) {
    ++record_no;
    std::string_view view(line.data(), line.size());
    if (first_record) {
      first_record = false;
      if (view.size() >= 3 &&
          static_cast<unsigned char>(view[0]) == 0xefU &&
          static_cast<unsigned char>(view[1]) == 0xbbU &&
          static_cast<unsigned char>(view[2]) == 0xbfU) {
        view.remove_prefix(3);
      }
    }
    if (!view.empty() && view.back() == '\r') {
      view.remove_suffix(1);
    }

    const auto block_start = std::chrono::steady_clock::now();
    parse_record(view, record);

    ++global.blocks;
    global.bytes += record_bytes;
    BatchStats* batch_stats = nullptr;
    if (record.has_batch) {
      batch_stats = &batches[std::string(record.batch)];
      ++batch_stats->blocks;
      batch_stats->bytes += record_bytes;
    }

    if (record.accepted) {
      ++global.accepted;
      global.accepted_channels += record.channel_total;
      global.valid_channels += record.powers.size();
      update_band_stats(bands[std::string(record.band)], record);
      emit_accepted_event(event, record, start_offset, record_no);
      if (!output.write(event)) {
        output_ok = false;
        break;
      }
    } else {
      ++global.rejected;
      ++global.reject_categories[record.reject_category == nullptr
                                     ? "UNKNOWN"
                                     : record.reject_category];
      emit_rejected_event(event, record, start_offset, record_no);
      if (!output.write(event)) {
        output_ok = false;
        break;
      }
      if (!options.resend_path.empty()) {
        emit_resend_event(event, record, start_offset, record_no);
        if (!resend.write(event)) {
          output_ok = false;
          break;
        }
      }
    }

    if (record_no % options.batch_size == 0) {
      global.peak_rss_kib =
          std::max(global.peak_rss_kib, process_peak_rss_kib());
      if (batch_stats != nullptr) {
        batch_stats->peak_rss_kib =
            std::max(batch_stats->peak_rss_kib, global.peak_rss_kib);
      }
    }

    const auto block_end = std::chrono::steady_clock::now();
    const auto latency = std::chrono::duration_cast<std::chrono::nanoseconds>(
                             block_end - block_start)
                             .count();
    const std::uint64_t latency_ns =
        latency < 0 ? 0 : static_cast<std::uint64_t>(latency);
    global.latency.add(latency_ns);
    if (batch_stats != nullptr) {
      batch_stats->latency.add(latency_ns);
    }
  }

  if (input.failed) {
    std::fprintf(stderr, "gsb: %s\n", input.error.c_str());
    output_ok = false;
  }

  global.peak_rss_kib =
      std::max(global.peak_rss_kib, process_peak_rss_kib());
  const auto run_end = std::chrono::steady_clock::now();
  const auto elapsed = std::chrono::duration_cast<std::chrono::nanoseconds>(
                           run_end - run_start)
                           .count();
  const std::uint64_t elapsed_ns =
      elapsed < 0 ? 0 : static_cast<std::uint64_t>(elapsed);

  if (output_ok) {
    if (!emit_all_summaries(summary, summary_scratch, bands, batches, global,
                            elapsed_ns)) {
      output_ok = false;
    }
  }

  if (!output.flush()) {
    output_ok = false;
  }
  if (summary_is_output) {
    summary.file = nullptr;
  } else if (!summary.flush()) {
    output_ok = false;
  }
  if (!resend.flush()) {
    output_ok = false;
  }

  if (!output_ok) {
    std::fprintf(stderr, "gsb: output write failed: %s\n",
                 std::strerror(errno));
  } else if (!options.quiet) {
    const double mib_per_second =
        elapsed_ns == 0
            ? 0.0
            : (static_cast<double>(global.bytes) / (1024.0 * 1024.0)) /
                  (static_cast<double>(elapsed_ns) / 1000000000.0);
    std::fprintf(
        stderr,
        "gsb: blocks=%llu accepted=%llu rejected=%llu bytes=%llu "
        "mib/s=%.2f p95_ms=%.3f max_ms=%.3f peak_rss_kib=%llu\n",
        static_cast<unsigned long long>(global.blocks),
        static_cast<unsigned long long>(global.accepted),
        static_cast<unsigned long long>(global.rejected),
        static_cast<unsigned long long>(global.bytes), mib_per_second,
        static_cast<double>(
            global.latency.quantile_upper_bound(0.95)) /
            1000000.0,
        static_cast<double>(global.latency.max()) / 1000000.0,
        static_cast<unsigned long long>(global.peak_rss_kib));
  }

  summary.close();
  resend.close();
  output.close();
  return output_ok ? 0 : 1;
}

struct Rng {
  std::uint64_t state;
  explicit Rng(std::uint64_t seed) : state(seed == 0 ? 1 : seed) {}
  std::uint64_t next() {
    state ^= state << 13U;
    state ^= state >> 7U;
    state ^= state << 17U;
    return state;
  }
};

void append_mask_shape(std::string& line, std::uint64_t channels,
                       std::uint64_t ordinal, Rng& rng) {
  if (ordinal % 100 == 0) {
    return;
  }
  if (ordinal % 100 == 1) {
    line.append(static_cast<std::size_t>(channels), '1');
    return;
  }
  if (ordinal % 100 == 2) {
    line.append(static_cast<std::size_t>(channels), '0');
    return;
  }
  if (ordinal % 100 == 3) {
    line.push_back('1');
    if (channels > 1) {
      line.append(static_cast<std::size_t>(channels - 1), '0');
    }
    return;
  }
  if (ordinal % 100 == 4) {
    if (channels > 1) {
      line.append(static_cast<std::size_t>(channels - 1), '0');
    }
    line.push_back('1');
    return;
  }
  for (std::uint64_t i = 0; i < channels; ++i) {
    line.push_back(((rng.next() >> 63U) & 1U) != 0 ? '1' : '0');
  }
}

struct GenerateOptions {
  std::string output_path;
  std::string report_path;
  std::uint64_t blocks = 24000;
  std::uint64_t target_mib = 96;
  std::uint64_t min_channels = 10000000;
  std::uint64_t seed = 42;
  std::uint64_t bands = 128;
  std::uint64_t batches = 32;
  std::uint64_t anomaly_percent = 14;
};

int run_generate(const GenerateOptions& options) {
  if (options.output_path.empty()) {
    std::fprintf(stderr, "gsb generate: --out is required\n");
    return 2;
  }
  IoFile output;
  if (!output.open(options.output_path)) {
    std::fprintf(stderr, "gsb generate: cannot open '%s': %s\n",
                 options.output_path.c_str(), std::strerror(errno));
    return 2;
  }

  Rng rng(options.seed);
  std::string line;
  line.reserve(1U << 16U);
  std::uint64_t ordinal = 0;
  std::uint64_t total_channels = 0;
  std::uint64_t empty_masks = 0;
  std::uint64_t length_mismatches = 0;
  std::uint64_t invalid_mask_chars = 0;
  std::uint64_t missing_fields = 0;
  const std::uint64_t target_bytes = options.target_mib * (1U << 20U);
  const std::uint64_t base_channels =
      std::max<std::uint64_t>(1, (options.min_channels + options.blocks - 1) /
                                     options.blocks);

  while (ordinal < options.blocks || total_channels < options.min_channels ||
         output.bytes_written < target_bytes) {
    const std::uint64_t i = ordinal++;
    const std::uint64_t anomaly_slot =
        options.anomaly_percent == 0 ? 100 : (i % 100U);
    const bool anomaly =
        options.anomaly_percent != 0 &&
        anomaly_slot < options.anomaly_percent;
    const bool empty_mask = anomaly && anomaly_slot < 5;
    const bool length_mismatch =
        anomaly && anomaly_slot >= 5 && anomaly_slot < 10;
    const bool invalid_char =
        anomaly && anomaly_slot >= 10 && anomaly_slot < 12;
    const bool missing_field =
        anomaly && anomaly_slot >= 12 && anomaly_slot < 14;

    std::uint64_t channels = base_channels + (rng.next() % 17U);
    if (i % 1009U == 7U && !length_mismatch) {
      channels = 1;
    }
    total_channels += channels;

    line.clear();
    line += "OBS_";
    append_u64(line, i % std::max<std::uint64_t>(1, options.batches));
    line.push_back('\t');
    line += "BAND_";
    append_u64(line, (i * 17U + i / 7U) % std::max<std::uint64_t>(1, options.bands));
    line.push_back('\t');
    append_u64(line, channels);
    line.push_back('\t');

    std::string mask;
    mask.reserve(static_cast<std::size_t>(channels + 1));
    if (empty_mask) {
      ++empty_masks;
    } else if (channels == 1) {
      mask = "1";
    } else {
      append_mask_shape(mask, channels, i, rng);
      if (length_mismatch) {
        if ((i & 1U) == 0) {
          mask.resize(mask.size() - 1);
        } else {
          mask.push_back('1');
        }
        ++length_mismatches;
      } else if (invalid_char) {
        const std::size_t at = static_cast<std::size_t>(
            rng.next() % std::max<std::uint64_t>(1, mask.size()));
        mask[at] = (i & 1U) == 0 ? 'x' : '2';
        ++invalid_mask_chars;
      }
    }
    line += mask;
    line.push_back('\t');

    for (std::uint64_t channel = 0; channel < channels; ++channel) {
      if (channel != 0) {
        line.push_back(',');
      }
      const std::uint64_t power = 100000000ULL + (rng.next() % 900000000ULL);
      append_u64(line, power);
    }
    line.push_back('\t');
    append_u64(line, i + 1);
    line.push_back('\t');
    line += "G";
    line.push_back(static_cast<char>('0' + static_cast<int>(i % 4U)));

    if (missing_field) {
      const std::size_t arrival_tab = line.rfind('\t');
      if (arrival_tab != std::string::npos) {
        const std::size_t previous_tab = line.rfind('\t', arrival_tab - 1);
        if (previous_tab != std::string::npos) {
          line.resize(previous_tab);
        }
      }
      ++missing_fields;
    }
    line.push_back('\n');
    if (!output.write(line)) {
      std::fprintf(stderr, "gsb generate: write failed: %s\n",
                   std::strerror(errno));
      output.close();
      return 1;
    }
  }

  if (!output.flush()) {
    std::fprintf(stderr, "gsb generate: flush failed: %s\n",
                 std::strerror(errno));
    output.close();
    return 1;
  }
  output.close();

  const std::uint64_t malformed =
      empty_masks + length_mismatches + invalid_mask_chars + missing_fields;
  if (!options.report_path.empty()) {
    IoFile report;
    if (!report.open(options.report_path)) {
      std::fprintf(stderr, "gsb generate: cannot open report '%s': %s\n",
                   options.report_path.c_str(), std::strerror(errno));
      return 2;
    }
    std::string json;
    json.reserve(512);
    json += "{\"blocks\":";
    append_u64(json, ordinal);
    json += ",\"bytes\":";
    append_u64(json, output.bytes_written);
    json += ",\"declared_channels\":";
    append_u64(json, total_channels);
    json += ",\"empty_masks\":";
    append_u64(json, empty_masks);
    json += ",\"length_mismatches\":";
    append_u64(json, length_mismatches);
    json += ",\"invalid_mask_chars\":";
    append_u64(json, invalid_mask_chars);
    json += ",\"missing_fields\":";
    append_u64(json, missing_fields);
    json += ",\"malformed\":";
    append_u64(json, malformed);
    json += ",\"seed\":";
    append_u64(json, options.seed);
    json += "}\n";
    if (!report.write(json) || !report.flush()) {
      report.close();
      return 1;
    }
    report.close();
  }

  std::fprintf(
      stderr,
      "gsb generate: blocks=%llu bytes=%llu channels=%llu empty_masks=%llu "
      "length_mismatches=%llu invalid_chars=%llu missing_fields=%llu\n",
      static_cast<unsigned long long>(ordinal),
      static_cast<unsigned long long>(output.bytes_written),
      static_cast<unsigned long long>(total_channels),
      static_cast<unsigned long long>(empty_masks),
      static_cast<unsigned long long>(length_mismatches),
      static_cast<unsigned long long>(invalid_mask_chars),
      static_cast<unsigned long long>(missing_fields));
  return 0;
}

int run_selftest() {
  struct Case {
    const char* line;
    bool accepted;
    const char* category;
    std::uint64_t valid_count;
    const char* expected_powers;
    const char* expected_indices;
  };
  const std::array<Case, 14> cases = {{
      {"b\tf\t5\t11111\t1,2,3,4,5\t1\tg", true, nullptr, 5, "1,2,3,4,5",
       "0,1,2,3,4"},
      {"b\tf\t5\t\t7,8,9,10,11\t2\tg", true, nullptr, 0, "", ""},
      {"b\tf\t5\t00000\t7,8,9,10,11\t3\tg", true, nullptr, 0, "", ""},
      {"b\tf\t5\t10000\t7,8,9,10,11\t4\tg", true, nullptr, 1, "7", "0"},
      {"b\tf\t5\t00001\t7,8,9,10,11\t5\tg", true, nullptr, 1, "11", "4"},
      {"b\tf\t1\t1\t42\t6\tg", true, nullptr, 1, "42", "0"},
      {"b\tf\t5\t1010\t1,2,3,4,5\t7\tg", false,
       kCategoryMaskLength, 0, "", ""},
      {"b\tf\t5\t101010\t1,2,3,4,5\t8\tg", false,
       kCategoryMaskLength, 0, "", ""},
      {"b\tf\t5\t10x10\t1,2,3,4,5\t9\tg", false, kCategoryMaskChar, 0,
       "", ""},
      {"b\tf\t5\t10101\t1,2\t10\tg", false, kCategoryPowerCount, 0, "", ""},
      {"b\tf\t5\t10101\t1,2,3,4\t11\tg", false, kCategoryPowerCount, 0,
       "", ""},
      {"b\tf\t5\t10101\t1,2,3,4,x\t12\tg", false, kCategoryInvalidPower, 0,
       "", ""},
      {"b\tf\t5\t10101\t1,2,3,4", false, kCategoryMissingField, 0, "", ""},
      {"b\tf\t5\t10101\t1,2,3,4,5", false, kCategoryMissingField, 0, "", ""},
  }};

  std::size_t failures = 0;
  ParsedRecord record;
  for (std::size_t i = 0; i < cases.size(); ++i) {
    const Case& expected = cases[i];
    parse_record(expected.line, record);
    bool ok = record.accepted == expected.accepted;
    if (ok && record.accepted) {
      std::string powers;
      std::string indices;
      for (std::size_t j = 0; j < record.powers.size(); ++j) {
        if (j != 0) {
          powers.push_back(',');
          indices.push_back(',');
        }
        powers += std::to_string(record.powers[j]);
        indices += std::to_string(record.indices[j]);
      }
      ok = record.powers.size() == expected.valid_count &&
           powers == expected.expected_powers &&
           indices == expected.expected_indices;
    } else if (ok) {
      ok = record.reject_category != nullptr &&
           std::strcmp(record.reject_category, expected.category) == 0;
    }
    if (!ok) {
      ++failures;
      std::fprintf(stderr,
                   "gsb selftest: case %zu failed (accepted=%d category=%s)\n",
                   i, record.accepted ? 1 : 0,
                   record.reject_category == nullptr ? "none"
                                                     : record.reject_category);
    }
  }
  if (failures == 0) {
    std::fprintf(stderr, "gsb selftest: %zu cases passed\n", cases.size());
    return 0;
  }
  std::fprintf(stderr, "gsb selftest: %zu failures\n", failures);
  return 1;
}

void print_usage(std::FILE* file) {
  std::fprintf(
      file,
      "Usage:\n"
      "  gsb analyze [options] [INPUT ...]\n"
      "  gsb generate --out FILE [options]\n"
      "  gsb selftest\n"
      "\n"
      "Analyze UTF-8 TSV sampling blocks. Multiple INPUT paths are treated as\n"
      "one concatenated byte stream, so records may cross file boundaries.\n"
      "With no INPUT, stdin is read. Output is JSON Lines.\n"
      "\n"
      "Analyze options:\n"
      "  -o, --output FILE          block results (default: stdout)\n"
      "      --resend-output FILE   separate resend-list JSON Lines\n"
      "      --summary-output FILE  band, batch, and final summaries\n"
      "      --batch-size N         resource sampling hint (default 4096)\n"
      "  -q, --quiet                suppress the stderr run summary\n"
      "  -h, --help                 show this help\n"
      "\n"
      "Generate options:\n"
      "      --out FILE             required corpus path\n"
      "      --blocks N             minimum blocks (default 24000)\n"
      "      --target-mib N         minimum corpus size (default 96)\n"
      "      --min-channels N       minimum declared channels (default 10000000)\n"
      "      --seed N               deterministic RNG seed (default 42)\n"
      "      --bands N              distinct band identifiers (default 128)\n"
      "      --obs-batches N        distinct observation batches (default 32)\n"
      "      --anomaly-percent N    malformed share, max 14 (default 14)\n"
      "      --report FILE          write generator counters as JSON\n"
      "\n"
      "Examples:\n"
      "  gsb analyze corpus.tsv > ledger.jsonl\n"
      "  cat part-* | gsb analyze --batch-size 257 --resend-output resend.jsonl\n"
      "  gsb generate --out corpus.tsv --target-mib 96 --blocks 24000\n");
}

bool option_value(int& index, int argc, char** argv, std::string& value) {
  std::string argument = argv[index];
  const std::size_t equals = argument.find('=');
  if (equals != std::string::npos) {
    value = argument.substr(equals + 1);
    return true;
  }
  if (index + 1 >= argc) {
    return false;
  }
  value = argv[++index];
  return true;
}

bool parse_u64_option(const std::string& text, std::uint64_t& value) {
  return parse_u64(text, value);
}

}  // namespace

int main(int argc, char** argv) {
  if (argc <= 1) {
    if (!isatty(STDIN_FILENO)) {
      return run_analyze(AnalyzeOptions{});
    }
    print_usage(stdout);
    return 0;
  }

  std::string command = argv[1];
  if (command == "-h" || command == "--help" || command == "help") {
    print_usage(stdout);
    return 0;
  }
  if (command == "--version") {
    std::printf("gsb 1.0\n");
    return 0;
  }
  if (command == "selftest") {
    return run_selftest();
  }

  if (command == "generate") {
    GenerateOptions options;
    for (int i = 2; i < argc; ++i) {
      std::string arg = argv[i];
      std::string value;
      if (arg == "-h" || arg == "--help") {
        print_usage(stdout);
        return 0;
      } else if (arg == "--out" || arg.rfind("--out=", 0) == 0) {
        if (!option_value(i, argc, argv, value)) {
          std::fprintf(stderr, "gsb: --out requires a value\n");
          return 2;
        }
        options.output_path = value;
      } else if (arg == "--report" || arg.rfind("--report=", 0) == 0) {
        if (!option_value(i, argc, argv, value)) {
          std::fprintf(stderr, "gsb: --report requires a value\n");
          return 2;
        }
        options.report_path = value;
      } else if (arg == "--blocks" || arg.rfind("--blocks=", 0) == 0) {
        if (!option_value(i, argc, argv, value) ||
            !parse_u64_option(value, options.blocks)) {
          std::fprintf(stderr, "gsb: invalid --blocks\n");
          return 2;
        }
      } else if (arg == "--target-mib" ||
                 arg.rfind("--target-mib=", 0) == 0) {
        if (!option_value(i, argc, argv, value) ||
            !parse_u64_option(value, options.target_mib)) {
          std::fprintf(stderr, "gsb: invalid --target-mib\n");
          return 2;
        }
      } else if (arg == "--min-channels" ||
                 arg.rfind("--min-channels=", 0) == 0) {
        if (!option_value(i, argc, argv, value) ||
            !parse_u64_option(value, options.min_channels)) {
          std::fprintf(stderr, "gsb: invalid --min-channels\n");
          return 2;
        }
      } else if (arg == "--seed" || arg.rfind("--seed=", 0) == 0) {
        if (!option_value(i, argc, argv, value) ||
            !parse_u64_option(value, options.seed)) {
          std::fprintf(stderr, "gsb: invalid --seed\n");
          return 2;
        }
      } else if (arg == "--bands" || arg.rfind("--bands=", 0) == 0) {
        if (!option_value(i, argc, argv, value) ||
            !parse_u64_option(value, options.bands)) {
          std::fprintf(stderr, "gsb: invalid --bands\n");
          return 2;
        }
      } else if (arg == "--obs-batches" ||
                 arg.rfind("--obs-batches=", 0) == 0) {
        if (!option_value(i, argc, argv, value) ||
            !parse_u64_option(value, options.batches)) {
          std::fprintf(stderr, "gsb: invalid --obs-batches\n");
          return 2;
        }
      } else if (arg == "--anomaly-percent" ||
                 arg.rfind("--anomaly-percent=", 0) == 0) {
        if (!option_value(i, argc, argv, value) ||
            !parse_u64_option(value, options.anomaly_percent) ||
            options.anomaly_percent > 14) {
          std::fprintf(stderr, "gsb: invalid --anomaly-percent (0..14)\n");
          return 2;
        }
      } else {
        std::fprintf(stderr, "gsb generate: unknown option '%s'\n", arg.c_str());
        return 2;
      }
    }
    if (options.blocks == 0) {
      std::fprintf(stderr, "gsb generate: --blocks must be positive\n");
      return 2;
    }
    return run_generate(options);
  }

  AnalyzeOptions options;
  int index = 1;
  if (command == "analyze") {
    index = 2;
  }
  for (; index < argc; ++index) {
    std::string arg = argv[index];
    std::string value;
    if (arg == "-h" || arg == "--help") {
      print_usage(stdout);
      return 0;
    } else if (arg == "-o" || arg == "--output" ||
               arg.rfind("--output=", 0) == 0) {
      if (!option_value(index, argc, argv, value)) {
        std::fprintf(stderr, "gsb: --output requires a value\n");
        return 2;
      }
      options.output_path = value;
    } else if (arg == "--resend-output" ||
               arg.rfind("--resend-output=", 0) == 0) {
      if (!option_value(index, argc, argv, value)) {
        std::fprintf(stderr, "gsb: --resend-output requires a value\n");
        return 2;
      }
      options.resend_path = value;
    } else if (arg == "--summary-output" ||
               arg.rfind("--summary-output=", 0) == 0) {
      if (!option_value(index, argc, argv, value)) {
        std::fprintf(stderr, "gsb: --summary-output requires a value\n");
        return 2;
      }
      options.summary_path = value;
    } else if (arg == "--batch-size" ||
               arg.rfind("--batch-size=", 0) == 0) {
      if (!option_value(index, argc, argv, value) ||
          !parse_u64_option(value, options.batch_size) ||
          options.batch_size == 0) {
        std::fprintf(stderr, "gsb: invalid --batch-size\n");
        return 2;
      }
    } else if (arg == "-q" || arg == "--quiet") {
      options.quiet = true;
    } else if (arg == "--format") {
      if (!option_value(index, argc, argv, value) ||
          (value != "jsonl" && value != "json")) {
        std::fprintf(stderr, "gsb: only JSON Lines output is supported\n");
        return 2;
      }
    } else if (arg.rfind("--format=", 0) == 0) {
      value = arg.substr(9);
      if (value != "jsonl" && value != "json") {
        std::fprintf(stderr, "gsb: only JSON Lines output is supported\n");
        return 2;
      }
    } else if (arg == "-") {
      options.inputs.push_back(arg);
    } else if (!arg.empty() && arg[0] == '-') {
      std::fprintf(stderr, "gsb: unknown option '%s'\n", arg.c_str());
      return 2;
    } else {
      options.inputs.push_back(arg);
    }
  }

  if (options.inputs.empty() && isatty(STDIN_FILENO)) {
    print_usage(stdout);
    return 0;
  }
  return run_analyze(options);
}
