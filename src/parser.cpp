#include "peak_review/parser.hpp"

#include <algorithm>
#include <cctype>
#include <cerrno>
#include <climits>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iterator>
#include <limits>
#include <regex>
#include <sstream>
#include <string_view>
#include <utility>

#if defined(__unix__) || defined(__APPLE__)
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#endif

namespace peak_review {
namespace {

inline bool is_space(unsigned char c) {
  return c == ' ' || c == '\t' || c == '\r' || c == '\n' || c == '\f' || c == '\v' ||
         c == ',' || c == ';' || c == '|';
}

inline bool is_sign(unsigned char c) { return c == '+' || c == '-'; }

inline std::string_view trim(std::string_view s) {
  while (!s.empty() && (s.front() == ' ' || s.front() == '\t' || s.front() == '\r' ||
                        s.front() == '\n')) {
    s.remove_prefix(1);
  }
  while (!s.empty() && (s.back() == ' ' || s.back() == '\t' || s.back() == '\r' ||
                        s.back() == '\n')) {
    s.remove_suffix(1);
  }
  return s;
}

inline bool starts_with(std::string_view value, std::string_view prefix) {
  return value.size() >= prefix.size() && value.compare(0, prefix.size(), prefix) == 0;
}

// Parses one signed decimal. Non-numeric separators are skipped by the caller.
inline bool parse_i64_at(const char*& p, const char* end, i64& value) {
  while (p < end && is_space(static_cast<unsigned char>(*p))) ++p;
  if (p >= end) return false;

  bool negative = false;
  if (*p == '-' || *p == '+') {
    negative = (*p == '-');
    ++p;
  }
  if (p >= end || *p < '0' || *p > '9') return false;

  u64 acc = 0;
  while (p < end && *p >= '0' && *p <= '9') {
    const unsigned digit = static_cast<unsigned>(*p - '0');
    if (acc > (std::numeric_limits<u64>::max() - digit) / 10u) return false;
    acc = acc * 10u + digit;
    ++p;
  }

  if (negative) {
    const u64 limit = static_cast<u64>(std::numeric_limits<i64>::max()) + 1u;
    if (acc > limit) return false;
    value = (acc == limit) ? std::numeric_limits<i64>::min()
                           : -static_cast<i64>(acc);
  } else {
    if (acc > static_cast<u64>(std::numeric_limits<i64>::max())) return false;
    value = static_cast<i64>(acc);
  }
  return true;
}

struct TokenView {
  const char* begin = nullptr;
  const char* end = nullptr;
};

inline bool parse_double_token(std::string_view token, double& out) {
  token = trim(token);
  if (token.empty()) return false;
  std::string tmp(token);
  char* ep = nullptr;
  errno = 0;
  const double v = std::strtod(tmp.c_str(), &ep);
  if (errno != 0 || ep == tmp.c_str()) return false;
  while (ep && *ep != '\0') {
    if (!is_space(static_cast<unsigned char>(*ep))) return false;
    ++ep;
  }
  out = v;
  return std::isfinite(v);
}

inline bool parse_integer_token(std::string_view token, i64& out) {
  token = trim(token);
  if (token.empty()) return false;
  const char* p = token.data();
  const char* end = token.data() + token.size();
  return parse_i64_at(p, end, out) && p == end;
}

inline bool looks_like_date(std::string_view token) {
  token = trim(token);
  if (token.size() == 8) {
    i64 d = 0;
    if (!parse_integer_token(token, d)) return false;
    return d >= 19000101 && d <= 21991231;
  }
  if (token.size() == 10 && token[4] == '-' && token[7] == '-') {
    return std::isdigit(static_cast<unsigned char>(token[0])) &&
           std::isdigit(static_cast<unsigned char>(token[1])) &&
           std::isdigit(static_cast<unsigned char>(token[2])) &&
           std::isdigit(static_cast<unsigned char>(token[3])) &&
           std::isdigit(static_cast<unsigned char>(token[5])) &&
           std::isdigit(static_cast<unsigned char>(token[6])) &&
           std::isdigit(static_cast<unsigned char>(token[8])) &&
           std::isdigit(static_cast<unsigned char>(token[9]));
  }
  return false;
}

inline i64 date_to_key(std::string_view token) {
  token = trim(token);
  if (token.size() == 8) {
    i64 d = 0;
    if (parse_integer_token(token, d)) return d;
  }
  if (token.size() == 10 && token[4] == '-' && token[7] == '-') {
    i64 d = 0;
    for (std::size_t i = 0; i < token.size(); ++i) {
      if (i == 4 || i == 7) continue;
      if (!std::isdigit(static_cast<unsigned char>(token[i]))) return 0;
      d = d * 10 + (token[i] - '0');
    }
    return d;
  }
  return 0;
}

std::vector<std::string_view> split_tokens(std::string_view line) {
  std::vector<std::string_view> out;
  std::size_t i = 0;
  while (i < line.size()) {
    while (i < line.size() && (line[i] == ' ' || line[i] == '\t' || line[i] == ',' ||
                               line[i] == ';' || line[i] == '|')) {
      ++i;
    }
    const std::size_t start = i;
    while (i < line.size() && line[i] != ' ' && line[i] != '\t' && line[i] != ',' &&
           line[i] != ';' && line[i] != '|') {
      ++i;
    }
    if (i > start) out.push_back(line.substr(start, i - start));
  }
  return out;
}

bool is_header(std::string_view line) {
  const std::string lower = [&]() {
    std::string s(line);
    std::transform(s.begin(), s.end(), s.begin(),
                   [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
    return s;
  }();
  return lower.find("batch") != std::string::npos ||
         lower.find("group") != std::string::npos ||
         lower.find("proportion") != std::string::npos ||
         lower.find("ratio") != std::string::npos;
}

}  // namespace

bool LedgerParser::parse_file(const std::string& path) {
#if defined(__unix__) || defined(__APPLE__)
  const int fd = ::open(path.c_str(), O_RDONLY);
  if (fd < 0) {
    stats.warnings.push_back("cannot open ledger: " + path);
    return false;
  }
  struct stat st {};
  if (::fstat(fd, &st) != 0 || st.st_size < 0) {
    ::close(fd);
    stats.warnings.push_back("cannot stat ledger: " + path);
    return false;
  }
  const std::size_t size = static_cast<std::size_t>(st.st_size);
  stats.total_bytes += size;
  if (size == 0) {
    ::close(fd);
    return true;
  }
  void* map = ::mmap(nullptr, size, PROT_READ, MAP_PRIVATE, fd, 0);
  if (map == MAP_FAILED) {
    ::close(fd);
    stats.warnings.push_back("cannot mmap ledger: " + path);
    return false;
  }
  const bool ok = parse_buffer(static_cast<const char*>(map), size, path);
  ::munmap(map, size);
  ::close(fd);
  return ok;
#else
  std::ifstream in(path, std::ios::binary);
  if (!in) {
    stats.warnings.push_back("cannot open ledger: " + path);
    return false;
  }
  std::string data((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
  stats.total_bytes += data.size();
  return parse_buffer(data.data(), data.size(), path);
#endif
}

bool LedgerParser::parse_buffer(const char* data, std::size_t size,
                                const std::string& source_name) {
  if (!data || size == 0) return true;

  const char* cursor = data;
  const char* const end = data + size;
  i64 line_no = 0;

  // UTF-8 BOM.
  if (size >= 3 && static_cast<unsigned char>(data[0]) == 0xEF &&
      static_cast<unsigned char>(data[1]) == 0xBB &&
      static_cast<unsigned char>(data[2]) == 0xBF) {
    cursor += 3;
  }

  while (cursor < end) {
    const char* line_end = static_cast<const char*>(std::memchr(cursor, '\n', static_cast<std::size_t>(end - cursor)));
    if (!line_end) line_end = end;
    std::string_view line(cursor, static_cast<std::size_t>(line_end - cursor));
    cursor = line_end < end ? line_end + 1 : end;
    ++line_no;
    ++stats.lines;

    line = trim(line);
    if (line.empty()) continue;

    i64 values[16] = {};
    int value_count = 0;
    bool overflow = false;
    const char* p = line.data();
    const char* const line_stop = line.data() + line.size();
    while (p < line_stop) {
      while (p < line_stop && is_space(static_cast<unsigned char>(*p))) ++p;
      if (p >= line_stop) break;
      if (!(*p >= '0' && *p <= '9') && !is_sign(static_cast<unsigned char>(*p))) {
        // A header, comments, or an event line. Stop numeric scanning.
        break;
      }
      i64 value = 0;
      if (!parse_i64_at(p, line_stop, value)) {
        overflow = true;
        break;
      }
      if (value_count < 16) values[value_count] = value;
      ++value_count;
    }

    // Last-resort fixed-width support for ledgers that omit separators and
    // write all eleven integers in equal-width columns.
    if (value_count == 0 && overflow && line.size() >= 11 && line.size() % 11 == 0) {
      const std::size_t width = line.size() / 11;
      bool fixed_ok = true;
      LedgerRow fixed;
      i64* fields[11] = {&fixed.batch, &fixed.group,  &fixed.injection, &fixed.scan,
                         &fixed.position, &fixed.intensity, &fixed.window, &fixed.match,
                         &fixed.duration, &fixed.complete, &fixed.arrival};
      for (int i = 0; i < 11; ++i) {
        const std::string_view chunk = line.substr(static_cast<std::size_t>(i) * width, width);
        if (!parse_integer_token(chunk, *fields[i])) {
          fixed_ok = false;
          break;
        }
      }
      if (fixed_ok) {
        fixed.line_no = line_no;
        if (on_row) on_row(fixed);
        ++stats.ledger_rows;
        continue;
      }
    }

    // Metadata/event lines often contain dates and a small integer event kind.
    const bool ledger_shape =
        value_count == 11 || (!options.strict_eleven_fields && (value_count == 10 || value_count == 9));
    if (!ledger_shape || overflow || line.front() == '#') {
      const auto tokens = split_tokens(line);
      bool event_like = false;
      MaintenanceEvent event;
      event.raw = std::string(line);
      i64 numeric[8] = {};
      int numeric_count = 0;
      for (const auto& tok : tokens) {
        i64 iv = 0;
        if (looks_like_date(tok)) {
          event.date = date_to_key(tok);
          event_like = true;
        } else if (parse_integer_token(tok, iv)) {
          if (numeric_count < 8) numeric[numeric_count] = iv;
          ++numeric_count;
        }
      }
      if (event_like) {
        if (numeric_count >= 2) {
          event.batch = numeric[0];
          event.kind = numeric[1];
        } else if (numeric_count == 1) {
          event.batch = numeric[0];
          event.kind = 1;
        }
        if (on_event) on_event(event);
        ++stats.event_lines;
        continue;
      }
      if (!overflow && !ledger_shape && value_count == 0 && is_header(line)) {
        ++stats.skipped_lines;
        continue;
      }
      if (line.front() == '#' || value_count == 0 || is_header(line)) {
        ++stats.skipped_lines;
        continue;
      }
      ++stats.malformed_lines;
      if (stats.warnings.size() < 32) {
        stats.warnings.push_back(source_name + ":" + std::to_string(line_no) +
                                 ": malformed numeric row");
      }
      continue;
    }

    if (value_count == 11) {
      LedgerRow row;
      row.batch = values[0];
      row.group = values[1];
      row.injection = values[2];
      row.scan = values[3];
      row.position = values[4];
      row.intensity = values[5];
      row.window = values[6];
      row.match = values[7];
      row.duration = values[8];
      row.complete = values[9];
      row.arrival = values[10];
      row.line_no = line_no;
      if (on_row) on_row(row);
      ++stats.ledger_rows;
      continue;
    }

    if (!options.strict_eleven_fields && value_count == 10) {
      // A missing completeness flag is interpreted as "unknown/complete" and is
      // surfaced in the result rather than silently dropping the record.
      LedgerRow row;
      row.batch = values[0];
      row.group = values[1];
      row.injection = values[2];
      row.scan = values[3];
      row.position = values[4];
      row.intensity = values[5];
      row.window = values[6];
      row.match = values[7];
      row.duration = values[8];
      row.complete = 1;
      row.arrival = values[9];
      row.line_no = line_no;
      if (on_row) on_row(row);
      ++stats.ledger_rows;
      continue;
    }

    if (!options.strict_eleven_fields && value_count == 9) {
      LedgerRow row;
      row.batch = values[0];
      row.group = values[1];
      row.injection = values[2];
      row.scan = values[3];
      row.position = values[4];
      row.intensity = values[5];
      row.window = values[6];
      row.match = values[7];
      row.duration = values[8];
      row.complete = 1;
      row.arrival = 0;
      row.line_no = line_no;
      if (on_row) on_row(row);
      ++stats.ledger_rows;
      continue;
    }

    ++stats.malformed_lines;
    if (stats.warnings.size() < 32) {
      stats.warnings.push_back(source_name + ":" + std::to_string(line_no) +
                               ": expected 11 integer fields, got " +
                               std::to_string(value_count));
    }
  }
  return true;
}

bool load_facts_file(const std::string& path, Facts& facts,
                     std::vector<std::string>& warnings) {
  std::ifstream in(path);
  if (!in) {
    warnings.push_back("cannot open facts file: " + path);
    return false;
  }

  std::string first_peek;
  {
    std::streampos pos = in.tellg();
    std::getline(in, first_peek);
    in.clear();
    in.seekg(pos);
  }
  const std::string trimmed_peek = [&]() {
    std::string s = first_peek;
    const auto begin = s.find_first_not_of(" \t\r\n");
    if (begin == std::string::npos) return std::string();
    return s.substr(begin);
  }();
  if (starts_with(trimmed_peek, "[") || starts_with(trimmed_peek, "{")) {
    std::ostringstream whole;
    whole << in.rdbuf();
    const std::string text = whole.str();
    const std::regex object_re(R"re(\{[^{}]*\})re");
    const std::regex batch_re(R"re("(?:batch|batch_id)"\s*:\s*(-?\d+))re");
    const std::regex group_re(
        R"re("(?:group|group_id|sample|sample_group|sample_group_id)"\s*:\s*(-?\d+))re");
    const std::regex prop_re(
        R"re("(?:proportion|prop|ratio|p|value|fact)"\s*:\s*"?([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)"?)re");
    const std::regex inj_re(R"re("(?:injections|injection_count|n)"\s*:\s*(-?\d+))re");
    for (std::sregex_iterator it(text.begin(), text.end(), object_re), end; it != end; ++it) {
      const std::string object = it->str();
      std::smatch bm;
      std::smatch gm;
      std::smatch pm;
      if (!std::regex_search(object, bm, batch_re)) continue;
      if (!std::regex_search(object, pm, prop_re)) continue;
      i64 batch = 0;
      double proportion = 0.0;
      if (!parse_integer_token(bm[1].str(), batch) ||
          !parse_double_token(pm[1].str(), proportion)) {
        continue;
      }
      FactValue value;
      value.present = true;
      value.proportion = proportion;
      std::smatch im;
      if (std::regex_search(object, im, inj_re)) {
        i64 n = 0;
        if (parse_integer_token(im[1].str(), n)) value.injections = n;
      }
      if (std::regex_search(object, gm, group_re)) {
        i64 group = 0;
        if (parse_integer_token(gm[1].str(), group)) {
          facts.by_batch_group[batch][group] = value;
          ++facts.rows;
          continue;
        }
      }
      facts.by_batch[batch] = value;
      ++facts.rows;
    }
    if (facts.rows == 0) warnings.push_back("no fact rows found in JSON: " + path);
    return true;
  }

  int batch_idx = 0;
  int group_idx = 1;
  int value_idx = 2;
  int injection_idx = -1;
  bool header_found = false;
  std::string line;
  u64 line_no = 0;

  while (std::getline(in, line)) {
    ++line_no;
    std::string_view sv = trim(line);
    if (sv.empty() || sv.front() == '#') continue;
    const auto tokens = split_tokens(sv);
    if (tokens.empty()) continue;

    i64 probe_integer = 0;
    double probe_double = 0.0;
    const bool first_is_numeric =
        parse_integer_token(tokens[0], probe_integer) || parse_double_token(tokens[0], probe_double);
    if (!header_found && !first_is_numeric) {
      std::string lower(sv);
      std::transform(lower.begin(), lower.end(), lower.begin(),
                     [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
      if (lower.find("batch") != std::string::npos) header_found = true;
      int found_batch = -1;
      int found_group = -1;
      int found_value = -1;
      int found_inj = -1;
      for (std::size_t i = 0; i < tokens.size(); ++i) {
        std::string name(tokens[i]);
        std::transform(name.begin(), name.end(), name.begin(),
                       [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
        if (name.find("batch") != std::string::npos) found_batch = static_cast<int>(i);
        else if (name.find("inject") != std::string::npos) found_inj = static_cast<int>(i);
        else if (name.find("group") != std::string::npos ||
                 name.find("sample") != std::string::npos) found_group = static_cast<int>(i);
        else if (name.find("prop") != std::string::npos ||
                 name.find("ratio") != std::string::npos ||
                 name.find("pct") != std::string::npos ||
                 name.find("p_value") != std::string::npos || name == "p" ||
                 name == "value") {
          found_value = static_cast<int>(i);
        }
      }
      if (found_value >= 0) {
        if (found_batch >= 0) batch_idx = found_batch;
        if (found_group >= 0) group_idx = found_group;
        value_idx = found_value;
        injection_idx = found_inj;
      }
      continue;
    }

    if (tokens.size() < 2) continue;
    i64 batch = 0;
    i64 group = 0;
    double value = 0.0;

    if (!header_found && tokens.size() == 2) {
      if (!parse_integer_token(tokens[0], batch) || !parse_double_token(tokens[1], value)) {
        continue;
      }
      FactValue fv;
      fv.present = true;
      fv.proportion = value;
      facts.by_batch[batch] = fv;
      ++facts.rows;
      continue;
    }

    const std::size_t need = static_cast<std::size_t>(std::max({batch_idx, group_idx, value_idx})) + 1u;
    if (tokens.size() < need) continue;
    if (!parse_integer_token(tokens[static_cast<std::size_t>(batch_idx)], batch)) continue;
    if (!parse_integer_token(tokens[static_cast<std::size_t>(group_idx)], group)) continue;
    if (!parse_double_token(tokens[static_cast<std::size_t>(value_idx)], value)) continue;

    FactValue fv;
    fv.present = true;
    fv.proportion = value;
    if (injection_idx >= 0 && static_cast<std::size_t>(injection_idx) < tokens.size()) {
      i64 n = 0;
      if (parse_integer_token(tokens[static_cast<std::size_t>(injection_idx)], n)) {
        fv.injections = n;
      }
    } else if (tokens.size() >= 4) {
      i64 n = 0;
      if (parse_integer_token(tokens[3], n)) fv.injections = n;
    }
    facts.by_batch_group[batch][group] = fv;
    ++facts.rows;
  }
  return true;
}

bool load_events_file(const std::string& path, std::vector<MaintenanceEvent>& events,
                      std::vector<std::string>& warnings) {
  std::ifstream in(path);
  if (!in) {
    warnings.push_back("cannot open events file: " + path);
    return false;
  }
  std::string line;
  while (std::getline(in, line)) {
    std::string_view sv = trim(line);
    if (sv.empty() || sv.front() == '#') continue;
    const auto tokens = split_tokens(sv);
    MaintenanceEvent event;
    event.raw = std::string(sv);
    i64 numeric[16] = {};
    int numeric_count = 0;
    for (const auto& tok : tokens) {
      if (looks_like_date(tok)) {
        event.date = date_to_key(tok);
      } else {
        i64 v = 0;
        if (parse_integer_token(tok, v)) {
          if (numeric_count < 16) numeric[numeric_count] = v;
          ++numeric_count;
        }
      }
    }
    if (event.date == 0) continue;
    if (numeric_count >= 2) {
      event.batch = numeric[0];
      event.kind = numeric[1];
    } else if (numeric_count == 1) {
      event.batch = numeric[0];
      event.kind = 1;
    }
    events.push_back(event);
  }
  return true;
}

}  // namespace peak_review
