#include "birdsum/core.hpp"

#include <algorithm>
#include <charconv>
#include <cstdio>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <map>
#include <set>
#include <sstream>
#include <thread>
#include <unordered_map>

namespace birdsum {
namespace {

std::string num(long double v, int precision = 12) {
  if (!std::isfinite(static_cast<double>(v))) return "NA";
  char buf[96];
  std::snprintf(buf, sizeof(buf), "%.*Lf", precision, v);
  std::string s(buf);
  while (s.size() > 1 && s.back() == '0' && s.find('.') != std::string::npos) {
    s.pop_back();
  }
  if (!s.empty() && s.back() == '.') s.pop_back();
  if (s == "-0") s = "0";
  return s;
}

std::string numd(double v, int precision = 6) {
  return num(static_cast<long double>(v), precision);
}

std::string join(const std::vector<std::string>& v) {
  std::size_t total = 0;
  for (const std::string& s : v) total += s.size() + 1;
  std::string out;
  out.reserve(total);
  for (std::size_t i = 0; i < v.size(); ++i) {
    if (i) out.push_back('\t');
    out += v[i];
  }
  return out;
}

bool write_lines(const std::string& path, const std::vector<std::string>& lines,
                 std::string& error) {
  std::ofstream out(path, std::ios::binary);
  if (!out) {
    error = "cannot write " + path;
    return false;
  }
  std::size_t total = 0;
  for (const std::string& s : lines) total += s.size() + 1;
  std::string buffer;
  buffer.reserve(total);
  for (const std::string& s : lines) {
    buffer += s;
    buffer.push_back('\n');
  }
  out.write(buffer.data(), static_cast<std::streamsize>(buffer.size()));
  if (!out) {
    error = "write failed " + path;
    return false;
  }
  return true;
}

void append_stats(std::vector<std::string>& row, const Stats& s) {
  const bool ok = s.ok;
  row.push_back(ok ? num(s.count) : "NA");
  row.push_back(ok ? num(s.count_lo) : "NA");
  row.push_back(ok ? num(s.count_hi) : "NA");
  row.push_back(ok ? num(s.effort) : "NA");
  row.push_back(ok ? num(s.cpue) : "NA");
  row.push_back(ok ? num(s.cpue_lo) : "NA");
  row.push_back(ok ? num(s.cpue_hi) : "NA");
  row.push_back(ok ? num(s.width) : "NA");
  row.push_back(ok ? num(s.poisson_width) : "NA");
  row.push_back(ok ? num(s.width_ratio) : "NA");
  row.push_back(ok ? num(s.phi) : "NA");
}

int round_included(const RoundResult& rr) {
  if (!rr.segmented) return rr.overall.ok ? rr.overall.n_windows : 0;
  int n = 0;
  for (const SegmentResult& s : rr.segments) n += s.stats.n_windows;
  return n;
}

double window_start_time(const WindowRec& w) {
  if (std::isfinite(w.declared_start)) return w.declared_start;
  return w.observed_start;
}

double window_end_time(const WindowRec& w) {
  if (std::isfinite(w.declared_end)) return w.declared_end;
  return w.observed_end;
}

std::string json_escape(const std::string& s) {
  std::ostringstream os;
  for (char c : s) {
    switch (c) {
      case '"':
        os << "\\\"";
        break;
      case '\\':
        os << "\\\\";
        break;
      case '\n':
        os << "\\n";
        break;
      case '\r':
        os << "\\r";
        break;
      case '\t':
        os << "\\t";
        break;
      default:
        os << c;
        break;
    }
  }
  return os.str();
}

std::vector<std::vector<std::string>> read_tsv(const std::string& path,
                                               std::string& error) {
  std::ifstream in(path, std::ios::binary);
  std::vector<std::vector<std::string>> rows;
  if (!in) {
    error = "cannot open " + path;
    return rows;
  }
  std::string line;
  while (std::getline(in, line)) {
    if (!line.empty() && line.back() == '\r') line.pop_back();
    if (line.empty()) continue;
    std::vector<std::string> cols;
    std::size_t start = 0;
    for (std::size_t i = 0; i <= line.size(); ++i) {
      if (i == line.size() || line[i] == '\t') {
        cols.push_back(line.substr(start, i - start));
        start = i + 1;
      }
    }
    rows.push_back(std::move(cols));
  }
  return rows;
}

std::map<std::string, int> header_index(
    const std::vector<std::string>& header) {
  std::map<std::string, int> m;
  for (int i = 0; i < static_cast<int>(header.size()); ++i) m[header[i]] = i;
  return m;
}

std::string get(const std::vector<std::string>& row,
                const std::map<std::string, int>& idx, const std::string& key) {
  auto it = idx.find(key);
  if (it == idx.end() || it->second < 0 ||
      it->second >= static_cast<int>(row.size())) {
    return std::string();
  }
  return row[static_cast<std::size_t>(it->second)];
}

struct WindowLines {
  std::vector<std::string> windows;
  std::vector<std::string> include;
};

inline void append_tab(std::string& s) {
  if (!s.empty()) s.push_back('\t');
}

void append_int(std::string& s, long long v) {
  char buf[32];
  auto res = std::to_chars(buf, buf + sizeof(buf), v);
  s.append(buf, static_cast<std::size_t>(res.ptr - buf));
}

void emit_site_windows(const SiteResult& sr, WindowLines& out) {
  for (const RoundResult& rr : sr.rounds) {
    auto emit = [&](const WindowRec& w, const std::string& role) {
      std::string x;
      x.reserve(192);
      x += sr.site;
      append_tab(x);
      append_int(x, rr.round);
      append_tab(x);
      append_int(x, w.window);
      append_tab(x);
      x += role;
      append_tab(x);
      append_int(x, static_cast<long long>(std::llround(window_start_time(w))));
      append_tab(x);
      append_int(x, static_cast<long long>(std::llround(window_end_time(w))));
      append_tab(x);
      append_int(x, static_cast<long long>(std::llround(w.net_hours * 1000.0)));
      append_tab(x);
      append_int(x, static_cast<long long>(std::llround(w.count)));
      append_tab(x);
      x += w.definition;
      append_tab(x);
      x += disposition_code(w.disposition);
      append_tab(x);
      x += reason_code(w.reason);
      append_tab(x);
      x += reason_label(w.reason);
      append_tab(x);
      append_int(x, w.segment);
      out.windows.push_back(std::move(x));
      if (w.included() && !rr.segmented) {
        std::string y;
        y.reserve(48);
        y += sr.site;
        append_tab(y);
        append_int(y, rr.round);
        append_tab(y);
        append_int(y, w.window);
        append_tab(y);
        append_int(y,
                   static_cast<long long>(std::llround(w.net_hours * 1000.0)));
        append_tab(y);
        y += w.short_window ? "short_window_included" : "";
        out.include.push_back(std::move(y));
      }
    };
    for (const WindowRec& w : rr.windows) {
      emit(w, w.present ? "canonical" : "declaration_only");
    }
    for (const WindowRec& w : rr.extra_rows) emit(w, "duplicate");
  }
}

bool write_window_tables(const AnalysisResult& result, const std::string& outdir,
                         std::string& error) {
  WindowLines all;
  all.windows.push_back(
      "site\tround\twindow\trow_role\tstart_min\tend_min\tnet_hours_milli\t"
      "recapture_count\tdefinition\tdisposition\treason_code\treason_label\t"
      "segment");
  all.include.push_back(
      "site\tround\twindow\tnet_hours_milli\tnote");

  int nt = static_cast<int>(std::thread::hardware_concurrency());
  if (nt <= 0) nt = 4;
  nt = std::max(1, std::min(24, nt));
  if (result.n_rows < 100000 || result.sites.size() < 64) nt = 1;

  if (nt == 1) {
    for (const SiteResult& sr : result.sites) emit_site_windows(sr, all);
  } else {
    std::vector<WindowLines> blocks(static_cast<std::size_t>(nt));
    std::vector<std::thread> threads;
    const std::size_t chunk = (result.sites.size() + nt - 1) / nt;
    for (int t = 0; t < nt; ++t) {
      const std::size_t begin = static_cast<std::size_t>(t) * chunk;
      const std::size_t end = std::min(result.sites.size(), begin + chunk);
      if (begin >= end) break;
      threads.emplace_back([&, t, begin, end]() {
        for (std::size_t i = begin; i < end; ++i) {
          emit_site_windows(result.sites[i], blocks[static_cast<std::size_t>(t)]);
        }
      });
    }
    for (std::thread& th : threads) th.join();
    std::size_t total_windows = 0, total_include = 0;
    for (const WindowLines& b : blocks) {
      total_windows += b.windows.size();
      total_include += b.include.size();
    }
    all.windows.reserve(all.windows.size() + total_windows);
    all.include.reserve(all.include.size() + total_include);
    for (const WindowLines& b : blocks) {
      all.windows.insert(all.windows.end(), b.windows.begin(), b.windows.end());
      all.include.insert(all.include.end(), b.include.begin(), b.include.end());
    }
  }
  if (!write_lines(outdir + "/window_disposition.tsv", all.windows, error))
    return false;
  return write_lines(outdir + "/include_windows.tsv", all.include, error);
}

}  // namespace

std::string reason_code(Reason r) {
  switch (r) {
    case Reason::None:
      return "none";
    case Reason::DeclaredInvalid:
      return "declared_invalid";
    case Reason::WholeRoundInvalid:
      return "whole_round_invalid";
    case Reason::TooShort:
      return "window_too_short";
    case Reason::DuplicateReturn:
      return "duplicate_return";
    case Reason::SegmentationPending:
      return "segmentation_pending";
    case Reason::EmptySite:
      return "empty_site";
    case Reason::MissingDeclaredWindow:
      return "missing_declared_window";
    case Reason::ZeroEffort:
      return "zero_effort";
    case Reason::Conflict:
      return "conflicting_duplicate";
    case Reason::SingleWindow:
      return "single_window";
    case Reason::ZeroCountIncluded:
      return "zero_count_included";
  }
  return "unknown";
}

std::string reason_label(Reason r) {
  switch (r) {
    case Reason::None:
      return "";
    case Reason::DeclaredInvalid:
      return "窗口观测无效";
    case Reason::WholeRoundInvalid:
      return "整段无效";
    case Reason::TooShort:
      return "窗口过短而信息不足";
    case Reason::DuplicateReturn:
      return "重复回传";
    case Reason::SegmentationPending:
      return "切分口径待核定";
    case Reason::EmptySite:
      return "空观测点（整季未上报）";
    case Reason::MissingDeclaredWindow:
      return "声明窗口未上报";
    case Reason::ZeroEffort:
      return "网具小时数为零";
    case Reason::Conflict:
      return "同窗重复回传内容冲突";
    case Reason::SingleWindow:
      return "单窗口观测点";
    case Reason::ZeroCountIncluded:
      return "零计数窗口已计入";
  }
  return "";
}

std::string disposition_code(WindowDisposition d) {
  switch (d) {
    case WindowDisposition::Included:
      return "included";
    case WindowDisposition::ExcludedInvalid:
      return "excluded_invalid";
    case WindowDisposition::ExcludedDuplicate:
      return "excluded_duplicate";
    case WindowDisposition::ExcludedMissing:
      return "excluded_missing";
    case WindowDisposition::ExcludedZeroEffort:
      return "excluded_zero_effort";
    case WindowDisposition::ExcludedConflict:
      return "excluded_conflict";
  }
  return "unknown";
}

bool write_outputs(const AnalysisResult& result, const std::string& outdir,
                   std::string& error) {
  std::error_code ec;
  std::filesystem::create_directories(outdir, ec);
  if (ec) {
    error = "cannot create output directory " + outdir + ": " + ec.message();
    return false;
  }

  std::vector<std::string> site_summary;
  site_summary.push_back(
      "site\tstatus\tincluded\tn_rounds\tn_windows_declared\t"
      "n_windows_included\tn_invalid\tn_duplicate\tn_missing\t"
      "n_zero_included\tn_zero_excluded\tn_derived_invalid\t"
      "n_short_included\trecapture_count\trecapture_raw_count\t"
      "count_ci_lower\tcount_ci_upper\tnet_hours\tcpue\tcpue_ci_lower\t"
      "cpue_ci_upper\tcpue_ci_width\tpoisson_width\twidth_ratio\t"
      "dispersion_phi\tdeclared_included_effort\teffort_accounting_rel_error\t"
      "segmented\tchange_points\tconclusion");
  std::vector<std::string> round_summary;
  round_summary.push_back(
      "site\tround\tstatus\tn_windows_declared\tn_windows_included\t"
      "n_invalid\tn_duplicate\tn_missing\tn_zero_included\tn_zero_excluded\t"
      "n_short_included\trecapture_count\tcount_ci_lower\tcount_ci_upper\t"
      "net_hours\tcpue\tcpue_ci_lower\tcpue_ci_upper\tcpue_ci_width\t"
      "poisson_width\twidth_ratio\tdispersion_phi\t"
      "effort_accounting_rel_error\tsegmented\tconclusion");
  std::vector<std::string> segments;
  segments.push_back(
      "site\tround\tsegment\tfirst_window\tlast_window\tn_windows\t"
      "recapture_count\tcount_ci_lower\tcount_ci_upper\tnet_hours\tcpue\t"
      "cpue_ci_lower\tcpue_ci_upper\tcpue_ci_width\tpoisson_width\t"
      "width_ratio\tdispersion_phi\tn_zero_included\t"
      "declared_included_effort\teffort_accounting_rel_error");
  std::vector<std::string> changes;
  changes.push_back(
      "site\tround\tprevious_window\tchange_window\tbasis\tscore\t"
      "before_count\tbefore_effort\tbefore_cpue\tafter_count\tafter_effort\t"
      "after_cpue\tinconsistent\tconclusion");
  std::vector<std::string> include_sites;
  include_sites.push_back(
      "site\tstatus\tscope\tn_rounds\tn_windows\trecapture_count\tcpue\t"
      "cpue_ci_lower\tcpue_ci_upper\tconclusion");
  std::vector<std::string> resample;
  resample.push_back(
      "site\tround\twindow_start\twindow_end\tstart_min\tend_min\t"
      "reason_code\treason_label\tdetail");

  for (const SiteResult& sr : result.sites) {
    std::vector<std::string> r;
    r.push_back(sr.site);
    r.push_back(sr.status);
    r.push_back(sr.included ? "1" : "0");
    r.push_back(std::to_string(sr.n_rounds));
    r.push_back(std::to_string(sr.n_windows_declared));
    r.push_back(std::to_string(sr.n_windows_included));
    r.push_back(std::to_string(sr.n_invalid));
    r.push_back(std::to_string(sr.n_duplicate));
    int missing = 0;
    for (const RoundResult& rr : sr.rounds) missing += rr.n_missing;
    r.push_back(std::to_string(missing));
    r.push_back(std::to_string(sr.n_zero_included));
    r.push_back(std::to_string(sr.n_zero_excluded));
    r.push_back(std::to_string(sr.n_derived_invalid));
    r.push_back(std::to_string(sr.n_short_included));
    r.push_back(sr.stats.ok ? num(sr.stats.count) : "NA");
    r.push_back(sr.stats.ok ? num(sr.stats.count_raw) : "NA");
    r.push_back(sr.stats.ok ? num(sr.stats.count_lo) : "NA");
    r.push_back(sr.stats.ok ? num(sr.stats.count_hi) : "NA");
    r.push_back(sr.stats.ok ? num(sr.stats.effort) : "NA");
    r.push_back(sr.stats.ok ? num(sr.stats.cpue) : "NA");
    r.push_back(sr.stats.ok ? num(sr.stats.cpue_lo) : "NA");
    r.push_back(sr.stats.ok ? num(sr.stats.cpue_hi) : "NA");
    r.push_back(sr.stats.ok ? num(sr.stats.width) : "NA");
    r.push_back(sr.stats.ok ? num(sr.stats.poisson_width) : "NA");
    r.push_back(sr.stats.ok ? num(sr.stats.width_ratio) : "NA");
    r.push_back(sr.stats.ok ? num(sr.stats.phi) : "NA");
    r.push_back(sr.stats.ok ? num(sr.stats.declared_effort) : "NA");
    r.push_back(num(sr.effort_rel_error));
    r.push_back(sr.segmented ? "1" : "0");
    r.push_back(std::to_string(sr.changes.size()));
    r.push_back(sr.conclusion);
    site_summary.push_back(join(r));

    if (sr.included) {
      std::vector<std::string> is;
      is.push_back(sr.site);
      is.push_back(sr.status);
      is.push_back("site");
      is.push_back(std::to_string(sr.n_rounds));
      is.push_back(std::to_string(sr.n_windows_included));
      is.push_back(sr.stats.ok ? num(sr.stats.count) : "NA");
      is.push_back(sr.stats.ok ? num(sr.stats.cpue) : "NA");
      is.push_back(sr.stats.ok ? num(sr.stats.cpue_lo) : "NA");
      is.push_back(sr.stats.ok ? num(sr.stats.cpue_hi) : "NA");
      is.push_back(sr.conclusion);
      include_sites.push_back(join(is));
    } else if (sr.status == "empty_site") {
      std::vector<std::string> rs{sr.site, "", "", "", "", "",
                                  reason_code(Reason::EmptySite),
                                  reason_label(Reason::EmptySite),
                                  "整季没有观测窗口记录"};
      resample.push_back(join(rs));
    }

    for (const RoundResult& rr : sr.rounds) {
      std::vector<std::string> q;
      q.push_back(sr.site);
      q.push_back(std::to_string(rr.round));
      q.push_back(rr.status);
      q.push_back(std::to_string(rr.n_declared));
      q.push_back(std::to_string(round_included(rr)));
      q.push_back(std::to_string(rr.n_invalid));
      q.push_back(std::to_string(rr.n_duplicate));
      q.push_back(std::to_string(rr.n_missing));
      q.push_back(std::to_string(rr.n_zero_included));
      q.push_back(std::to_string(rr.n_zero_excluded));
      q.push_back(std::to_string(rr.n_short_included));
      if (!rr.segmented && rr.overall.ok) {
        q.push_back(num(rr.overall.count));
        q.push_back(num(rr.overall.count_lo));
        q.push_back(num(rr.overall.count_hi));
        q.push_back(num(rr.overall.effort));
        q.push_back(num(rr.overall.cpue));
        q.push_back(num(rr.overall.cpue_lo));
        q.push_back(num(rr.overall.cpue_hi));
        q.push_back(num(rr.overall.width));
        q.push_back(num(rr.overall.poisson_width));
        q.push_back(num(rr.overall.width_ratio));
        q.push_back(num(rr.overall.phi));
        q.push_back(num(rr.overall.effort_rel_error));
      } else {
        for (int i = 0; i < 12; ++i) q.push_back("NA");
      }
      q.push_back(rr.segmented ? "1" : "0");
      if (rr.segmented) {
        q.push_back("切分口径改变，拒绝合并；两侧计数见 site_segment_summary.tsv");
      } else if (rr.all_invalid) {
        q.push_back("整段无效，未计入");
      } else if (rr.overall.ok) {
        q.push_back("已计入");
      } else {
        q.push_back("无有效努力量，未计入");
      }
      round_summary.push_back(join(q));

      if (rr.segmented) {
        for (const SegmentResult& seg : rr.segments) {
          std::vector<std::string> s;
          s.push_back(sr.site);
          s.push_back(std::to_string(rr.round));
          s.push_back(std::to_string(seg.segment));
          s.push_back(std::to_string(seg.first_window));
          s.push_back(std::to_string(seg.last_window));
          s.push_back(std::to_string(seg.stats.ok ? seg.stats.n_windows : 0));
          append_stats(s, seg.stats);
          s.push_back(std::to_string(seg.stats.n_zero));
          s.push_back(seg.stats.ok ? num(seg.stats.declared_effort) : "NA");
          s.push_back(num(seg.stats.effort_rel_error));
          segments.push_back(join(s));
        }
        for (std::size_t i = 0; i + 1 < rr.segments.size(); ++i) {
          const ChangePoint& cp = rr.changes[std::min(i, rr.changes.size() - 1)];
          const SegmentResult& a = rr.segments[i];
          const SegmentResult& b = rr.segments[i + 1];
          std::vector<std::string> c;
          c.push_back(sr.site);
          c.push_back(std::to_string(rr.round));
          c.push_back(std::to_string(cp.prev_window));
          c.push_back(std::to_string(cp.change_window));
          c.push_back(cp.basis);
          c.push_back(numd(cp.score));
          c.push_back(a.stats.ok ? num(a.stats.count) : "NA");
          c.push_back(a.stats.ok ? num(a.stats.effort) : "NA");
          c.push_back(a.stats.ok ? num(a.stats.cpue) : "NA");
          c.push_back(b.stats.ok ? num(b.stats.count) : "NA");
          c.push_back(b.stats.ok ? num(b.stats.effort) : "NA");
          c.push_back(b.stats.ok ? num(b.stats.cpue) : "NA");
          c.push_back("1");
          c.push_back(
              "前后两侧窗口切分口径不一致，禁止跨点合并单位努力量");
          changes.push_back(join(c));
        }
        for (const ChangePoint& cp : rr.changes) {
          double before_end = cp.prev_window;
          double after_start = cp.change_window;
          for (const WindowRec& w : rr.windows) {
            if (w.window == cp.prev_window) before_end = window_end_time(w);
            if (w.window == cp.change_window) after_start = window_start_time(w);
          }
          std::vector<std::string> rr2;
          rr2.push_back(sr.site);
          rr2.push_back(std::to_string(rr.round));
          rr2.push_back(std::to_string(cp.prev_window));
          rr2.push_back(std::to_string(cp.change_window));
          rr2.push_back(numd(before_end));
          rr2.push_back(numd(after_start));
          rr2.push_back(reason_code(Reason::SegmentationPending));
          rr2.push_back(reason_label(Reason::SegmentationPending));
          rr2.push_back("检测到切分方式在窗口 " +
                        std::to_string(cp.prev_window) + " 与 " +
                        std::to_string(cp.change_window) + " 之间改变；两侧需分别核定");
          resample.push_back(join(rr2));
        }
      }

      // Invalid runs, duplicate returns, short windows and missing declared
      // windows are all individually auditable.
      int i = 0;
      while (i < static_cast<int>(rr.windows.size())) {
        const WindowRec& w = rr.windows[static_cast<std::size_t>(i)];
        auto is_invalid = [](const WindowRec& x) {
          return x.disposition == WindowDisposition::ExcludedInvalid ||
                 x.disposition == WindowDisposition::ExcludedZeroEffort ||
                 x.disposition == WindowDisposition::ExcludedConflict;
        };
        if (rr.all_invalid && i == 0) {
          const WindowRec& last = rr.windows.back();
          std::vector<std::string> z;
          z.push_back(sr.site);
          z.push_back(std::to_string(rr.round));
          z.push_back(std::to_string(w.window));
          z.push_back(std::to_string(last.window));
          z.push_back(numd(window_start_time(w)));
          z.push_back(numd(window_end_time(last)));
          z.push_back(reason_code(Reason::WholeRoundInvalid));
          z.push_back(reason_label(Reason::WholeRoundInvalid));
          z.push_back("整轮窗口标记为无效");
          resample.push_back(join(z));
          break;
        }
        if (!is_invalid(w)) {
          ++i;
          continue;
        }
        int j = i + 1;
        while (j < static_cast<int>(rr.windows.size()) &&
               is_invalid(rr.windows[static_cast<std::size_t>(j)])) {
          ++j;
        }
        const WindowRec& last = rr.windows[static_cast<std::size_t>(j - 1)];
        Reason reason = w.reason;
        if (reason == Reason::DeclaredInvalid && rr.all_invalid) {
          reason = Reason::WholeRoundInvalid;
        }
        std::vector<std::string> z;
        z.push_back(sr.site);
        z.push_back(std::to_string(rr.round));
        z.push_back(std::to_string(w.window));
        z.push_back(std::to_string(last.window));
        z.push_back(numd(window_start_time(w)));
        z.push_back(numd(window_end_time(last)));
        z.push_back(reason_code(reason));
        z.push_back(reason_label(reason));
        z.push_back("逐窗处置见 window_disposition.tsv");
        resample.push_back(join(z));
        i = j;
      }

      for (const WindowRec& w : rr.windows) {
        if (w.included() && w.short_window && !rr.segmented) {
          std::vector<std::string> z;
          z.push_back(sr.site);
          z.push_back(std::to_string(rr.round));
          z.push_back(std::to_string(w.window));
          z.push_back(std::to_string(w.window));
          z.push_back(numd(window_start_time(w)));
          z.push_back(numd(window_end_time(w)));
          z.push_back(reason_code(Reason::TooShort));
          z.push_back(reason_label(Reason::TooShort));
          z.push_back("窗口已按声明努力量计入，但建议下一季补采");
          resample.push_back(join(z));
        }
        if (w.disposition == WindowDisposition::ExcludedMissing) {
          std::vector<std::string> z;
          z.push_back(sr.site);
          z.push_back(std::to_string(rr.round));
          z.push_back(std::to_string(w.window));
          z.push_back(std::to_string(w.window));
          z.push_back(numd(window_start_time(w)));
          z.push_back(numd(window_end_time(w)));
          z.push_back(reason_code(Reason::MissingDeclaredWindow));
          z.push_back(reason_label(Reason::MissingDeclaredWindow));
          z.push_back("声明窗口在台账中无观测行");
          resample.push_back(join(z));
        }
      }
      for (const WindowRec& w : rr.extra_rows) {
        std::vector<std::string> z;
        z.push_back(sr.site);
        z.push_back(std::to_string(rr.round));
        z.push_back(std::to_string(w.window));
        z.push_back(std::to_string(w.window));
        z.push_back(numd(window_start_time(w)));
        z.push_back(numd(window_end_time(w)));
        z.push_back(reason_code(Reason::DuplicateReturn));
        z.push_back(reason_label(Reason::DuplicateReturn));
        z.push_back("重复回传行已剔除，不计入努力量");
        resample.push_back(join(z));
      }
      for (const WindowRec& w : rr.windows) {
        if (w.disposition != WindowDisposition::ExcludedDuplicate) continue;
        std::vector<std::string> z;
        z.push_back(sr.site);
        z.push_back(std::to_string(rr.round));
        z.push_back(std::to_string(w.window));
        z.push_back(std::to_string(w.window));
        z.push_back(numd(window_start_time(w)));
        z.push_back(numd(window_end_time(w)));
        z.push_back(reason_code(Reason::DuplicateReturn));
        z.push_back(reason_label(Reason::DuplicateReturn));
        z.push_back("重复回传行已剔除，不计入努力量");
        resample.push_back(join(z));
      }
      if (rr.n_declared > 0 &&
          rr.all_invalid) {
        // Already emitted as one contiguous whole-round row above.
      }

    }
  }

  {
    std::set<std::string> resample_sites;
    for (std::size_t i = 1; i < resample.size(); ++i) {
      const std::size_t tab = resample[i].find('\t');
      resample_sites.insert(resample[i].substr(0, tab));
    }
    for (const SiteResult& sr : result.sites) {
      if (sr.included || resample_sites.count(sr.site)) continue;
      std::vector<std::string> z{sr.site,
                                 "",
                                 "",
                                 "",
                                 "",
                                 "",
                                 "no_valid_windows",
                                 "无可用有效窗口",
                                 sr.conclusion};
      resample.push_back(join(z));
    }
  }

  std::sort(resample.begin() + 1, resample.end());

  if (!write_lines(outdir + "/site_summary.tsv", site_summary, error))
    return false;
  if (!write_lines(outdir + "/site_round_summary.tsv", round_summary, error))
    return false;
  if (!write_lines(outdir + "/site_segment_summary.tsv", segments, error))
    return false;
  if (!write_lines(outdir + "/change_points.tsv", changes, error)) return false;
  if (!write_lines(outdir + "/include_sites.tsv", include_sites, error))
    return false;
  if (!write_lines(outdir + "/resample_list.tsv", resample, error))
    return false;
  if (!write_window_tables(result, outdir, error)) return false;

  long long included_sites = 0;
  long long empty_sites = 0;
  long long all_invalid_sites = 0;
  long long segmented_sites = 0;
  for (const SiteResult& s : result.sites) {
    if (s.included) ++included_sites;
    if (s.status == "empty_site") ++empty_sites;
    if (s.status == "all_windows_invalid") ++all_invalid_sites;
    if (s.segmented) ++segmented_sites;
  }
  std::ostringstream j;
  j << "{\n";
  j << "  \"schema\": \"birdsum.v1\",\n";
  j << "  \"input_rows\": " << result.n_rows << ",\n";
  j << "  \"unique_windows\": " << result.n_unique_windows << ",\n";
  j << "  \"sites\": " << result.sites.size() << ",\n";
  j << "  \"included_sites\": " << included_sites << ",\n";
  j << "  \"empty_sites\": " << empty_sites << ",\n";
  j << "  \"all_invalid_sites\": " << all_invalid_sites << ",\n";
  j << "  \"segmented_sites\": " << segmented_sites << ",\n";
  j << "  \"change_points\": " << result.all_changes.size() << ",\n";
  j << "  \"config\": {";
  j << "\"min_duration_min\": " << result.cfg.min_duration_min << ", ";
  j << "\"dispersion\": \""
    << (result.cfg.dispersion == DispersionMode::Auto ? "auto" : "poisson")
    << "\", ";
  j << "\"max_phi\": " << result.cfg.max_phi << ", ";
  j << "\"rebin_minutes\": " << result.cfg.rebin_minutes << ", ";
  j << "\"max_width_ratio\": " << result.cfg.max_width_ratio << "},\n";
  j << "  \"outputs\": {\"site_summary\": \"site_summary.tsv\", "
       "\"site_round_summary\": \"site_round_summary.tsv\", "
       "\"site_segment_summary\": \"site_segment_summary.tsv\", "
       "\"change_points\": \"change_points.tsv\", "
       "\"window_disposition\": \"window_disposition.tsv\", "
       "\"include_sites\": \"include_sites.tsv\", "
       "\"include_windows\": \"include_windows.tsv\", "
       "\"resample_list\": \"resample_list.tsv\"}\n";
  j << "}\n";
  return write_lines(outdir + "/summary.json", {j.str()}, error);
}

bool query_site(const std::string& outdir, const std::string& site,
                const std::string& round_text, bool json, std::string& out,
                std::string& error) {
  auto site_rows = read_tsv(outdir + "/site_summary.tsv", error);
  if (!error.empty()) return false;
  auto round_rows = read_tsv(outdir + "/site_round_summary.tsv", error);
  if (!error.empty()) return false;
  auto segment_rows = read_tsv(outdir + "/site_segment_summary.tsv", error);
  if (!error.empty()) return false;
  auto change_rows = read_tsv(outdir + "/change_points.tsv", error);
  if (!error.empty()) return false;
  auto window_rows = read_tsv(outdir + "/window_disposition.tsv", error);
  if (!error.empty()) return false;
  if (site_rows.empty() || round_rows.empty()) {
    error = "output directory does not contain birdsum summaries";
    return false;
  }
  const auto si = header_index(site_rows[0]);
  const auto ri = header_index(round_rows[0]);
  const auto sgi = segment_rows.empty() ? std::map<std::string, int>()
                                        : header_index(segment_rows[0]);
  const auto ci = change_rows.empty() ? std::map<std::string, int>()
                                      : header_index(change_rows[0]);
  const auto wi = window_rows.empty() ? std::map<std::string, int>()
                                      : header_index(window_rows[0]);

  std::vector<std::vector<std::string>> site_sel, round_sel, seg_sel, chg_sel,
      win_sel;
  for (std::size_t i = 1; i < site_rows.size(); ++i) {
    if (get(site_rows[i], si, "site") == site) site_sel.push_back(site_rows[i]);
  }
  for (std::size_t i = 1; i < round_rows.size(); ++i) {
    if (get(round_rows[i], ri, "site") != site) continue;
    if (!round_text.empty() && get(round_rows[i], ri, "round") != round_text)
      continue;
    round_sel.push_back(round_rows[i]);
  }
  for (std::size_t i = 1; i < segment_rows.size(); ++i) {
    if (get(segment_rows[i], sgi, "site") != site) continue;
    if (!round_text.empty() && get(segment_rows[i], sgi, "round") != round_text)
      continue;
    seg_sel.push_back(segment_rows[i]);
  }
  for (std::size_t i = 1; i < change_rows.size(); ++i) {
    if (get(change_rows[i], ci, "site") != site) continue;
    if (!round_text.empty() && get(change_rows[i], ci, "round") != round_text)
      continue;
    chg_sel.push_back(change_rows[i]);
  }
  for (std::size_t i = 1; i < window_rows.size(); ++i) {
    if (get(window_rows[i], wi, "site") != site) continue;
    if (!round_text.empty() && get(window_rows[i], wi, "round") != round_text)
      continue;
    win_sel.push_back(window_rows[i]);
  }
  if (site_sel.empty() && round_sel.empty() && win_sel.empty()) {
    error = "unknown site: " + site;
    return false;
  }

  std::ostringstream os;
  if (!json) {
    auto emit = [&](const std::vector<std::string>& header,
                    const std::vector<std::vector<std::string>>& rows) {
      os << join(header) << '\n';
      for (const auto& r : rows) os << join(r) << '\n';
    };
    if (!round_text.empty()) {
      emit(window_rows[0], win_sel);
    } else {
      emit(site_rows[0], site_sel);
      os << '\n';
      emit(round_rows[0], round_sel);
      if (!seg_sel.empty()) {
        os << '\n';
        emit(segment_rows[0], seg_sel);
      }
      if (!chg_sel.empty()) {
        os << '\n';
        emit(change_rows[0], chg_sel);
      }
    }
    out = os.str();
    return true;
  }

  auto row_json = [&](const std::vector<std::string>& header,
                      const std::vector<std::string>& r) {
    std::ostringstream o;
    o << "{";
    for (std::size_t i = 0; i < header.size(); ++i) {
      if (i) o << ",";
      o << "\"" << json_escape(header[i]) << "\":\""
        << json_escape(i < r.size() ? r[i] : std::string()) << "\"";
    }
    o << "}";
    return o.str();
  };
  auto arr_json = [&](const std::vector<std::string>& header,
                      const std::vector<std::vector<std::string>>& rows) {
    std::ostringstream o;
    o << "[";
    for (std::size_t i = 0; i < rows.size(); ++i) {
      if (i) o << ",";
      o << row_json(header, rows[i]);
    }
    o << "]";
    return o.str();
  };
  if (!round_text.empty()) {
    os << "{\"site\":\"" << json_escape(site) << "\",\"round\":\""
       << json_escape(round_text) << "\",\"windows\":"
       << arr_json(window_rows[0], win_sel) << "}\n";
  } else {
    os << "{\"site\":\"" << json_escape(site) << "\",\"summary\":"
       << arr_json(site_rows[0], site_sel) << ",\"rounds\":"
       << arr_json(round_rows[0], round_sel) << ",\"segments\":"
       << arr_json(segment_rows.empty() ? std::vector<std::string>()
                                        : segment_rows[0],
                   seg_sel)
       << ",\"changes\":"
       << arr_json(change_rows.empty() ? std::vector<std::string>()
                                       : change_rows[0],
                   chg_sel)
       << "}\n";
  }
  out = os.str();
  return true;
}

}  // namespace birdsum
