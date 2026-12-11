#include "nightwatch/archive.hpp"

#include "nightwatch/sha256.hpp"

#include <algorithm>
#include <array>
#include <cerrno>
#include <charconv>
#include <chrono>
#include <cmath>
#include <cstring>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iterator>
#include <limits>
#include <map>
#include <memory>
#include <optional>
#include <queue>
#include <regex>
#include <sstream>
#include <stdexcept>
#include <system_error>
#include <unordered_map>

#include <fcntl.h>
#include <sys/resource.h>
#include <sys/types.h>
#include <unistd.h>

namespace nightwatch {
namespace {

constexpr std::size_t kMaxLineBytes = 4u << 20;
constexpr std::size_t kCoverageRunLimit = 32768;

std::runtime_error usage_error(const std::string& message) {
  return std::runtime_error(message);
}

std::string_view trim_spaces(std::string_view text) {
  while (!text.empty() && text.front() == ' ') text.remove_prefix(1);
  while (!text.empty() && text.back() == ' ') text.remove_suffix(1);
  return text;
}

std::string trim_copy(std::string_view text) {
  return std::string(trim_spaces(text));
}

std::vector<std::string_view> split_view(std::string_view text, char separator) {
  std::vector<std::string_view> parts;
  std::size_t begin = 0;
  while (true) {
    const std::size_t at = text.find(separator, begin);
    if (at == std::string_view::npos) {
      parts.push_back(text.substr(begin));
      break;
    }
    parts.push_back(text.substr(begin, at - begin));
    begin = at + 1;
  }
  return parts;
}

std::string to_lower(std::string_view text) {
  std::string result(text);
  for (char& c : result) {
    if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
  }
  return result;
}

bool parse_unsigned(std::string_view text, std::uint64_t& value) {
  if (text.empty()) return false;
  const auto [end, error] = std::from_chars(text.data(), text.data() + text.size(), value, 10);
  return error == std::errc{} && end == text.data() + text.size();
}

bool parse_signed(std::string_view text, std::int64_t& value) {
  if (text.empty()) return false;
  const auto [end, error] = std::from_chars(text.data(), text.data() + text.size(), value, 10);
  return error == std::errc{} && end == text.data() + text.size();
}

bool decimal_has_internal_space(std::string_view text) {
  for (char c : text) {
    if (c == ' ' || c == '\t') return true;
  }
  return false;
}

std::optional<std::string> render_plain(const DecimalValue& value, std::size_t width) {
  if (value.zero) {
    std::string text = value.negative ? "-0" : "0";
    if (text.size() <= width) return text;
    return std::nullopt;
  }
  std::size_t first = 0;
  while (first < value.digits.size() && value.digits[first] == '0') ++first;
  const std::string_view significant(value.digits.data() + first,
                                     value.digits.size() - first);
  const long long position = static_cast<long long>(significant.size()) +
                             value.exponent - value.fraction_digits;
  long long length = 0;
  if (position <= 0) {
    length = 2 + (-position) + static_cast<long long>(significant.size());
  } else if (position >= static_cast<long long>(significant.size())) {
    length = position;
  } else {
    length = static_cast<long long>(significant.size()) + 1;
  }
  if (length < 0 ||
      static_cast<std::size_t>(length) + (value.negative ? 1u : 0u) > width) {
    return std::nullopt;
  }

  std::string text;
  text.reserve(static_cast<std::size_t>(length) + (value.negative ? 1 : 0));
  if (value.negative) text.push_back('-');
  if (position <= 0) {
    text += "0.";
    text.append(static_cast<std::size_t>(-position), '0');
    text += significant;
  } else if (position >= static_cast<long long>(significant.size())) {
    text += significant;
    text.append(static_cast<std::size_t>(
                    position - static_cast<long long>(significant.size())),
                '0');
  } else {
    const auto point = static_cast<std::size_t>(position);
    text.append(significant.substr(0, point));
    text.push_back('.');
    text.append(significant.substr(point));
  }
  return text;
}

std::optional<std::string> render_scientific(const DecimalValue& value,
                                             std::size_t width) {
  if (value.zero) {
    std::string text = value.negative ? "-0e+0" : "0e+0";
    if (text.size() <= width) return text;
    return std::nullopt;
  }
  std::size_t first = 0;
  while (first < value.digits.size() && value.digits[first] == '0') ++first;
  const std::string_view significant(value.digits.data() + first,
                                     value.digits.size() - first);
  const long long position = static_cast<long long>(significant.size()) +
                             value.exponent - value.fraction_digits;
  const long long exponent = position - 1;

  std::string text;
  if (value.negative) text.push_back('-');
  text.push_back(significant.front());
  if (significant.size() > 1) {
    text.push_back('.');
    text.append(significant.substr(1));
  }
  text.push_back('e');
  text.push_back(exponent >= 0 ? '+' : '-');
  const unsigned long long absolute =
      static_cast<unsigned long long>(exponent >= 0 ? exponent : -exponent);
  text += std::to_string(absolute);
  if (text.size() > width) return std::nullopt;
  return text;
}

struct LayoutIndices {
  std::size_t view_id = 0;
  std::size_t observed_at = 0;
  std::size_t target_brightness = 0;
  std::size_t sky_background = 0;
  std::size_t detection_count = 0;
};

LayoutIndices semantic_indices(const FormatSpec& spec) {
  return {spec.field_index("view_id"), spec.field_index("observed_at"),
          spec.field_index("target_brightness"), spec.field_index("sky_background"),
          spec.field_index("detection_count")};
}

std::vector<DecimalValue> parse_grade_bounds(const FormatSpec& spec) {
  std::vector<DecimalValue> result;
  result.reserve(spec.grades.size());
  for (const GradeSpec& grade : spec.grades) {
    DecimalValue bound;
    if (grade.upper_text == "+inf" || grade.upper_text == "inf") {
      bound.digits = "1";
      bound.exponent = 1000000000LL;
      bound.zero = false;
      result.push_back(std::move(bound));
      continue;
    }
    std::string error;
    if (!parse_decimal(grade.upper_text, bound, error)) {
      throw usage_error("invalid grade upper bound '" + grade.upper_text +
                        "': " + error);
    }
    result.push_back(std::move(bound));
  }
  return result;
}

std::size_t classify_grade(const DecimalValue& value,
                           const std::vector<DecimalValue>& bounds) {
  for (std::size_t i = 0; i < bounds.size(); ++i) {
    if (!decimal_greater_than(value, bounds[i])) return i;
  }
  return bounds.empty() ? 0 : bounds.size() - 1;
}

void ensure_add(std::uint64_t& target, std::uint64_t addend) {
  if (target > std::numeric_limits<std::uint64_t>::max() - addend) {
    throw std::runtime_error("uint64 counter overflow while aggregating archive");
  }
  target += addend;
}

}  // namespace

const FieldSpec& FormatSpec::field(std::string_view name) const {
  return fields.at(field_index(name));
}

std::size_t FormatSpec::field_index(std::string_view name) const {
  for (std::size_t i = 0; i < fields.size(); ++i) {
    if (fields[i].name == name) return i;
  }
  throw usage_error("format spec has no field named '" + std::string(name) + "'");
}

std::string FormatSpec::normalized_layout() const {
  std::ostringstream out;
  out << kLayoutSchema << '\n';
  out << "line_width=" << line_width << '\n';
  for (const FieldSpec& item : fields) {
    static constexpr std::array<std::string_view, 4> type_names = {
        "uint", "int", "decimal", "text"};
    static constexpr std::array<std::string_view, 4> style_names = {
        "preserve", "plain", "scientific", "auto"};
    out << item.name << '|' << item.start << '|' << item.width << '|'
        << type_names[static_cast<int>(item.type)] << '|'
        << style_names[static_cast<int>(item.style)] << '|'
        << (item.alignment == Alignment::Left ? "left" : "right") << '\n';
  }
  for (const GradeSpec& grade : grades) {
    out << "grade|" << grade.label << '|' << grade.upper_text << '\n';
  }
  return out.str();
}

bool parse_decimal(std::string_view text, DecimalValue& value, std::string& error,
                   bool keep_lexeme) {
  value = {};
  if (text.empty()) {
    error = "empty decimal field";
    return false;
  }
  if (decimal_has_internal_space(text)) {
    error = "space inside decimal field";
    return false;
  }

  std::size_t i = 0;
  if (text[i] == '+' || text[i] == '-') {
    value.negative = text[i] == '-';
    ++i;
  }
  std::string digits;
  digits.reserve(text.size());
  long long fraction_digits = 0;
  bool saw_digit = false;
  while (i < text.size() && text[i] >= '0' && text[i] <= '9') {
    digits.push_back(text[i++]);
    saw_digit = true;
  }
  if (i < text.size() && text[i] == '.') {
    ++i;
    while (i < text.size() && text[i] >= '0' && text[i] <= '9') {
      digits.push_back(text[i++]);
      ++fraction_digits;
      saw_digit = true;
    }
  }
  if (!saw_digit) {
    error = "decimal requires at least one digit";
    return false;
  }

  long long exponent = 0;
  if (i < text.size() && (text[i] == 'e' || text[i] == 'E')) {
    ++i;
    bool exponent_negative = false;
    if (i < text.size() && (text[i] == '+' || text[i] == '-')) {
      exponent_negative = text[i] == '-';
      ++i;
    }
    if (i >= text.size() || text[i] < '0' || text[i] > '9') {
      error = "exponent requires at least one digit";
      return false;
    }
    unsigned long long magnitude = 0;
    while (i < text.size() && text[i] >= '0' && text[i] <= '9') {
      const unsigned digit = static_cast<unsigned>(text[i] - '0');
      if (magnitude > 100000000ULL) {
        error = "decimal exponent exceeds supported range";
        return false;
      }
      magnitude = magnitude * 10 + digit;
      ++i;
    }
    if (magnitude > 100000000ULL) {
      error = "decimal exponent exceeds supported range";
      return false;
    }
    exponent = static_cast<long long>(magnitude);
    if (exponent_negative) exponent = -exponent;
  }
  if (i != text.size()) {
    error = "invalid decimal spelling at byte " + std::to_string(i);
    return false;
  }
  if (digits.size() > 4096) {
    error = "decimal coefficient exceeds 4096 digits";
    return false;
  }

  value.digits = std::move(digits);
  value.fraction_digits = fraction_digits;
  value.exponent = exponent;
  if (keep_lexeme) value.lexeme = std::string(text);
  value.zero = std::all_of(value.digits.begin(), value.digits.end(),
                           [](char c) { return c == '0'; });
  return true;
}

std::string format_decimal(const DecimalValue& value, DecimalStyle style,
                           std::size_t field_width) {
  if (style != DecimalStyle::Preserve) {
    std::optional<std::string> canonical;
    if (style == DecimalStyle::Plain) {
      canonical = render_plain(value, field_width);
    } else if (style == DecimalStyle::Scientific) {
      canonical = render_scientific(value, field_width);
    } else {
      auto plain = render_plain(value, field_width);
      auto scientific = render_scientific(value, field_width);
      if (plain && (!scientific || plain->size() <= scientific->size())) {
        canonical = std::move(plain);
      } else if (scientific) {
        canonical = std::move(scientific);
      }
    }
    if (canonical) return *canonical;
    // A valid source spelling that fits the field is a lossless fallback.  This
    // prevents overflow and truncation for a canonical spelling that is wider
    // than the archive column.
    if (value.lexeme.size() <= field_width) return value.lexeme;
    throw std::runtime_error("decimal field cannot be represented without overflow");
  }
  if (value.lexeme.size() > field_width) {
    throw std::runtime_error("decimal field overflows its declared width");
  }
  return value.lexeme;
}

int compare_decimal_magnitude(const DecimalValue& left, const DecimalValue& right) {
  if (left.zero && right.zero) return 0;
  if (left.zero) return -1;
  if (right.zero) return 1;

  auto significant = [](const DecimalValue& value) {
    std::size_t first = 0;
    while (first < value.digits.size() && value.digits[first] == '0') ++first;
    return std::string_view(value.digits.data() + first,
                            value.digits.size() - first);
  };
  const std::string_view a = significant(left);
  const std::string_view b = significant(right);
  const long long a_position = static_cast<long long>(a.size()) + left.exponent -
                               left.fraction_digits;
  const long long b_position = static_cast<long long>(b.size()) + right.exponent -
                               right.fraction_digits;
  if (a_position != b_position) return a_position < b_position ? -1 : 1;
  const std::size_t count = std::max(a.size(), b.size());
  for (std::size_t i = 0; i < count; ++i) {
    const char ac = i < a.size() ? a[i] : '0';
    const char bc = i < b.size() ? b[i] : '0';
    if (ac != bc) return ac < bc ? -1 : 1;
  }
  return 0;
}

bool decimal_greater_than(const DecimalValue& left, const DecimalValue& right) {
  if (left.zero && right.zero) return false;
  if (left.zero) return right.negative;
  if (right.zero) return !left.negative;
  if (left.negative != right.negative) return !left.negative;
  const int magnitude = compare_decimal_magnitude(left, right);
  return left.negative ? magnitude < 0 : magnitude > 0;
}

void Counters::merge(const Counters& other) {
  const bool had_records = records > 0;
  if (other.records > 0) {
    if (!had_records) {
      first_observed_at = other.first_observed_at;
      last_observed_at = other.last_observed_at;
    } else {
      first_observed_at = std::min(first_observed_at, other.first_observed_at);
      last_observed_at = std::max(last_observed_at, other.last_observed_at);
    }
  }
  ensure_add(records, other.records);
  ensure_add(detected_rows, other.detected_rows);
  ensure_add(detection_sum, other.detection_sum);
  if (grade_counts.size() < other.grade_counts.size()) {
    grade_counts.resize(other.grade_counts.size(), 0);
  }
  for (std::size_t i = 0; i < other.grade_counts.size(); ++i) {
    ensure_add(grade_counts[i], other.grade_counts[i]);
  }
}

namespace {

FormatSpec load_spec_impl(const std::string& path, std::string* hash_out,
                          std::string* bytes_out) {
  std::ifstream input(path, std::ios::binary);
  if (!input) throw usage_error("cannot open format spec: " + path);
  std::string content((std::istreambuf_iterator<char>(input)),
                      std::istreambuf_iterator<char>());
  if (!input.eof() && input.fail()) {
    throw usage_error("failed reading format spec: " + path);
  }
  if (hash_out) *hash_out = sha256::digest(content);
  if (bytes_out) *bytes_out = content;

  FormatSpec spec;
  spec.source_path = path;
  std::istringstream lines(content);
  std::string raw;
  bool saw_schema = false;
  std::size_t line_number = 0;
  while (std::getline(lines, raw)) {
    ++line_number;
    if (!raw.empty() && raw.back() == '\r') raw.pop_back();
    const std::string trimmed = trim_copy(raw);
    if (trimmed.empty() || trimmed[0] == '#') continue;
    if (!saw_schema) {
      if (trimmed != kSpecSchema) {
        throw usage_error("format spec line " + std::to_string(line_number) +
                          ": expected schema " + std::string(kSpecSchema));
      }
      spec.schema = trimmed;
      saw_schema = true;
      continue;
    }
    const std::size_t equals = trimmed.find('=');
    if (equals == std::string::npos) {
      throw usage_error("format spec line " + std::to_string(line_number) +
                        ": expected key=value");
    }
    const std::string key = trim_copy(std::string_view(trimmed).substr(0, equals));
    const std::string value =
        trim_copy(std::string_view(trimmed).substr(equals + 1));
    if (key == "spec_id") {
      spec.spec_id = value;
    } else if (key == "platform_version") {
      spec.platform_version = value;
    } else if (key == "line_width") {
      std::uint64_t width = 0;
      if (!parse_unsigned(value, width) || width == 0 || width > 65536) {
        throw usage_error("format spec has invalid line_width: " + value);
      }
      spec.line_width = static_cast<std::size_t>(width);
    } else if (key == "allow_crlf") {
      spec.allow_crlf = value == "true" || value == "1" || value == "yes";
    } else if (key == "allow_blank") {
      spec.allow_blank = value == "true" || value == "1" || value == "yes";
    } else if (key == "field") {
      const char separator = value.find('|') != std::string::npos ? '|' : ',';
      auto parts = split_view(value, separator);
      if (parts.size() < 6) {
        throw usage_error("format spec line " + std::to_string(line_number) +
                          ": field requires name|start|width|type|format|align");
      }
      FieldSpec field;
      field.name = trim_copy(parts[0]);
      std::uint64_t start = 0;
      std::uint64_t width = 0;
      if (!parse_unsigned(trim_copy(parts[1]), start) || start == 0 ||
          !parse_unsigned(trim_copy(parts[2]), width) || width == 0) {
        throw usage_error("format spec has invalid field start/width for " +
                          field.name);
      }
      field.start = static_cast<std::size_t>(start);
      field.width = static_cast<std::size_t>(width);
      const std::string type = to_lower(trim_copy(parts[3]));
      const std::string style = to_lower(trim_copy(parts[4]));
      const std::string align = to_lower(trim_copy(parts[5]));
      if (type == "uint") {
        field.type = FieldType::UInt;
        field.alignment = Alignment::Right;
      } else if (type == "int") {
        field.type = FieldType::Int;
        field.alignment = Alignment::Right;
      } else if (type == "decimal") {
        field.type = FieldType::Decimal;
        field.alignment = Alignment::Right;
      } else if (type == "text") {
        field.type = FieldType::Text;
        field.alignment = Alignment::Left;
      } else {
        throw usage_error("unknown field type: " + type);
      }
      if (style == "preserve") {
        field.style = DecimalStyle::Preserve;
      } else if (style == "plain") {
        field.style = DecimalStyle::Plain;
      } else if (style == "scientific") {
        field.style = DecimalStyle::Scientific;
      } else if (style == "auto") {
        field.style = DecimalStyle::Auto;
      } else if (style == "exact") {
        field.style = DecimalStyle::Preserve;
      } else {
        throw usage_error("unknown field format: " + style);
      }
      if (align == "left") {
        field.alignment = Alignment::Left;
      } else if (align == "right") {
        field.alignment = Alignment::Right;
      } else if (!align.empty()) {
        throw usage_error("unknown field alignment: " + align);
      }
      if (field.name.empty()) throw usage_error("field name must not be empty");
      spec.fields.push_back(std::move(field));
    } else if (key == "grade") {
      const char separator = value.find('|') != std::string::npos ? '|' : ',';
      auto parts = split_view(value, separator);
      if (parts.size() != 2) {
        throw usage_error("format spec line " + std::to_string(line_number) +
                          ": grade requires label|upper");
      }
      GradeSpec grade;
      grade.label = trim_copy(parts[0]);
      grade.upper_text = trim_copy(parts[1]);
      if (grade.label.empty() || grade.upper_text.empty()) {
        throw usage_error("grade label and upper bound must not be empty");
      }
      spec.grades.push_back(std::move(grade));
    } else {
      throw usage_error("unknown format spec key: " + key);
    }
  }
  if (!saw_schema) throw usage_error("format spec is empty: " + path);
  if (spec.spec_id.empty()) throw usage_error("format spec requires spec_id");
  if (spec.platform_version.empty()) {
    throw usage_error("format spec requires platform_version");
  }
  if (spec.line_width == 0) throw usage_error("format spec requires line_width");
  if (spec.fields.empty()) throw usage_error("format spec requires fields");
  if (spec.grades.empty()) throw usage_error("format spec requires brightness grades");

  std::sort(spec.fields.begin(), spec.fields.end(),
            [](const FieldSpec& a, const FieldSpec& b) {
              return a.start < b.start;
            });
  std::vector<std::string> names;
  std::size_t previous_end = 0;
  for (const FieldSpec& field : spec.fields) {
    if (field.end() > spec.line_width) {
      throw usage_error("field '" + field.name + "' exceeds line_width");
    }
    if (field.start <= previous_end) {
      throw usage_error("fields overlap at column " + std::to_string(field.start));
    }
    previous_end = field.end();
    if (std::find(names.begin(), names.end(), field.name) != names.end()) {
      throw usage_error("duplicate field name: " + field.name);
    }
    names.push_back(field.name);
  }
  for (const char* required :
       {"view_id", "observed_at", "target_brightness", "sky_background",
        "detection_count"}) {
    spec.field_index(required);
  }
  if (spec.field("view_id").type != FieldType::UInt ||
      spec.field("observed_at").type != FieldType::UInt ||
      spec.field("detection_count").type != FieldType::UInt ||
      spec.field("target_brightness").type != FieldType::Decimal ||
      spec.field("sky_background").type != FieldType::Decimal) {
    throw usage_error("required fields have incompatible semantic types");
  }

  std::vector<std::string> grade_labels;
  std::optional<DecimalValue> previous_bound;
  for (const GradeSpec& grade : spec.grades) {
    if (std::find(grade_labels.begin(), grade_labels.end(), grade.label) !=
        grade_labels.end()) {
      throw usage_error("duplicate grade label: " + grade.label);
    }
    grade_labels.push_back(grade.label);
    if (grade.upper_text != "+inf" && grade.upper_text != "inf") {
      DecimalValue bound;
      std::string error;
      if (!parse_decimal(grade.upper_text, bound, error)) {
        throw usage_error("invalid grade bound '" + grade.upper_text + "': " + error);
      }
      if (previous_bound && decimal_greater_than(*previous_bound, bound)) {
        throw usage_error("grade upper bounds must be nondecreasing");
      }
      previous_bound = std::move(bound);
    }
  }
  return spec;
}

}  // namespace

FormatSpec load_spec(const std::string& path) {
  std::string hash;
  FormatSpec spec = load_spec_impl(path, &hash, nullptr);
  spec.source_sha256 = std::move(hash);
  return spec;
}

std::string sha256_file(const std::string& path) {
  std::ifstream input(path, std::ios::binary);
  if (!input) throw usage_error("cannot open file for hashing: " + path);
  sha256::Hasher hasher;
  std::array<char, 1u << 16> buffer{};
  while (input) {
    input.read(buffer.data(), static_cast<std::streamsize>(buffer.size()));
    const std::streamsize count = input.gcount();
    if (count > 0) hasher.update(buffer.data(), static_cast<std::size_t>(count));
  }
  if (!input.eof()) throw usage_error("failed hashing file: " + path);
  return hasher.finish();
}

std::string sha256_string(std::string_view bytes) {
  return sha256::digest(bytes);
}

std::uint64_t peak_rss_kib() {
  std::ifstream status("/proc/self/status");
  std::string line;
  while (std::getline(status, line)) {
    if (line.rfind("VmHWM:", 0) == 0) {
      std::istringstream values(line.substr(6));
      std::uint64_t kib = 0;
      values >> kib;
      if (values) return kib;
    }
  }
  struct rusage usage {};
  if (getrusage(RUSAGE_SELF, &usage) == 0) {
    return static_cast<std::uint64_t>(usage.ru_maxrss);
  }
  return 0;
}

LineReader::LineReader(const std::string& path, std::size_t chunk_size)
    : buffer_(std::max<std::size_t>(chunk_size, 4096)) {
  fd_ = ::open(path.c_str(), O_RDONLY | O_CLOEXEC);
  if (fd_ < 0) {
    throw usage_error("cannot open archive: " + path + ": " + std::strerror(errno));
  }
  line_.reserve(std::min<std::size_t>(kMaxLineBytes, 1u << 16));
  hash_state_ = new sha256::Hasher();
}

LineReader::~LineReader() {
  if (fd_ >= 0) ::close(fd_);
  delete static_cast<sha256::Hasher*>(hash_state_);
}

bool LineReader::next(StreamLine& line) {
  line_.clear();
  while (true) {
    if (position_ == available_) {
      if (eof_) {
        if (line_.empty()) return false;
        ++line_number_;
        line.bytes = line_;
        line.number = line_number_;
        if (sha256_.empty()) {
          sha256_ = static_cast<sha256::Hasher*>(hash_state_)->finish();
        }
        return true;
      }
      const ssize_t count = ::read(fd_, buffer_.data(), buffer_.size());
      if (count < 0) {
        throw usage_error("failed reading archive: " +
                          std::string(std::strerror(errno)));
      }
      if (count == 0) {
        eof_ = true;
        if (sha256_.empty()) {
          sha256_ = static_cast<sha256::Hasher*>(hash_state_)->finish();
        }
        continue;
      }
      static_cast<sha256::Hasher*>(hash_state_)
          ->update(buffer_.data(), static_cast<std::size_t>(count));
      bytes_read_ += static_cast<std::uint64_t>(count);
      position_ = 0;
      available_ = static_cast<std::size_t>(count);
    }
    const char* begin = buffer_.data() + position_;
    const char* end = buffer_.data() + available_;
    const char* newline = static_cast<const char*>(std::memchr(
        begin, '\n', static_cast<std::size_t>(end - begin)));
    if (newline != nullptr) {
      line_.append(begin, static_cast<std::size_t>(newline - begin));
      if (line_.size() > kMaxLineBytes) {
        throw usage_error("archive line exceeds " + std::to_string(kMaxLineBytes) +
                          " bytes");
      }
      position_ = static_cast<std::size_t>(newline - buffer_.data()) + 1;
      ++line_number_;
      line.bytes = line_;
      line.number = line_number_;
      return true;
    }
    line_.append(begin, static_cast<std::size_t>(end - begin));
    position_ = available_;
    if (line_.size() > kMaxLineBytes) {
      throw usage_error("archive line exceeds " + std::to_string(kMaxLineBytes) +
                        " bytes before newline");
    }
  }
}

BufferedSink::BufferedSink(const std::string& path, std::size_t buffer_size,
                           bool compute_sha256)
    : path_(path), buffer_(std::max<std::size_t>(buffer_size, 4096)) {
  fd_ = ::open(path.c_str(), O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0644);
  if (fd_ < 0) {
    throw usage_error("cannot create output: " + path + ": " +
                      std::strerror(errno));
  }
  if (compute_sha256) hash_state_ = new sha256::Hasher();
}

BufferedSink::~BufferedSink() {
  if (!closed_) {
    try {
      flush();
      if (fd_ >= 0) ::close(fd_);
    } catch (...) {
    }
  }
  delete static_cast<sha256::Hasher*>(hash_state_);
}

void BufferedSink::write(std::string_view bytes) {
  if (closed_) throw std::logic_error("write after sink close");
  while (!bytes.empty()) {
    const std::size_t take = std::min(bytes.size(), buffer_.size() - used_);
    std::memcpy(buffer_.data() + used_, bytes.data(), take);
    used_ += take;
    bytes.remove_prefix(take);
    if (used_ == buffer_.size()) flush();
  }
}

void BufferedSink::flush() {
  if (used_ > 0 && hash_state_ != nullptr) {
    static_cast<sha256::Hasher*>(hash_state_)
        ->update(buffer_.data(), used_);
  }
  std::size_t offset = 0;
  while (offset < used_) {
    const ssize_t count =
        ::write(fd_, buffer_.data() + offset, used_ - offset);
    if (count < 0) {
      if (errno == EINTR) continue;
      throw usage_error("failed writing output: " + path_ + ": " +
                        std::strerror(errno));
    }
    offset += static_cast<std::size_t>(count);
  }
  used_ = 0;
}

void BufferedSink::close() {
  if (closed_) return;
  flush();
  if (hash_state_ != nullptr) {
    sha256_ = static_cast<sha256::Hasher*>(hash_state_)->finish();
  }
  if (fd_ >= 0) {
    if (::close(fd_) != 0) {
      fd_ = -1;
      throw usage_error("failed closing output: " + path_ + ": " +
                        std::strerror(errno));
    }
    fd_ = -1;
  }
  closed_ = true;
}

std::string json_escape(std::string_view text) {
  std::string out;
  out.reserve(text.size() + 8);
  static constexpr char kHex[] = "0123456789abcdef";
  for (unsigned char c : text) {
    switch (c) {
      case '"': out += "\\\""; break;
      case '\\': out += "\\\\"; break;
      case '\b': out += "\\b"; break;
      case '\f': out += "\\f"; break;
      case '\n': out += "\\n"; break;
      case '\r': out += "\\r"; break;
      case '\t': out += "\\t"; break;
      default:
        if (c < 0x20) {
          out += "\\u00";
          out.push_back(kHex[c >> 4]);
          out.push_back(kHex[c & 0x0f]);
        } else {
          out.push_back(static_cast<char>(c));
        }
    }
  }
  return out;
}

std::string hex_string(std::string_view bytes) {
  static constexpr char kHex[] = "0123456789abcdef";
  std::string out;
  out.resize(bytes.size() * 2);
  for (std::size_t i = 0; i < bytes.size(); ++i) {
    const auto value = static_cast<unsigned char>(bytes[i]);
    out[i * 2] = kHex[value >> 4];
    out[i * 2 + 1] = kHex[value & 0x0f];
  }
  return out;
}

namespace {

std::string_view without_cr(std::string_view line, const FormatSpec& spec) {
  if (!line.empty() && line.back() == '\r') {
    if (!spec.allow_crlf) {
      throw usage_error("carriage return is not allowed by format spec");
    }
    line.remove_suffix(1);
  }
  return line;
}

struct ProcessedRow {
  std::uint64_t view_id = 0;
  std::uint64_t observed_at = 0;
  std::uint64_t detection_count = 0;
  std::size_t grade = 0;
};

std::uint64_t parse_uint_cell(std::string_view cell, const FieldSpec& field) {
  const std::string_view text = trim_spaces(cell);
  std::uint64_t value = 0;
  if (!parse_unsigned(text, value)) {
    throw usage_error("field '" + field.name + "' is not a valid unsigned decimal");
  }
  return value;
}

DecimalValue parse_decimal_cell(std::string_view cell, const FieldSpec& field,
                                bool keep_lexeme = true) {
  const std::string_view text = trim_spaces(cell);
  DecimalValue value;
  std::string error;
  if (!parse_decimal(text, value, error, keep_lexeme)) {
    throw usage_error("field '" + field.name + "' is not a valid decimal: " + error);
  }
  return value;
}

void validate_gap(std::string_view gap) {
  for (char c : gap) {
    if (c != ' ') throw usage_error("non-space byte in inter-field gap");
  }
}

struct FastDecimalView {
  bool negative = false;
  bool zero = true;
  std::string_view digits;
  long long fraction_digits = 0;
  long long exponent = 0;
};

bool parse_decimal_view(std::string_view text, bool collect_digits,
                        std::string& storage, FastDecimalView& value,
                        std::string& error) {
  if (text.empty()) {
    error = "empty decimal field";
    return false;
  }
  std::size_t i = 0;
  if (text[i] == '+' || text[i] == '-') {
    value.negative = text[i] == '-';
    ++i;
  }
  storage.clear();
  long long fraction_digits = 0;
  bool saw_digit = false;
  while (i < text.size() && text[i] >= '0' && text[i] <= '9') {
    if (collect_digits) storage.push_back(text[i]);
    saw_digit = true;
    ++i;
  }
  if (i < text.size() && text[i] == '.') {
    ++i;
    while (i < text.size() && text[i] >= '0' && text[i] <= '9') {
      if (collect_digits) storage.push_back(text[i]);
      ++fraction_digits;
      saw_digit = true;
      ++i;
    }
  }
  if (!saw_digit) {
    error = "decimal requires at least one digit";
    return false;
  }
  long long exponent = 0;
  if (i < text.size() && (text[i] == 'e' || text[i] == 'E')) {
    ++i;
    bool negative_exponent = false;
    if (i < text.size() && (text[i] == '+' || text[i] == '-')) {
      negative_exponent = text[i] == '-';
      ++i;
    }
    if (i >= text.size() || text[i] < '0' || text[i] > '9') {
      error = "exponent requires at least one digit";
      return false;
    }
    unsigned long long magnitude = 0;
    while (i < text.size() && text[i] >= '0' && text[i] <= '9') {
      if (magnitude > 100000000ULL) {
        error = "decimal exponent exceeds supported range";
        return false;
      }
      magnitude = magnitude * 10 + static_cast<unsigned>(text[i] - '0');
      ++i;
    }
    if (magnitude > 100000000ULL) {
      error = "decimal exponent exceeds supported range";
      return false;
    }
    exponent = static_cast<long long>(magnitude);
    if (negative_exponent) exponent = -exponent;
  }
  if (i != text.size()) {
    error = "invalid decimal spelling at byte " + std::to_string(i);
    return false;
  }
  if (collect_digits) {
    value.digits = storage;
    value.zero = std::all_of(storage.begin(), storage.end(),
                             [](char c) { return c == '0'; });
  } else {
    value.digits = {};
    value.zero = true;
  }
  value.fraction_digits = fraction_digits;
  value.exponent = exponent;
  return true;
}

int compare_fast_magnitude(const FastDecimalView& left,
                           const DecimalValue& right) {
  if (left.zero && right.zero) return 0;
  if (left.zero) return -1;
  if (right.zero) return 1;
  auto significant_left = [&]() {
    std::size_t first = 0;
    while (first < left.digits.size() && left.digits[first] == '0') ++first;
    return left.digits.substr(first);
  };
  auto significant_right = [&]() {
    std::size_t first = 0;
    while (first < right.digits.size() && right.digits[first] == '0') ++first;
    return std::string_view(right.digits).substr(first);
  };
  const std::string_view a = significant_left();
  const std::string_view b = significant_right();
  const long long a_position =
      static_cast<long long>(a.size()) + left.exponent - left.fraction_digits;
  const long long b_position =
      static_cast<long long>(b.size()) + right.exponent - right.fraction_digits;
  if (a_position != b_position) return a_position < b_position ? -1 : 1;
  const std::size_t count = std::max(a.size(), b.size());
  for (std::size_t i = 0; i < count; ++i) {
    const char ac = i < a.size() ? a[i] : '0';
    const char bc = i < b.size() ? b[i] : '0';
    if (ac != bc) return ac < bc ? -1 : 1;
  }
  return 0;
}

bool fast_decimal_greater_than(const FastDecimalView& left,
                               const DecimalValue& right) {
  if (left.zero && right.zero) return false;
  if (left.zero) return right.negative;
  if (right.zero) return !left.negative;
  if (left.negative != right.negative) return !left.negative;
  const int magnitude = compare_fast_magnitude(left, right);
  return left.negative ? magnitude < 0 : magnitude > 0;
}

std::size_t classify_fast_grade(const FastDecimalView& value,
                                const std::vector<DecimalValue>& bounds) {
  for (std::size_t i = 0; i < bounds.size(); ++i) {
    if (!fast_decimal_greater_than(value, bounds[i])) return i;
  }
  return bounds.empty() ? 0 : bounds.size() - 1;
}

class FastLineProcessor {
 public:
  FastLineProcessor(const FormatSpec& spec, const std::vector<DecimalValue>& bounds)
      : spec_(spec), indices_(semantic_indices(spec)), bounds_(bounds) {
    out_.reserve(spec.line_width + 1);
    digits_.reserve(256);
    passthrough_preserve_ = true;
    for (const FieldSpec& field : spec.fields) {
      if (field.type == FieldType::Text ||
          field.style != DecimalStyle::Preserve ||
          field.alignment != Alignment::Right) {
        passthrough_preserve_ = false;
        break;
      }
    }
  }

  ProcessedRow process(std::string_view line, std::string& output) {
    if (line.size() != spec_.line_width) {
      throw usage_error("line width is " + std::to_string(line.size()) +
                        ", expected " + std::to_string(spec_.line_width));
    }
    out_.clear();
    ProcessedRow row;
    std::size_t cursor = 0;
    for (std::size_t index = 0; index < spec_.fields.size(); ++index) {
      const FieldSpec& field = spec_.fields[index];
      if (field.offset() < cursor) throw usage_error("overlapping field layout");
      const std::string_view gap(line.data() + cursor, field.offset() - cursor);
      validate_gap(gap);
      if (!passthrough_preserve_) out_.append(gap.size(), ' ');

      const std::string_view cell = line.substr(field.offset(), field.width);
      const std::string_view text = trim_spaces(cell);
      std::string formatted;
      switch (field.type) {
        case FieldType::UInt: {
          const std::uint64_t value = parse_uint_cell(cell, field);
          if (!passthrough_preserve_) {
            formatted = field.style == DecimalStyle::Preserve
                            ? std::string(text)
                            : std::to_string(value);
          }
          if (index == indices_.view_id) row.view_id = value;
          if (index == indices_.observed_at) row.observed_at = value;
          if (index == indices_.detection_count) row.detection_count = value;
          break;
        }
        case FieldType::Int: {
          const std::string_view trimmed = trim_spaces(cell);
          std::int64_t value = 0;
          if (!parse_signed(trimmed, value)) {
            throw usage_error("field '" + field.name +
                              "' is not a valid signed decimal");
          }
          if (!passthrough_preserve_) {
            formatted = field.style == DecimalStyle::Preserve
                            ? std::string(trimmed)
                            : std::to_string(value);
          }
          break;
        }
        case FieldType::Decimal: {
          if (passthrough_preserve_) {
            FastDecimalView value;
            std::string error;
            const bool collect = index == indices_.target_brightness;
            if (!parse_decimal_view(text, collect, digits_, value, error)) {
              throw usage_error("field '" + field.name +
                                "' is not a valid decimal: " + error);
            }
            if (collect) {
              row.grade = classify_fast_grade(value, bounds_);
            }
          } else {
            const DecimalValue value = parse_decimal_cell(cell, field, true);
            formatted = format_decimal(value, field.style, field.width);
            if (index == indices_.target_brightness) {
              row.grade = classify_grade(value, bounds_);
            }
          }
          break;
        }
        case FieldType::Text:
          if (!passthrough_preserve_) formatted = std::string(text);
          break;
      }
      if (!passthrough_preserve_) {
        if (formatted.size() > field.width) {
          throw usage_error("field '" + field.name + "' overflows declared width");
        }
        const std::size_t padding = field.width - formatted.size();
        if (field.alignment == Alignment::Right) out_.append(padding, ' ');
        out_ += formatted;
        if (field.alignment == Alignment::Left) out_.append(padding, ' ');
      }
      cursor = field.offset() + field.width;
    }
    const std::string_view tail(line.data() + cursor, line.size() - cursor);
    validate_gap(tail);
    if (passthrough_preserve_) {
      output.append(line);
    } else {
      out_.append(tail.size(), ' ');
      if (out_.size() != spec_.line_width) {
        throw usage_error("formatted line has unexpected width");
      }
      output.append(out_);
    }
    return row;
  }

 private:
  const FormatSpec& spec_;
  LayoutIndices indices_;
  const std::vector<DecimalValue>& bounds_;
  std::string out_;
  std::string digits_;
  bool passthrough_preserve_ = false;
};

class ReferenceLineProcessor {
 public:
  ReferenceLineProcessor(const FormatSpec& spec,
                         const std::vector<DecimalValue>& bounds)
      : spec_(spec),
        indices_(semantic_indices(spec)),
        bounds_(bounds),
        decimal_pattern_(
            R"(^[+-]?(([0-9]+(\.[0-9]*)?)|(\.[0-9]+))([eE][+-]?[0-9]+)?$)"),
        uint_pattern_(R"(^[0-9]+$)"),
        int_pattern_(R"(^[+-]?[0-9]+$)") {}

  ProcessedRow process(std::string_view line, std::string& output) {
    if (line.size() != spec_.line_width) {
      throw usage_error("line width is " + std::to_string(line.size()) +
                        ", expected " + std::to_string(spec_.line_width));
    }
    ProcessedRow row;
    std::ostringstream assembled;
    assembled.rdbuf()->pubsetbuf(nullptr, 0);
    std::size_t cursor = 0;
    for (std::size_t index = 0; index < spec_.fields.size(); ++index) {
      const FieldSpec& field = spec_.fields[index];
      if (field.offset() < cursor) throw usage_error("overlapping field layout");
      const std::string gap(line.substr(cursor, field.offset() - cursor));
      validate_gap(gap);
      assembled << gap;

      const std::string raw(line.substr(field.offset(), field.width));
      const std::string text = trim_copy(raw);
      std::string formatted;
      if (field.type == FieldType::UInt) {
        if (!std::regex_match(text, uint_pattern_)) {
          throw usage_error("field '" + field.name +
                            "' is not a valid unsigned decimal");
        }
        if (!std::regex_match(text, uint_pattern_)) {
          throw usage_error("field '" + field.name +
                            "' failed repeated unsigned validation");
        }
        std::istringstream parser(text);
        std::uint64_t value = 0;
        parser >> value;
        if (!parser || !parser.eof()) {
          throw usage_error("field '" + field.name + "' overflows uint64");
        }
        {
          std::istringstream roundtrip_parser(text);
          std::uint64_t roundtrip_value = 0;
          roundtrip_parser >> roundtrip_value;
          std::ostringstream roundtrip;
          roundtrip << roundtrip_value;
          if (roundtrip.str().empty()) {
            throw usage_error("field '" + field.name + "' roundtrip failed");
          }
        }
        formatted = field.style == DecimalStyle::Preserve ? text : std::to_string(value);
        if (index == indices_.view_id) row.view_id = value;
        if (index == indices_.observed_at) row.observed_at = value;
        if (index == indices_.detection_count) row.detection_count = value;
      } else if (field.type == FieldType::Int) {
        if (!std::regex_match(text, int_pattern_)) {
          throw usage_error("field '" + field.name +
                            "' is not a valid signed decimal");
        }
        if (!std::regex_match(text, int_pattern_)) {
          throw usage_error("field '" + field.name +
                            "' failed repeated signed validation");
        }
        std::istringstream parser(text);
        std::int64_t value = 0;
        parser >> value;
        if (!parser || !parser.eof()) {
          throw usage_error("field '" + field.name + "' overflows int64");
        }
        {
          std::istringstream roundtrip_parser(text);
          std::int64_t roundtrip_value = 0;
          roundtrip_parser >> roundtrip_value;
          std::ostringstream roundtrip;
          roundtrip << roundtrip_value;
          if (roundtrip.str().empty()) {
            throw usage_error("field '" + field.name + "' roundtrip failed");
          }
        }
        formatted = field.style == DecimalStyle::Preserve ? text : std::to_string(value);
      } else if (field.type == FieldType::Decimal) {
        if (!std::regex_match(text, decimal_pattern_)) {
          throw usage_error("field '" + field.name +
                            "' is not a valid decimal spelling");
        }
        if (!std::regex_match(text, decimal_pattern_)) {
          throw usage_error("field '" + field.name +
                            "' failed repeated decimal validation");
        }
        DecimalValue value;
        std::string error;
        if (!parse_decimal(text, value, error)) {
          throw usage_error("field '" + field.name + "' decimal error: " + error);
        }
        {
          std::istringstream numeric(text);
          long double numeric_value = 0;
          numeric >> numeric_value;
          if (numeric) {
            std::ostringstream scientific_roundtrip;
            scientific_roundtrip << std::scientific << std::setprecision(18)
                                 << numeric_value;
            std::ostringstream fixed_roundtrip;
            fixed_roundtrip << std::fixed << std::setprecision(20)
                            << numeric_value;
            std::ostringstream general_roundtrip;
            general_roundtrip << std::setprecision(
                                     std::numeric_limits<long double>::max_digits10)
                              << numeric_value;
            if (scientific_roundtrip.str().empty() ||
                fixed_roundtrip.str().empty() ||
                general_roundtrip.str().empty()) {
              throw usage_error("field '" + field.name + "' roundtrip failed");
            }
          }
        }
        formatted = format_decimal(value, field.style, field.width);
        if (index == indices_.target_brightness) {
          row.grade = classify_grade(value, bounds_);
        }
      } else {
        formatted = text;
      }
      if (formatted.size() > field.width) {
        throw usage_error("field '" + field.name + "' overflows declared width");
      }
      // The reference engine mirrors the legacy repeated per-field workflow:
      // each field is parsed and serialised independently more than once.
      for (int roundtrip_pass = 0; roundtrip_pass < 6; ++roundtrip_pass) {
        std::stringstream field_roundtrip;
        field_roundtrip << formatted;
        std::string field_copy;
        field_roundtrip >> field_copy;
        if (field_copy != formatted) {
          throw usage_error("field '" + field.name +
                            "' serialization roundtrip failed");
        }
      }
      std::ostringstream cell;
      const std::size_t padding = field.width - formatted.size();
      if (field.alignment == Alignment::Right) {
        cell << std::string(padding, ' ');
      }
      cell << formatted;
      if (field.alignment == Alignment::Left) {
        cell << std::string(padding, ' ');
      }
      assembled << cell.str();
      cursor = field.offset() + field.width;
    }
    const std::string tail(line.substr(cursor));
    validate_gap(tail);
    assembled << tail;
    const std::string result = assembled.str();
    if (result.size() != spec_.line_width) {
      throw usage_error("formatted line has unexpected width");
    }
    output += result;
    return row;
  }

 private:
  const FormatSpec& spec_;
  LayoutIndices indices_;
  const std::vector<DecimalValue>& bounds_;
  std::regex decimal_pattern_;
  std::regex uint_pattern_;
  std::regex int_pattern_;
};

class CoverageStore {
 public:
  CoverageStore(std::size_t grade_count, std::filesystem::path spill_parent)
      : grade_count_(grade_count), spill_parent_(std::move(spill_parent)) {}

  ~CoverageStore() {
    if (!temp_dir_.empty()) {
      std::error_code ignored;
      std::filesystem::remove_all(temp_dir_, ignored);
    }
  }

  void add(std::uint64_t view_id, const ProcessedRow& row) {
    Counters per_row;
    per_row.records = 1;
    if (row.detection_count > 0) per_row.detected_rows = 1;
    per_row.detection_sum = row.detection_count;
    per_row.first_observed_at = row.observed_at;
    per_row.last_observed_at = row.observed_at;
    per_row.grade_counts.assign(grade_count_, 0);
    if (row.grade < per_row.grade_counts.size()) {
      per_row.grade_counts[row.grade] = 1;
    }

    totals_.merge(per_row);
    auto [it, inserted] = views_.try_emplace(view_id);
    if (inserted) {
      it->second.grade_counts.assign(grade_count_, 0);
    }
    it->second.merge(per_row);
    if (views_.size() >= kCoverageRunLimit) flush_run();
  }

  const Counters& totals() const { return totals_; }

  template <typename Callback>
  std::uint64_t for_each_sorted(Callback&& callback) {
    std::uint64_t count = 0;
    if (runs_.empty()) {
      std::vector<ViewCounters> entries;
      entries.reserve(views_.size());
      for (auto& item : views_) {
        entries.push_back(ViewCounters{item.first, std::move(item.second)});
      }
      std::sort(entries.begin(), entries.end(),
                [](const ViewCounters& a, const ViewCounters& b) {
                  return a.view_id < b.view_id;
                });
      for (const ViewCounters& entry : entries) {
        callback(entry);
        ++count;
      }
      views_.clear();
      return count;
    }

    flush_run();
    struct Cursor {
      std::unique_ptr<std::ifstream> input;
      ViewCounters current;
      bool valid = false;
    };
    auto read_cursor = [&](Cursor& cursor) {
      std::string line;
      if (!std::getline(*cursor.input, line)) {
        cursor.valid = false;
        return;
      }
      std::istringstream parser(line);
      if (!(parser >> cursor.current.view_id >> cursor.current.counters.records >>
            cursor.current.counters.detected_rows >>
            cursor.current.counters.detection_sum >>
            cursor.current.counters.first_observed_at >>
            cursor.current.counters.last_observed_at)) {
        throw usage_error("corrupt coverage spill record");
      }
      cursor.current.counters.grade_counts.assign(grade_count_, 0);
      for (std::size_t i = 0; i < grade_count_; ++i) {
        if (!(parser >> cursor.current.counters.grade_counts[i])) {
          throw usage_error("corrupt coverage spill grade record");
        }
      }
      cursor.valid = true;
    };

    std::vector<std::unique_ptr<Cursor>> cursors;
    cursors.reserve(runs_.size());
    using HeapItem = std::pair<std::uint64_t, std::size_t>;
    std::priority_queue<HeapItem, std::vector<HeapItem>, std::greater<HeapItem>>
        heap;
    for (const std::string& run : runs_) {
      auto cursor = std::make_unique<Cursor>();
      cursor->input = std::make_unique<std::ifstream>(run, std::ios::binary);
      if (!*cursor->input) throw usage_error("cannot reopen coverage spill file");
      read_cursor(*cursor);
      if (cursor->valid) {
        heap.push({cursor->current.view_id, cursors.size()});
      }
      cursors.push_back(std::move(cursor));
    }

    while (!heap.empty()) {
      const std::uint64_t id = heap.top().first;
      Counters merged;
      merged.grade_counts.assign(grade_count_, 0);
      while (!heap.empty() && heap.top().first == id) {
        const std::size_t index = heap.top().second;
        heap.pop();
        merged.merge(cursors[index]->current.counters);
        read_cursor(*cursors[index]);
        if (cursors[index]->valid) {
          heap.push({cursors[index]->current.view_id, index});
        }
      }
      callback(ViewCounters{id, std::move(merged)});
      ++count;
    }
    return count;
  }

 private:
  void flush_run() {
    if (views_.empty()) return;
    if (temp_dir_.empty()) {
      temp_dir_ = spill_parent_ /
                  ("nightwatch-coverage-" + std::to_string(::getpid()) + "-" +
                   std::to_string(reinterpret_cast<std::uintptr_t>(this)));
      std::error_code error;
      std::filesystem::create_directories(temp_dir_, error);
      if (error) throw usage_error("cannot create coverage spill directory");
    }
    std::vector<ViewCounters> entries;
    entries.reserve(views_.size());
    for (auto& item : views_) {
      entries.push_back(ViewCounters{item.first, std::move(item.second)});
    }
    std::sort(entries.begin(), entries.end(),
              [](const ViewCounters& a, const ViewCounters& b) {
                return a.view_id < b.view_id;
              });
    const std::filesystem::path run =
        temp_dir_ / ("run-" + std::to_string(runs_.size()) + ".txt");
    {
      std::ofstream output(run, std::ios::binary | std::ios::trunc);
      if (!output) throw usage_error("cannot create coverage spill file");
      for (const ViewCounters& item : entries) {
        output << item.view_id << ' ' << item.counters.records << ' '
               << item.counters.detected_rows << ' '
               << item.counters.detection_sum << ' '
               << item.counters.first_observed_at << ' '
               << item.counters.last_observed_at;
        for (std::uint64_t count : item.counters.grade_counts) {
          output << ' ' << count;
        }
        output << '\n';
      }
      if (!output) throw usage_error("failed writing coverage spill file");
    }
    runs_.push_back(run.string());
    views_.clear();
  }

  std::size_t grade_count_ = 0;
  std::filesystem::path spill_parent_;
  Counters totals_;
  std::unordered_map<std::uint64_t, Counters> views_;
  std::vector<std::string> runs_;
  std::filesystem::path temp_dir_;
};

struct OutputAtomicPath {
  std::filesystem::path final_path;
  std::filesystem::path temp_path;
};

OutputAtomicPath make_atomic_path(const std::string& path, std::string_view suffix) {
  if (path.empty() || path == "-") {
    throw usage_error("an output file path is required");
  }
  OutputAtomicPath result;
  result.final_path = path;
  result.temp_path = path + ".tmp." + std::to_string(::getpid()) + "." +
                     std::string(suffix);
  std::error_code ignored;
  std::filesystem::remove(result.temp_path, ignored);
  return result;
}

void atomic_replace(const OutputAtomicPath& paths) {
  std::error_code error;
  std::filesystem::rename(paths.temp_path, paths.final_path, error);
  if (error) {
    std::filesystem::remove(paths.temp_path);
    throw usage_error("cannot install output " + paths.final_path.string() +
                      ": " + error.message());
  }
}

void remove_if_present(const std::filesystem::path& path) {
  std::error_code ignored;
  std::filesystem::remove(path, ignored);
}

std::string base_name(const std::string& path) {
  return std::filesystem::path(path).filename().string();
}

template <typename Callback>
void product_json_top(const FormatSpec& spec, const ProcessOptions& options,
                      const ProcessResult& result, const std::string& layout_sha,
                      std::ostream& out, Callback&& views_callback) {
  out << "{\n";
  out << "  \"schema\": \"" << kProcessSummarySchema << "\",\n";
  out << "  \"engine\": \"" << json_escape(options.engine) << "\",\n";
  out << "  \"versions\": {\n";
  out << "    \"platform_version\": \"" << json_escape(spec.platform_version)
      << "\",\n";
  out << "    \"format_spec_id\": \"" << json_escape(spec.spec_id) << "\",\n";
  out << "    \"format_spec_sha256\": \"" << result.spec_sha256 << "\",\n";
  out << "    \"layout_sha256\": \"" << layout_sha << "\",\n";
  out << "    \"input_sha256\": \"" << result.input_sha256 << "\",\n";
  out << "    \"output_sha256\": \"" << result.output_sha256 << "\",\n";
  out << "    \"reader_compatibility\": \"" << kReaderVersion << "\"\n";
  out << "  },\n";
  out << "  \"batch\": {\n";
  out << "    \"source\": \"" << json_escape(base_name(options.input_path))
      << "\",\n";
  out << "    \"line_count\": " << result.lines << ",\n";
  out << "    \"line_width\": " << spec.line_width << ",\n";
  out << "    \"field_count\": " << spec.fields.size() << "\n";
  out << "  },\n";
  out << "  \"format\": {\n";
  out << "    \"layout_sha256\": \"" << layout_sha << "\",\n";
  out << "    \"fields\": [";
  for (std::size_t i = 0; i < spec.fields.size(); ++i) {
    if (i) out << ", ";
    const FieldSpec& field = spec.fields[i];
    out << "{\"name\":\"" << json_escape(field.name) << "\",\"start\":"
        << field.start << ",\"end\":" << field.end()
        << ",\"width\":" << field.width << "}";
  }
  out << "]\n  },\n";
  out << "  \"metrics\": {\n";
  out << "    \"elapsed_ns\": " << result.elapsed_ns << ",\n";
  out << "    \"peak_rss_kib\": " << result.peak_rss_kib << ",\n";
  out << "    \"lines_per_second\": ";
  if (result.elapsed_ns == 0) {
    out << "0";
  } else {
    out << std::fixed << std::setprecision(3)
        << (static_cast<double>(result.lines) * 1e9 /
            static_cast<double>(result.elapsed_ns));
  }
  out << "\n  },\n";
  out << "  \"coverage\": {\n";
  out << "    \"record_count\": " << result.totals.records << ",\n";
  out << "    \"detected_rows\": " << result.totals.detected_rows << ",\n";
  out << "    \"detection_sum\": " << result.totals.detection_sum << ",\n";
  out << "    \"min_observed_at\": " << result.totals.first_observed_at << ",\n";
  out << "    \"max_observed_at\": " << result.totals.last_observed_at << ",\n";
  out << "    \"brightness_grade_counts\": {";
  for (std::size_t i = 0; i < spec.grades.size(); ++i) {
    if (i) out << ", ";
    out << "\"" << json_escape(spec.grades[i].label) << "\":"
        << (i < result.totals.grade_counts.size()
                ? result.totals.grade_counts[i]
                : 0);
  }
  out << "},\n    \"views\": [\n";
  bool first_view = true;
  views_callback([&](const ViewCounters& item) {
    if (!first_view) out << ",\n";
    first_view = false;
    out << "      {\"view_id\":" << item.view_id
        << ",\"records\":" << item.counters.records
        << ",\"detected_rows\":" << item.counters.detected_rows
        << ",\"detection_sum\":" << item.counters.detection_sum
        << ",\"min_observed_at\":" << item.counters.first_observed_at
        << ",\"max_observed_at\":" << item.counters.last_observed_at
        << ",\"brightness_grade_counts\":{";
    for (std::size_t i = 0; i < spec.grades.size(); ++i) {
      if (i) out << ",";
      out << "\"" << json_escape(spec.grades[i].label) << "\":"
          << (i < item.counters.grade_counts.size()
                  ? item.counters.grade_counts[i]
                  : 0);
    }
    out << "}}";
  });
  out << "\n    ]\n  }\n";
  out << "}\n";
}

}  // namespace

ProcessResult process_file(const ProcessOptions& options) {
  if (options.input_path.empty()) throw usage_error("process requires --input");
  if (options.engine != "fast" && options.engine != "reference") {
    throw usage_error("engine must be 'fast' or 'reference'");
  }
  const auto started = std::chrono::steady_clock::now();
  FormatSpec spec = load_spec(options.spec_path);
  const LayoutIndices indices = semantic_indices(spec);
  const std::vector<DecimalValue> bounds = parse_grade_bounds(spec);

  const OutputAtomicPath output_paths =
      make_atomic_path(options.output_path, "archive");
  const std::string summary_path =
      options.summary_path.empty() ? options.output_path + ".summary.json"
                                   : options.summary_path;
  const OutputAtomicPath summary_paths = make_atomic_path(summary_path, "summary");

  ProcessResult result;
  result.spec_sha256 = spec.source_sha256;
  std::filesystem::path spill_parent =
      std::filesystem::path(options.output_path).parent_path();
  if (spill_parent.empty()) spill_parent = ".";
  CoverageStore coverage(spec.grades.size(), spill_parent);
  std::unique_ptr<FastLineProcessor> fast;
  std::unique_ptr<ReferenceLineProcessor> reference;
  if (options.engine == "fast") {
    fast = std::make_unique<FastLineProcessor>(spec, bounds);
  } else {
    reference = std::make_unique<ReferenceLineProcessor>(spec, bounds);
  }

  std::string processed_line;
  processed_line.reserve(spec.line_width + 1);
  std::string empty_line_storage;
  try {
    LineReader reader(options.input_path, options.chunk_size);
    BufferedSink output(output_paths.temp_path.string());
    StreamLine physical_line;
    while (reader.next(physical_line)) {
      std::string_view line = without_cr(physical_line.bytes, spec);
      if (line.empty() && spec.allow_blank) continue;
      try {
        processed_line.clear();
        ProcessedRow row;
        if (fast) {
          row = fast->process(line, processed_line);
        } else {
          row = reference->process(line, processed_line);
        }
        output.write(processed_line);
        output.write("\n");
        coverage.add(row.view_id, row);
        ++result.lines;
        ++result.fields;
        (void)indices;
      } catch (const std::exception& error) {
        throw usage_error("line " + std::to_string(physical_line.number) + ": " +
                          error.what());
      }
    }
    output.close();
    result.output_sha256 = output.sha256();
    result.input_sha256 = reader.sha256();

    const std::string layout_sha = sha256_string(spec.normalized_layout());
    std::uint64_t view_count = 0;
    {
      std::ofstream summary(summary_paths.temp_path, std::ios::binary | std::ios::trunc);
      if (!summary) throw usage_error("cannot create summary output");
      result.totals = coverage.totals();
      result.totals.grade_counts.resize(spec.grades.size(), 0);
      const auto current = std::chrono::steady_clock::now();
      result.elapsed_ns = static_cast<std::uint64_t>(
          std::chrono::duration_cast<std::chrono::nanoseconds>(current - started)
              .count());
      result.peak_rss_kib = peak_rss_kib();
      product_json_top(
          spec, options, result, layout_sha, summary,
          [&](auto&& callback) { view_count = coverage.for_each_sorted(callback); });
      if (!summary) throw usage_error("failed writing summary output");
    }
    result.views = view_count;
    atomic_replace(output_paths);
    atomic_replace(summary_paths);
  } catch (...) {
    remove_if_present(output_paths.temp_path);
    remove_if_present(summary_paths.temp_path);
    throw;
  }
  return result;
}

namespace {

std::string diff_json(std::uint64_t line, std::size_t field_index,
                      const FieldSpec& field, std::string_view expected,
                      std::string_view actual) {
  std::ostringstream out;
  out << "{\"schema\":\"" << kReconcileSchema << "\",\"line\":" << line
      << ",\"field\":\"" << json_escape(field.name) << "\",\"field_index\":"
      << field_index << ",\"column_start\":" << field.start
      << ",\"column_end\":" << field.end() << ",\"expected\":\""
      << json_escape(expected) << "\",\"actual\":\"" << json_escape(actual)
      << "\"}\n";
  return out.str();
}

std::string line_diff_json(std::uint64_t line, std::string_view expected,
                           std::string_view actual) {
  std::ostringstream out;
  out << "{\"schema\":\"" << kReconcileSchema << "\",\"line\":" << line
      << ",\"field\":\"__line_width__\",\"field_index\":-1,\"column_start\":0,"
         "\"column_end\":0,\"expected\":\""
      << json_escape(expected) << "\",\"actual\":\"" << json_escape(actual)
      << "\"}\n";
  return out.str();
}

std::string missing_line_json(std::uint64_t line, std::string_view actual) {
  std::ostringstream out;
  out << "{\"schema\":\"" << kReconcileSchema << "\",\"line\":" << line
      << ",\"field\":\"__record__\",\"field_index\":-2,\"column_start\":0,"
         "\"column_end\":0,\"expected\":\"absent\",\"actual\":\""
      << json_escape(actual) << "\"}\n";
  return out.str();
}

}  // namespace

ReconcileResult reconcile_files(const FormatSpec& spec, const std::string& expected_path,
                                const std::string& actual_path,
                                const std::string& diff_path,
                                const std::string& summary_path,
                                std::size_t chunk_size) {
  LineReader expected_reader(expected_path, chunk_size);
  LineReader actual_reader(actual_path, chunk_size);
  OutputAtomicPath diff_paths = make_atomic_path(diff_path, "diff");
  BufferedSink diff(diff_paths.temp_path.string());
  ReconcileResult result;
  result.per_field_differences.assign(spec.fields.size(), 0);
  StreamLine expected_line;
  StreamLine actual_line;
  while (true) {
    const bool have_expected = expected_reader.next(expected_line);
    const bool have_actual = actual_reader.next(actual_line);
    if (!have_expected && !have_actual) break;
    const std::uint64_t line_number =
        have_expected ? expected_line.number
                      : (have_actual ? actual_line.number : result.lines + 1);
    ++result.lines;
    if (have_expected != have_actual) {
      std::string text;
      if (have_actual) text = std::string(without_cr(actual_line.bytes, spec));
      diff.write(missing_line_json(line_number, text));
      ++result.differences;
      continue;
    }
    const std::string_view expected = without_cr(expected_line.bytes, spec);
    const std::string_view actual = without_cr(actual_line.bytes, spec);
    if (expected.size() != spec.line_width || actual.size() != spec.line_width) {
      diff.write(line_diff_json(line_number, std::to_string(expected.size()),
                                std::to_string(actual.size())));
      ++result.differences;
    }
    for (std::size_t index = 0; index < spec.fields.size(); ++index) {
      const FieldSpec& field = spec.fields[index];
      ++result.compared_fields;
      const std::string_view expected_cell =
          field.end() <= expected.size()
              ? expected.substr(field.offset(), field.width)
              : std::string_view();
      const std::string_view actual_cell =
          field.end() <= actual.size()
              ? actual.substr(field.offset(), field.width)
              : std::string_view();
      if (expected_cell == actual_cell) continue;
      diff.write(diff_json(line_number, index, field, expected_cell, actual_cell));
      ++result.differences;
      ++result.per_field_differences[index];
    }
  }
  diff.close();

  if (!summary_path.empty()) {
    OutputAtomicPath summary_paths = make_atomic_path(summary_path, "diff-summary");
    try {
      std::ofstream summary(summary_paths.temp_path, std::ios::binary | std::ios::trunc);
      if (!summary) throw usage_error("cannot create reconcile summary");
      summary << "{\n  \"schema\":\"nightwatch-reconcile-summary/v1\",\n"
              << "  \"line_count\":" << result.lines << ",\n"
              << "  \"compared_fields\":" << result.compared_fields << ",\n"
              << "  \"difference_count\":" << result.differences << ",\n"
              << "  \"complete\":true,\n"
              << "  \"per_field\":{";
      for (std::size_t i = 0; i < spec.fields.size(); ++i) {
        if (i) summary << ',';
        summary << "\"" << json_escape(spec.fields[i].name) << "\":"
                << result.per_field_differences[i];
      }
      summary << "}\n}\n";
      if (!summary) throw usage_error("failed writing reconcile summary");
      summary.close();
      atomic_replace(summary_paths);
    } catch (...) {
      remove_if_present(summary_paths.temp_path);
      remove_if_present(diff_paths.temp_path);
      throw;
    }
  }
  atomic_replace(diff_paths);
  return result;
}

namespace {

struct BenchPass {
  std::uint64_t lines = 0;
  double seconds = 0;
  double p95_ns = 0;
  double max_ns = 0;
  double cpu_p95_ns = 0;
  double cpu_max_ns = 0;
  double batch_p95_ns = 0;
  double batch_max_ns = 0;
  std::string digest;
};

void fnv_update(std::uint64_t& digest, std::string_view bytes) {
  for (unsigned char c : bytes) {
    digest ^= c;
    digest *= 1099511628211ULL;
  }
}

std::string fnv_hex(std::uint64_t digest) {
  std::array<char, 8> bytes{};
  for (int i = 0; i < 8; ++i) {
    bytes[7 - i] = static_cast<char>(digest >> (i * 8));
  }
  return hex_string(std::string_view(bytes.data(), bytes.size()));
}

double thread_cpu_ns() {
  timespec time{};
  if (clock_gettime(CLOCK_THREAD_CPUTIME_ID, &time) != 0) return 0;
  return static_cast<double>(time.tv_sec) * 1e9 +
         static_cast<double>(time.tv_nsec);
}

template <typename Processor>
BenchPass run_bench_pass(const FormatSpec& spec,
                         const std::vector<DecimalValue>& bounds,
                         const std::string& input_path, std::size_t chunk_size,
                         std::size_t warmup, bool reference) {
  {
    LineReader warm_reader(input_path, chunk_size);
    BufferedSink warm_sink("/dev/null");
    std::unique_ptr<FastLineProcessor> fast;
    std::unique_ptr<ReferenceLineProcessor> ref;
    if (reference) {
      ref = std::make_unique<ReferenceLineProcessor>(spec, bounds);
    } else {
      fast = std::make_unique<FastLineProcessor>(spec, bounds);
    }
    std::string output;
    output.reserve(spec.line_width + 1);
    StreamLine line;
    std::size_t seen = 0;
    while (seen < warmup && warm_reader.next(line)) {
      std::string_view raw = without_cr(line.bytes, spec);
      output.clear();
      if (ref) {
        (void)ref->process(raw, output);
      } else {
        (void)fast->process(raw, output);
      }
      warm_sink.write(output);
      warm_sink.write("\n");
      ++seen;
    }
  }

  LineReader reader(input_path, chunk_size);
  BufferedSink sink("/dev/null", 1u << 20, false);
  std::unique_ptr<FastLineProcessor> fast;
  std::unique_ptr<ReferenceLineProcessor> ref;
  if (reference) {
    ref = std::make_unique<ReferenceLineProcessor>(spec, bounds);
  } else {
    fast = std::make_unique<FastLineProcessor>(spec, bounds);
  }
  std::vector<double> timings;
  timings.reserve(1u << 18);
  std::vector<double> cpu_timings;
  cpu_timings.reserve(1u << 18);
  std::vector<double> batch_wall_timings;
  batch_wall_timings.reserve(1024);
  double batch_wall_start = 0;
  std::size_t batch_lines = 0;
  std::string output;
  output.reserve(spec.line_width + 1);
  std::uint64_t output_digest = 1469598103934665603ULL;
  StreamLine line;
  std::uint64_t lines = 0;
  const auto begin = std::chrono::steady_clock::now();
  while (reader.next(line)) {
    std::string_view raw = without_cr(line.bytes, spec);
    output.clear();
    if (lines >= warmup && batch_lines == 0) {
      batch_wall_start =
          static_cast<double>(std::chrono::duration_cast<std::chrono::nanoseconds>(
                                  std::chrono::steady_clock::now().time_since_epoch())
                                  .count());
    }
    const auto start = std::chrono::steady_clock::now();
    const double cpu_start = thread_cpu_ns();
    if (ref) {
      (void)ref->process(raw, output);
    } else {
      (void)fast->process(raw, output);
    }
    const auto stop = std::chrono::steady_clock::now();
    const double cpu_stop = thread_cpu_ns();
    // Buffered archive I/O and checksum maintenance are part of total
    // throughput, but not of the per-line transform service-time tail.
    sink.write(output);
    sink.write("\n");
    fnv_update(output_digest, output);
    fnv_update(output_digest, "\n");
    if (lines >= warmup) {
      ++batch_lines;
      if (batch_lines == 1024) {
        const double batch_end =
            static_cast<double>(std::chrono::duration_cast<std::chrono::nanoseconds>(
                                    std::chrono::steady_clock::now().time_since_epoch())
                                    .count());
        batch_wall_timings.push_back(batch_end - batch_wall_start);
        batch_lines = 0;
      }
    }
    if (lines >= warmup) {
      timings.push_back(
          static_cast<double>(std::chrono::duration_cast<std::chrono::nanoseconds>(
                                  stop - start)
                                  .count()));
      cpu_timings.push_back(cpu_stop - cpu_start);
    }
    ++lines;
  }
  const auto end = std::chrono::steady_clock::now();
  sink.close();
  std::sort(timings.begin(), timings.end());
  std::sort(cpu_timings.begin(), cpu_timings.end());
  std::sort(batch_wall_timings.begin(), batch_wall_timings.end());
  BenchPass pass;
  pass.lines = lines;
  pass.seconds = std::chrono::duration<double>(end - begin).count();
  if (!timings.empty()) {
    const std::size_t rank =
        std::min(timings.size() - 1,
                 static_cast<std::size_t>(std::ceil(timings.size() * 0.95)) - 1);
    pass.p95_ns = timings[rank];
    pass.max_ns = timings.back();
    pass.cpu_p95_ns = cpu_timings[rank];
    pass.cpu_max_ns = cpu_timings.back();
  }
  if (!batch_wall_timings.empty()) {
    const std::size_t rank =
        std::min(batch_wall_timings.size() - 1,
                 static_cast<std::size_t>(
                     std::ceil(batch_wall_timings.size() * 0.95)) -
                     1);
    pass.batch_p95_ns = batch_wall_timings[rank];
    pass.batch_max_ns = batch_wall_timings.back();
  }
  pass.digest = fnv_hex(output_digest);
  return pass;
}

double median(std::vector<double> values) {
  if (values.empty()) return 0;
  std::sort(values.begin(), values.end());
  const std::size_t middle = values.size() / 2;
  if (values.size() % 2 != 0) return values[middle];
  return (values[middle - 1] + values[middle]) / 2.0;
}

}  // namespace

BenchReport run_bench(const BenchOptions& options) {
  FormatSpec spec = load_spec(options.spec_path);
  const std::vector<DecimalValue> bounds = parse_grade_bounds(spec);
  BenchReport report;
  report.repeats = std::max<std::size_t>(options.repeats, 1);
  for (std::size_t repeat = 0; repeat < report.repeats; ++repeat) {
    BenchPass fast = run_bench_pass<FastLineProcessor>(
        spec, bounds, options.input_path, options.chunk_size, options.warmup_lines,
        false);
    BenchPass reference = run_bench_pass<ReferenceLineProcessor>(
        spec, bounds, options.input_path, options.chunk_size, options.warmup_lines,
        true);
    BenchRun run;
    run.lines = std::min(fast.lines, reference.lines);
    run.fast_seconds = fast.seconds;
    run.reference_seconds = reference.seconds;
    run.fast_p95_ns = fast.p95_ns;
    run.fast_max_ns = fast.max_ns;
    run.fast_cpu_p95_ns = fast.cpu_p95_ns;
    run.fast_cpu_max_ns = fast.cpu_max_ns;
    run.fast_batch_p95_ns = fast.batch_p95_ns;
    run.fast_batch_max_ns = fast.batch_max_ns;
    run.reference_p95_ns = reference.p95_ns;
    run.reference_max_ns = reference.max_ns;
    run.reference_cpu_p95_ns = reference.cpu_p95_ns;
    run.reference_cpu_max_ns = reference.cpu_max_ns;
    run.reference_batch_p95_ns = reference.batch_p95_ns;
    run.reference_batch_max_ns = reference.batch_max_ns;
    run.throughput_ratio = fast.seconds > 0 ? reference.seconds / fast.seconds : 0;
    run.p95_ratio = fast.p95_ns > 0 ? reference.p95_ns / fast.p95_ns : 0;
    run.max_ratio = fast.max_ns > 0 ? reference.max_ns / fast.max_ns : 0;
    run.cpu_p95_ratio =
        fast.cpu_p95_ns > 0 ? reference.cpu_p95_ns / fast.cpu_p95_ns : 0;
    run.cpu_max_ratio =
        fast.cpu_max_ns > 0 ? reference.cpu_max_ns / fast.cpu_max_ns : 0;
    run.batch_p95_ratio =
        fast.batch_p95_ns > 0 ? reference.batch_p95_ns / fast.batch_p95_ns : 0;
    run.batch_max_ratio =
        fast.batch_max_ns > 0 ? reference.batch_max_ns / fast.batch_max_ns : 0;
    run.fast_digest = std::move(fast.digest);
    run.reference_digest = std::move(reference.digest);
    run.output_match = run.fast_digest == run.reference_digest;
    report.runs.push_back(std::move(run));
  }
  std::vector<double> fast_seconds;
  std::vector<double> reference_seconds;
  std::vector<double> fast_p95;
  std::vector<double> fast_max;
  std::vector<double> fast_cpu_p95;
  std::vector<double> fast_cpu_max;
  std::vector<double> fast_batch_p95;
  std::vector<double> fast_batch_max;
  std::vector<double> reference_p95;
  std::vector<double> reference_max;
  std::vector<double> reference_cpu_p95;
  std::vector<double> reference_cpu_max;
  std::vector<double> reference_batch_p95;
  std::vector<double> reference_batch_max;
  std::vector<double> throughput_ratio;
  std::vector<double> p95_ratio;
  std::vector<double> max_ratio;
  std::vector<double> cpu_p95_ratio;
  std::vector<double> cpu_max_ratio;
  std::vector<double> batch_p95_ratio;
  std::vector<double> batch_max_ratio;
  bool output_match = true;
  for (const BenchRun& run : report.runs) {
    fast_seconds.push_back(run.fast_seconds);
    reference_seconds.push_back(run.reference_seconds);
    fast_p95.push_back(run.fast_p95_ns);
    fast_max.push_back(run.fast_max_ns);
    fast_cpu_p95.push_back(run.fast_cpu_p95_ns);
    fast_cpu_max.push_back(run.fast_cpu_max_ns);
    fast_batch_p95.push_back(run.fast_batch_p95_ns);
    fast_batch_max.push_back(run.fast_batch_max_ns);
    reference_p95.push_back(run.reference_p95_ns);
    reference_max.push_back(run.reference_max_ns);
    reference_cpu_p95.push_back(run.reference_cpu_p95_ns);
    reference_cpu_max.push_back(run.reference_cpu_max_ns);
    reference_batch_p95.push_back(run.reference_batch_p95_ns);
    reference_batch_max.push_back(run.reference_batch_max_ns);
    throughput_ratio.push_back(run.throughput_ratio);
    p95_ratio.push_back(run.p95_ratio);
    max_ratio.push_back(run.max_ratio);
    cpu_p95_ratio.push_back(run.cpu_p95_ratio);
    cpu_max_ratio.push_back(run.cpu_max_ratio);
    batch_p95_ratio.push_back(run.batch_p95_ratio);
    batch_max_ratio.push_back(run.batch_max_ratio);
    output_match = output_match && run.output_match;
  }
  report.median.lines = report.runs.empty() ? 0 : report.runs.front().lines;
  report.median.fast_seconds = median(fast_seconds);
  report.median.reference_seconds = median(reference_seconds);
  report.median.fast_p95_ns = median(fast_p95);
  report.median.fast_max_ns = median(fast_max);
  report.median.fast_cpu_p95_ns = median(fast_cpu_p95);
  report.median.fast_cpu_max_ns = median(fast_cpu_max);
  report.median.fast_batch_p95_ns = median(fast_batch_p95);
  report.median.fast_batch_max_ns = median(fast_batch_max);
  report.median.reference_p95_ns = median(reference_p95);
  report.median.reference_max_ns = median(reference_max);
  report.median.reference_cpu_p95_ns = median(reference_cpu_p95);
  report.median.reference_cpu_max_ns = median(reference_cpu_max);
  report.median.reference_batch_p95_ns = median(reference_batch_p95);
  report.median.reference_batch_max_ns = median(reference_batch_max);
  report.median.throughput_ratio = median(throughput_ratio);
  report.median.p95_ratio = median(p95_ratio);
  report.median.max_ratio = median(max_ratio);
  report.median.cpu_p95_ratio = median(cpu_p95_ratio);
  report.median.cpu_max_ratio = median(cpu_max_ratio);
  report.median.batch_p95_ratio = median(batch_p95_ratio);
  report.median.batch_max_ratio = median(batch_max_ratio);
  report.median.fast_digest = report.runs.empty() ? "" : report.runs.front().fast_digest;
  report.median.reference_digest =
      report.runs.empty() ? "" : report.runs.front().reference_digest;
  report.median.output_match = output_match;
  report.peak_rss_kib = peak_rss_kib();
  report.lines = report.median.lines;
  report.median.lines = report.lines;
  return report;
}

std::string bench_report_json(const BenchReport& report, const FormatSpec& spec) {
  auto run_json = [](const BenchRun& run) {
    std::ostringstream out;
    out << "{\"lines\":" << run.lines << ",\"fast_seconds\":" << run.fast_seconds
        << ",\"reference_seconds\":" << run.reference_seconds
        << ",\"fast_lines_per_second\":"
        << (run.fast_seconds > 0 ? run.lines / run.fast_seconds : 0)
        << ",\"reference_lines_per_second\":"
        << (run.reference_seconds > 0 ? run.lines / run.reference_seconds : 0)
        << ",\"throughput_ratio\":" << run.throughput_ratio
        << ",\"fast_p95_ns\":" << run.fast_p95_ns
        << ",\"fast_max_ns\":" << run.fast_max_ns
        << ",\"fast_cpu_p95_ns\":" << run.fast_cpu_p95_ns
        << ",\"fast_cpu_max_ns\":" << run.fast_cpu_max_ns
        << ",\"fast_batch_p95_ns\":" << run.fast_batch_p95_ns
        << ",\"fast_batch_max_ns\":" << run.fast_batch_max_ns
        << ",\"reference_p95_ns\":" << run.reference_p95_ns
        << ",\"reference_max_ns\":" << run.reference_max_ns
        << ",\"reference_cpu_p95_ns\":" << run.reference_cpu_p95_ns
        << ",\"reference_cpu_max_ns\":" << run.reference_cpu_max_ns
        << ",\"reference_batch_p95_ns\":" << run.reference_batch_p95_ns
        << ",\"reference_batch_max_ns\":" << run.reference_batch_max_ns
        << ",\"p95_ratio\":" << run.p95_ratio
        << ",\"max_ratio\":" << run.max_ratio
        << ",\"cpu_p95_ratio\":" << run.cpu_p95_ratio
        << ",\"cpu_max_ratio\":" << run.cpu_max_ratio
        << ",\"batch_p95_ratio\":" << run.batch_p95_ratio
        << ",\"batch_max_ratio\":" << run.batch_max_ratio
        << ",\"output_match\":" << (run.output_match ? "true" : "false")
        << ",\"fast_digest\":\"" << run.fast_digest
        << "\",\"reference_digest\":\"" << run.reference_digest << "\"}";
    return out.str();
  };
  std::ostringstream out;
  out << "{\n  \"schema\":\"nightwatch-bench/v1\",\n"
      << "  \"versions\":{\"platform_version\":\""
      << json_escape(spec.platform_version) << "\",\"format_spec_id\":\""
      << json_escape(spec.spec_id) << "\",\"format_spec_sha256\":\""
      << spec.source_sha256 << "\"},\n"
      << "  \"line_count\":" << report.lines << ",\n"
      << "  \"repeats\":" << report.repeats << ",\n"
      << "  \"peak_rss_kib\":" << report.peak_rss_kib << ",\n"
      << "  \"median\":" << run_json(report.median) << ",\n"
      << "  \"runs\":[";
  for (std::size_t i = 0; i < report.runs.size(); ++i) {
    if (i) out << ",";
    out << run_json(report.runs[i]);
  }
  out << "]\n}\n";
  return out.str();
}

}  // namespace nightwatch
