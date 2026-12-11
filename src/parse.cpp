#include "birdsum/core.hpp"

#include <algorithm>
#include <atomic>
#include <cerrno>
#include <charconv>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <mutex>
#include <sstream>
#include <thread>
#include <unordered_map>

namespace birdsum {
namespace {

std::string trim(const std::string& in) {
  std::size_t a = 0;
  std::size_t b = in.size();
  while (a < b && (in[a] == ' ' || in[a] == '\t' || in[a] == '\r' ||
                   in[a] == '\n')) {
    ++a;
  }
  while (b > a && (in[b - 1] == ' ' || in[b - 1] == '\t' ||
                   in[b - 1] == '\r' || in[b - 1] == '\n')) {
    --b;
  }
  return in.substr(a, b - a);
}

std::string lower_ascii(std::string s) {
  for (char& c : s) {
    if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
  }
  return s;
}

std::string normalize_header(const std::string& in) {
  std::string s = trim(in);
  if (s.size() >= 3 && static_cast<unsigned char>(s[0]) == 0xEF &&
      static_cast<unsigned char>(s[1]) == 0xBB &&
      static_cast<unsigned char>(s[2]) == 0xBF) {
    s.erase(0, 3);
  }
  s = lower_ascii(s);
  std::string out;
  out.reserve(s.size());
  for (char c : s) {
    if (c == ' ' || c == '\t' || c == '_' || c == '-' || c == '(' ||
        c == ')' || c == '[' || c == ']' || c == '/' || c == '.') {
      continue;
    }
    out.push_back(c);
  }
  return out;
}

enum class Field {
  Unknown,
  Site,
  Round,
  Window,
  Start,
  End,
  Count,
  Net,
  Valid,
  Weight,
  Duplicate,
  DeclaredStart,
  DeclaredEnd,
  DeclaredNet,
  Definition
};

Field field_for_header(const std::string& raw) {
  const std::string h = normalize_header(raw);
  auto any = [&](std::initializer_list<const char*> names) {
    for (const char* n : names) {
      if (h == normalize_header(n)) return true;
    }
    return false;
  };
  if (any({"site", "siteid", "station", "stationid", "point", "pointid",
           "地点", "站点", "观测点", "观测点编号", "环志点", "环志点编号"})) {
    return Field::Site;
  }
  if (any({"round", "roundno", "roundid", "轮次", "重捕轮次", "轮次编号"})) {
    return Field::Round;
  }
  if (any({"window", "windowno", "windowid", "windowindex", "窗口",
           "窗口序号", "观测窗口", "观测窗口序号"})) {
    return Field::Window;
  }
  if (any({"start", "startmin", "startminute", "windowstart",
           "obsstart", "observedstart", "窗口起始", "窗口起始时刻", "开始",
           "开始时刻", "起始时刻", "起始整分", "窗口起始整分时刻"})) {
    return Field::Start;
  }
  if (any({"end", "endmin", "endminute", "windowend", "obsend",
           "observedend", "窗口结束", "窗口结束时刻", "结束", "结束时刻"})) {
    return Field::End;
  }
  if (any({"count", "recapturecount", "recaptures", "captures",
           "重捕计数", "重捕个体计数", "窗口内重捕个体计数", "计数"})) {
    return Field::Count;
  }
  if (any({"nethours", "nethour", "effort", "efforthours", "网具小时数",
           "网具小时数整数量化值", "努力量", "网具努力量", "nethoursmilli",
           "nethourscenti", "nethoursquantized", "effortmilli",
           "effortcenti"})) {
    return Field::Net;
  }
  if (any({"valid", "validity", "isvalid", "validflag",
           "观测有效性标记", "观测有效性", "有效标记", "有效性"})) {
    return Field::Valid;
  }
  if (any({"weight", "samplingweight", "sampleweight", "窗口抽样权重",
           "抽样权重", "权重"})) {
    return Field::Weight;
  }
  if (any({"duplicate", "duplicateflag", "dup", "isduplicate", "重复回传",
           "重复回传标记", "重复标记", "重复"})) {
    return Field::Duplicate;
  }
  if (any({"declaredstart", "declstart", "dstart", "声明起始",
           "声明窗口起始", "声明开始", "窗口定义起始", "declaredstartmin"})) {
    return Field::DeclaredStart;
  }
  if (any({"declaredend", "declend", "dend", "声明结束", "声明窗口结束",
           "窗口定义结束", "declaredendmin"})) {
    return Field::DeclaredEnd;
  }
  if (any({"declarednethours", "declnethours", "dnethours", "declarednet",
           "声明网具小时数", "声明努力量", "窗口定义网具小时数",
           "declarednethoursmilli", "declarednethourscenti"})) {
    return Field::DeclaredNet;
  }
  if (any({"definition", "windowdefinition", "segmentation", "segmentationid",
           "split", "splitid", "窗口定义", "切分口径", "切分方式",
           "窗口切分编号"})) {
    return Field::Definition;
  }
  return Field::Unknown;
}

std::vector<std::string> split_tsv(const std::string& line) {
  std::vector<std::string> out;
  std::size_t start = 0;
  for (std::size_t i = 0; i <= line.size(); ++i) {
    if (i == line.size() || line[i] == '\t') {
      out.push_back(line.substr(start, i - start));
      start = i + 1;
    }
  }
  return out;
}

bool parse_double(const std::string& raw, double& v) {
  std::string s = trim(raw);
  if (s.empty() || s == "NA" || s == "na" || s == "N/A" || s == "null" ||
      s == "NULL" || s == ".") {
    return false;
  }
  const char* begin = s.data();
  const char* end = begin + s.size();
  double x = 0.0;
  auto res = std::from_chars(begin, end, x);
  if (res.ec == std::errc() && res.ptr == end) {
    v = x;
    return true;
  }
  char* stop = nullptr;
  errno = 0;
  x = std::strtod(s.c_str(), &stop);
  if (stop == s.c_str() || errno == ERANGE) return false;
  while (*stop != '\0' && (*stop == ' ' || *stop == '\t' || *stop == '\r')) {
    ++stop;
  }
  if (*stop != '\0') return false;
  v = x;
  return true;
}

bool parse_int(const std::string& raw, int& v) {
  const std::string s = trim(raw);
  if (s.empty()) return false;
  int x = 0;
  auto res = std::from_chars(s.data(), s.data() + s.size(), x);
  if (res.ec == std::errc() && res.ptr == s.data() + s.size()) {
    v = x;
    return true;
  }
  double xd = 0.0;
  if (!parse_double(s, xd)) return false;
  if (xd < static_cast<double>(std::numeric_limits<int>::min()) ||
      xd > static_cast<double>(std::numeric_limits<int>::max())) {
    return false;
  }
  v = static_cast<int>(std::llround(xd));
  return true;
}

bool parse_bool(const std::string& raw, bool default_value, bool& v) {
  std::string s = lower_ascii(trim(raw));
  if (s.empty() || s == "na" || s == "n/a" || s == "null" || s == ".") {
    v = default_value;
    return true;
  }
  if (s == "1" || s == "true" || s == "t" || s == "yes" || s == "y" ||
      s == "valid" || s == "ok" || s == "有效" || s == "是") {
    v = true;
    return true;
  }
  if (s == "0" || s == "false" || s == "f" || s == "no" || s == "n" ||
      s == "invalid" || s == "无效" || s == "否") {
    v = false;
    return true;
  }
  double x = 0.0;
  if (parse_double(s, x)) {
    v = x != 0.0;
    return true;
  }
  return false;
}

bool parse_double_ptr(const char* b, const char* e, double& v) {
  while (b < e && (*b == ' ' || *b == '\t' || *b == '\r')) ++b;
  while (e > b && (e[-1] == ' ' || e[-1] == '\t' || e[-1] == '\r')) --e;
  if (b == e) return false;
  if ((e - b) == 2 && ((b[0] == 'N' && b[1] == 'A') ||
                       (b[0] == 'n' && b[1] == 'a'))) {
    return false;
  }
  double x = 0.0;
  auto res = std::from_chars(b, e, x);
  if (res.ec == std::errc() && res.ptr == e) {
    v = x;
    return true;
  }
  std::string s(b, e);
  return parse_double(s, v);
}

bool parse_int_ptr(const char* b, const char* e, int& v) {
  while (b < e && (*b == ' ' || *b == '\t' || *b == '\r')) ++b;
  while (e > b && (e[-1] == ' ' || e[-1] == '\t' || e[-1] == '\r')) --e;
  if (b == e) return false;
  int x = 0;
  auto res = std::from_chars(b, e, x);
  if (res.ec == std::errc() && res.ptr == e) {
    v = x;
    return true;
  }
  std::string s(b, e);
  return parse_int(s, v);
}

bool parse_bool_ptr(const char* b, const char* e, bool default_value, bool& v) {
  while (b < e && (*b == ' ' || *b == '\t' || *b == '\r')) ++b;
  while (e > b && (e[-1] == ' ' || e[-1] == '\t' || e[-1] == '\r')) --e;
  if (b == e) {
    v = default_value;
    return true;
  }
  std::string s(b, e);
  return parse_bool(s, default_value, v);
}

double column_scale(const std::string& header, const Config& cfg,
                    bool positional) {
  if (cfg.effort_scale_explicit) return cfg.effort_scale;
  if (positional) return cfg.effort_scale;
  const std::string h = normalize_header(header);
  if (h.find("milli") != std::string::npos ||
      h.find("千分之一") != std::string::npos) {
    return 1000.0;
  }
  if (h.find("centi") != std::string::npos ||
      h.find("百分之一") != std::string::npos) {
    return 100.0;
  }
  return 1.0;
}

struct Layout {
  bool header = false;
  std::unordered_map<Field, int> idx;
  int site = -1, round = -1, window = -1, start = -1, end = -1, count = -1;
  int net = -1, valid = -1, weight = -1, duplicate = -1;
  int dstart = -1, dend = -1, dnet = -1, definition = -1;
  double net_scale = 1.0;
  double dnet_scale = 1.0;
  int ncols = 0;
};

bool build_layout(const std::vector<std::string>& cols, bool header,
                  const Config& cfg, Layout& layout, std::string& error) {
  layout = Layout();
  layout.header = header;
  layout.ncols = static_cast<int>(cols.size());
  if (header) {
    for (int i = 0; i < static_cast<int>(cols.size()); ++i) {
      Field f = field_for_header(cols[static_cast<std::size_t>(i)]);
      if (f != Field::Unknown && !layout.idx.count(f)) {
        layout.idx[f] = i;
      }
    }
    auto get = [&](Field f) {
      auto it = layout.idx.find(f);
      return it == layout.idx.end() ? -1 : it->second;
    };
    layout.site = get(Field::Site);
    layout.round = get(Field::Round);
    layout.window = get(Field::Window);
    layout.start = get(Field::Start);
    layout.end = get(Field::End);
    layout.count = get(Field::Count);
    layout.net = get(Field::Net);
    layout.valid = get(Field::Valid);
    layout.weight = get(Field::Weight);
    layout.duplicate = get(Field::Duplicate);
    layout.dstart = get(Field::DeclaredStart);
    layout.dend = get(Field::DeclaredEnd);
    layout.dnet = get(Field::DeclaredNet);
    layout.definition = get(Field::Definition);
    if (layout.net >= 0) {
      layout.net_scale =
          column_scale(cols[static_cast<std::size_t>(layout.net)], cfg, false);
    }
    if (layout.dnet >= 0) {
      layout.dnet_scale = column_scale(
          cols[static_cast<std::size_t>(layout.dnet)], cfg, false);
    }
  } else {
    if (cols.size() < 10) {
      error = "positional TSV needs at least 10 columns";
      return false;
    }
    layout.site = 0;
    layout.round = 1;
    layout.window = 2;
    layout.start = 3;
    layout.end = 4;
    layout.count = 5;
    layout.net = 6;
    layout.valid = 7;
    layout.weight = 8;
    layout.duplicate = 9;
    if (cols.size() > 10) layout.dstart = 10;
    if (cols.size() > 11) layout.dend = 11;
    if (cols.size() > 12) layout.dnet = 12;
    if (cols.size() > 13) layout.definition = 13;
    layout.net_scale = cfg.effort_scale;
    layout.dnet_scale = cfg.effort_scale;
  }
  if (layout.site < 0 || layout.round < 0 || layout.window < 0 ||
      layout.count < 0 || layout.net < 0 || layout.start < 0 ||
      layout.end < 0) {
    error = "missing one of required columns: site, round, window, start, "
            "end, count, net_hours";
    return false;
  }
  return true;
}

bool looks_like_header(const std::vector<std::string>& cols) {
  for (const std::string& c : cols) {
    if (field_for_header(c) != Field::Unknown) return true;
  }
  return false;
}

bool parse_row_fast(const char* line_begin, const char* line_end,
                    const Layout& layout, long line_no, RawRow& row,
                    std::string& error) {
  row = RawRow();
  row.weight = 1.0;
  bool have_site = false, have_round = false, have_window = false;
  bool have_start = false, have_end = false, have_count = false, have_net = false;
  bool has_ds = false, has_de = false, has_dn = false;
  double net = 0.0, dnet = 0.0;
  const char* p = line_begin;
  int col = 0;
  while (p <= line_end) {
    const char* q = p;
    while (q < line_end && *q != '\t') ++q;
    if (col == layout.site) {
      row.site.assign(p, q);
      have_site = true;
    } else if (col == layout.round) {
      have_round = parse_int_ptr(p, q, row.round);
    } else if (col == layout.window) {
      have_window = parse_int_ptr(p, q, row.window);
    } else if (col == layout.start) {
      have_start = parse_double_ptr(p, q, row.start);
    } else if (col == layout.end) {
      have_end = parse_double_ptr(p, q, row.end);
    } else if (col == layout.count) {
      have_count = parse_double_ptr(p, q, row.count);
    } else if (col == layout.net) {
      have_net = parse_double_ptr(p, q, net);
    } else if (col == layout.valid) {
      if (!parse_bool_ptr(p, q, true, row.valid)) {
        error = "bad validity flag on line " + std::to_string(line_no);
        return false;
      }
    } else if (col == layout.weight) {
      double w = 1.0;
      if (parse_double_ptr(p, q, w)) {
        row.weight = w;
      } else {
        while (p < q && (*p == ' ' || *p == '\t')) ++p;
        if (p < q) {
          error = "bad sampling weight on line " + std::to_string(line_no);
          return false;
        }
      }
    } else if (col == layout.duplicate) {
      if (!parse_bool_ptr(p, q, false, row.duplicate)) {
        error = "bad duplicate flag on line " + std::to_string(line_no);
        return false;
      }
    } else if (col == layout.dstart) {
      has_ds = parse_double_ptr(p, q, row.declared_start);
    } else if (col == layout.dend) {
      has_de = parse_double_ptr(p, q, row.declared_end);
    } else if (col == layout.dnet) {
      has_dn = parse_double_ptr(p, q, dnet);
    } else if (col == layout.definition) {
      row.definition.assign(p, q);
    }
    ++col;
    if (q == line_end) break;
    p = q + 1;
  }
  if (!have_site || row.site.empty()) {
    error = "empty site id on line " + std::to_string(line_no);
    return false;
  }
  if (!have_round || !have_window) {
    error = "bad round/window on line " + std::to_string(line_no);
    return false;
  }
  if (!have_start || !have_end) {
    error = "bad window interval on line " + std::to_string(line_no);
    return false;
  }
  if (!have_count) {
    error = "bad recapture count on line " + std::to_string(line_no);
    return false;
  }
  if (!have_net) {
    error = "bad net hours on line " + std::to_string(line_no);
    return false;
  }
  row.net_hours = net / layout.net_scale;
  if (!(row.weight > 0.0) || !std::isfinite(row.weight)) {
    error = "sampling weight must be positive on line " +
            std::to_string(line_no);
    return false;
  }
  row.has_declaration = has_ds || has_de || has_dn;
  row.declared_start = has_ds ? row.declared_start : row.start;
  row.declared_end = has_de ? row.declared_end : row.end;
  row.declared_net_hours = has_dn ? dnet / layout.dnet_scale : row.net_hours;
  row.source_line = line_no;
  return true;
}

}  // namespace

bool parse_corpus(const std::string& path, const Config& cfg, Corpus& out,
                  std::string& error) {
  std::ifstream in(path, std::ios::binary | std::ios::ate);
  if (!in) {
    error = "cannot open corpus: " + path;
    return false;
  }
  const std::streamoff size = in.tellg();
  if (size < 0) {
    error = "cannot size corpus: " + path;
    return false;
  }
  std::string data(static_cast<std::size_t>(size), '\0');
  in.seekg(0);
  if (size > 0) {
    in.read(&data[0], size);
    if (!in) {
      error = "cannot read corpus: " + path;
      return false;
    }
  }
  out = Corpus();
  out.cfg = cfg;
  out.source_path = path;

  // Locate the first content line to decide header vs positional layout.
  std::size_t first_begin = 0;
  std::size_t first_end = 0;
  while (first_begin < data.size()) {
    first_end = data.find('\n', first_begin);
    if (first_end == std::string::npos) first_end = data.size();
    std::size_t e = first_end;
    if (e > first_begin && data[e - 1] == '\r') --e;
    if (e > first_begin && data[first_begin] != '#') break;
    first_begin = first_end + 1;
  }
  if (first_begin >= data.size()) {
    error = "empty corpus: " + path;
    return false;
  }
  std::string first_line = data.substr(first_begin, first_end - first_begin);
  if (!first_line.empty() && first_line.back() == '\r') first_line.pop_back();
  std::vector<std::string> first_cols = split_tsv(first_line);
  Layout layout;
  bool have_layout = false;
  std::size_t data_start = 0;
  if (looks_like_header(first_cols)) {
    if (!build_layout(first_cols, true, cfg, layout, error)) {
      error = path + ": " + error;
      return false;
    }
    have_layout = true;
    data_start = first_end < data.size() ? first_end + 1 : data.size();
  } else {
    if (!build_layout(first_cols, false, cfg, layout, error)) {
      error = path + ": " + error;
      return false;
    }
    have_layout = true;
  }

  int nt = static_cast<int>(std::thread::hardware_concurrency());
  if (nt <= 0) nt = 4;
  nt = std::max(1, std::min(24, nt));
  if (data.size() < 2 * 1024 * 1024) nt = 1;
  const std::size_t region = data.size() - data_start;
  std::vector<std::pair<std::size_t, std::size_t>> ranges;
  ranges.reserve(static_cast<std::size_t>(nt));
  for (int t = 0; t < nt; ++t) {
    std::size_t begin =
        data_start + region * static_cast<std::size_t>(t) /
                         static_cast<std::size_t>(nt);
    std::size_t end =
        data_start + region * static_cast<std::size_t>(t + 1) /
                         static_cast<std::size_t>(nt);
    if (t > 0) {
      while (begin < data.size() && data[begin - 1] != '\n') ++begin;
    }
    if (t + 1 < nt) {
      while (end < data.size() && data[end - 1] != '\n') ++end;
    }
    if (begin < end) ranges.emplace_back(begin, end);
  }

  std::vector<std::vector<RawRow>> blocks(ranges.size());
  std::vector<std::vector<std::string>> block_sites(ranges.size());
  std::atomic<bool> failed{false};
  std::mutex error_mutex;
  auto worker = [&](std::size_t ti) {
    const std::size_t begin = ranges[ti].first;
    const std::size_t end = ranges[ti].second;
    std::size_t pos = begin;
    long local_line = 0;
    while (pos < end && !failed.load(std::memory_order_relaxed)) {
      std::size_t e = data.find('\n', pos);
      if (e == std::string::npos || e > end) e = end;
      const char* lb = data.data() + pos;
      const char* le = data.data() + e;
      pos = e + 1;
      if (le > lb && le[-1] == '\r') --le;
      if (lb == le) continue;
      if (*lb == '#') {
        std::string rest = trim(std::string(lb + 1, le));
        if (rest.size() >= 5) {
          const std::string key = lower_ascii(rest.substr(0, 5));
          if (key == "site " || key == "site\t") {
            std::string s = trim(rest.substr(5));
            if (!s.empty()) block_sites[ti].push_back(s);
          }
        }
        continue;
      }
      ++local_line;
      RawRow row;
      std::string row_error;
      if (!parse_row_fast(lb, le, layout, local_line, row, row_error)) {
        std::lock_guard<std::mutex> lock(error_mutex);
        if (!failed.exchange(true)) error = path + ": " + row_error;
        break;
      }
      block_sites[ti].push_back(row.site);
      blocks[ti].push_back(std::move(row));
    }
  };

  if (ranges.size() <= 1) {
    if (!ranges.empty()) worker(0);
  } else {
    std::vector<std::thread> threads;
    threads.reserve(ranges.size());
    for (std::size_t t = 0; t < ranges.size(); ++t) {
      threads.emplace_back(worker, t);
    }
    for (std::thread& th : threads) th.join();
  }
  if (failed.load()) return false;

  std::size_t total = 0;
  for (const auto& b : blocks) total += b.size();
  out.rows.reserve(total);
  for (auto& b : blocks) {
    for (RawRow& r : b) {
      r.source_line = static_cast<long>(out.rows.size() + 1);
      out.rows.push_back(std::move(r));
    }
  }
  for (auto& b : block_sites) {
    out.roster.insert(out.roster.end(),
                      std::make_move_iterator(b.begin()),
                      std::make_move_iterator(b.end()));
  }
  if (!have_layout && out.rows.empty() && out.roster.empty()) {
    error = "empty corpus: " + path;
    return false;
  }
  std::sort(out.roster.begin(), out.roster.end());
  out.roster.erase(std::unique(out.roster.begin(), out.roster.end()),
                   out.roster.end());
  return true;
}

bool parse_definitions(const std::string& path, const Config& cfg,
                       std::vector<RawRow>& out, std::string& error) {
  std::ifstream in(path, std::ios::binary);
  if (!in) {
    error = "cannot open window definitions: " + path;
    return false;
  }
  std::string line;
  long line_no = 0;
  Layout layout;
  bool have_layout = false;
  bool first_content = true;
  out.clear();
  while (std::getline(in, line)) {
    ++line_no;
    if (!line.empty() && line.back() == '\r') line.pop_back();
    if (line.empty() || line[0] == '#') continue;
    std::vector<std::string> cols = split_tsv(line);
    if (first_content) {
      first_content = false;
      const bool header = looks_like_header(cols);
      // Definitions may omit count/valid/weight/duplicate.
      if (header) {
        layout = Layout();
        layout.header = true;
        layout.ncols = static_cast<int>(cols.size());
        for (int i = 0; i < static_cast<int>(cols.size()); ++i) {
          Field f = field_for_header(cols[static_cast<std::size_t>(i)]);
          if (f != Field::Unknown && !layout.idx.count(f)) layout.idx[f] = i;
        }
        auto get = [&](Field f) {
          auto it = layout.idx.find(f);
          return it == layout.idx.end() ? -1 : it->second;
        };
        layout.site = get(Field::Site);
        layout.round = get(Field::Round);
        layout.window = get(Field::Window);
        layout.start = get(Field::Start);
        layout.end = get(Field::End);
        layout.dstart = get(Field::DeclaredStart);
        layout.dend = get(Field::DeclaredEnd);
        layout.dnet = get(Field::DeclaredNet);
        if (layout.dstart < 0) layout.dstart = layout.start;
        if (layout.dend < 0) layout.dend = layout.end;
        if (layout.dnet < 0) layout.dnet = get(Field::Net);
        layout.definition = get(Field::Definition);
        if (layout.dnet >= 0) {
          layout.dnet_scale = column_scale(
              cols[static_cast<std::size_t>(layout.dnet)], cfg, false);
        }
      } else {
        if (cols.size() < 8) {
          error = path + ": definitions need at least 8 columns";
          return false;
        }
        layout = Layout();
        layout.site = 0;
        layout.round = 1;
        layout.window = 2;
        layout.dstart = 3;
        layout.dend = 4;
        layout.dnet = 5;
        layout.definition = 6;
        layout.dnet_scale = cfg.effort_scale;
      }
      if (layout.site < 0 || layout.round < 0 || layout.window < 0 ||
          layout.dstart < 0 || layout.dend < 0) {
        error = path + ": missing site/round/window/declared interval";
        return false;
      }
      have_layout = true;
    }
    auto cell = [&](int i) -> std::string {
      if (i < 0 || i >= static_cast<int>(cols.size())) return std::string();
      return cols[static_cast<std::size_t>(i)];
    };
    RawRow row;
    row.site = trim(cell(layout.site));
    if (row.site.empty() || !parse_int(cell(layout.round), row.round) ||
        !parse_int(cell(layout.window), row.window)) {
      error = path + ": bad definition key on line " + std::to_string(line_no);
      return false;
    }
    double ds = 0.0, de = 0.0;
    if (!parse_double(cell(layout.dstart), ds) ||
        !parse_double(cell(layout.dend), de)) {
      error = path + ": bad declared interval on line " +
              std::to_string(line_no);
      return false;
    }
    double dn = kNaN;
    if (layout.dnet >= 0) {
      if (!parse_double(cell(layout.dnet), dn)) {
        error = path + ": bad declared net hours on line " +
                std::to_string(line_no);
        return false;
      }
      dn /= layout.dnet_scale;
    }
    row.start = ds;
    row.end = de;
    row.declared_start = ds;
    row.declared_end = de;
    row.declared_net_hours = std::isfinite(dn) ? dn : 0.0;
    row.has_declaration = true;
    row.definition_only = true;
    row.definition = trim(cell(layout.definition));
    row.source_line = line_no;
    out.push_back(std::move(row));
  }
  if (!have_layout && out.empty()) {
    error = "empty definitions file: " + path;
    return false;
  }
  return true;
}

bool parse_roster(const std::string& path, std::vector<std::string>& out,
                  std::string& error) {
  std::ifstream in(path, std::ios::binary);
  if (!in) {
    error = "cannot open site roster: " + path;
    return false;
  }
  out.clear();
  std::string line;
  while (std::getline(in, line)) {
    if (!line.empty() && line.back() == '\r') line.pop_back();
    if (line.empty() || line[0] == '#') continue;
    std::vector<std::string> cols = split_tsv(line);
    std::string s = trim(cols.empty() ? std::string() : cols[0]);
    if (s.empty()) continue;
    const std::string norm = normalize_header(s);
    if (norm == "site" || norm == "siteid" || norm == "观测点" ||
        norm == "观测点编号") {
      continue;
    }
    out.push_back(s);
  }
  std::sort(out.begin(), out.end());
  out.erase(std::unique(out.begin(), out.end()), out.end());
  return true;
}

bool write_corpus(const Corpus& corpus, const std::string& path,
                  std::string& error) {
  std::ofstream out(path, std::ios::binary);
  if (!out) {
    error = "cannot write corpus: " + path;
    return false;
  }
  out << "site\tround\twindow\tstart_min\tend_min\tcount\tnet_hours_milli\t"
         "valid\tweight\tduplicate\tdeclared_start_min\tdeclared_end_min\t"
         "declared_net_hours_milli\tdefinition\n";
  out.setf(std::ios::fixed);
  out.precision(3);
  for (const RawRow& r : corpus.rows) {
    out << r.site << '\t' << r.round << '\t' << r.window << '\t' << r.start
        << '\t' << r.end << '\t' << std::llround(r.count) << '\t'
        << std::llround(r.net_hours * 1000.0) << '\t' << (r.valid ? 1 : 0)
        << '\t' << r.weight << '\t' << (r.duplicate ? 1 : 0) << '\t'
        << r.declared_start << '\t' << r.declared_end << '\t'
        << std::llround(r.declared_net_hours * 1000.0) << '\t' << r.definition
        << '\n';
  }
  if (!out) {
    error = "write failed: " + path;
    return false;
  }
  return true;
}

}  // namespace birdsum
