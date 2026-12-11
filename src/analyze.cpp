#include "birdsum/core.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <iostream>
#include <map>
#include <numeric>
#include <set>
#include <thread>
#include <tuple>
#include <unordered_map>
#include <unordered_set>

namespace birdsum {
namespace {

int worker_count(std::size_t jobs, int requested) {
  int n = requested > 0
              ? requested
              : static_cast<int>(std::thread::hardware_concurrency());
  if (n <= 1) return 1;
  n = std::min(n, 24);
  if (jobs < 800) return 1;
  return std::min<int>(n, static_cast<int>(jobs));
}

template <typename F>
void parallel_for(std::size_t jobs, int requested, F&& fn) {
  const int nt = worker_count(jobs, requested);
  if (nt <= 1) {
    for (std::size_t i = 0; i < jobs; ++i) fn(i);
    return;
  }
  std::vector<std::thread> threads;
  const std::size_t chunk = (jobs + static_cast<std::size_t>(nt) - 1) / nt;
  for (int t = 0; t < nt; ++t) {
    const std::size_t begin = static_cast<std::size_t>(t) * chunk;
    const std::size_t end = std::min(jobs, begin + chunk);
    if (begin >= end) break;
    threads.emplace_back([&, begin, end]() {
      for (std::size_t i = begin; i < end; ++i) fn(i);
    });
  }
  for (std::thread& th : threads) th.join();
}

struct Key {
  std::string site;
  int round = 0;
  int window = 0;
  bool operator<(const Key& o) const {
    return std::tie(site, round, window) < std::tie(o.site, o.round, o.window);
  }
};

double median(std::vector<double> v) {
  if (v.empty()) return 0.0;
  const std::size_t n = v.size();
  std::nth_element(v.begin(), v.begin() + static_cast<long>(n / 2), v.end());
  const double hi = v[n / 2];
  if (n % 2 == 1) return hi;
  std::nth_element(v.begin(), v.begin() + static_cast<long>(n / 2 - 1), v.end());
  return 0.5 * (hi + v[n / 2 - 1]);
}

double median_log_duration(const std::vector<WindowRec>& ws, int lo, int hi) {
  std::vector<double> v;
  v.reserve(static_cast<std::size_t>(std::max(0, hi - lo)));
  for (int i = lo; i < hi; ++i) {
    const double d = ws[static_cast<std::size_t>(i)].duration_min;
    if (d > 0.0) v.push_back(std::log2(d));
  }
  return v.empty() ? 0.0 : median(std::move(v));
}

struct Cut {
  int pos = -1;
  double score = 0.0;
  std::string basis;
};

bool looks_alternating(const std::vector<WindowRec>& ws, int lo, int hi) {
  if (hi - lo < 8) return false;
  const double mid = median_log_duration(ws, lo, hi);
  int runs = 0;
  int prev = 0;
  for (int i = lo; i < hi; ++i) {
    const double d = ws[static_cast<std::size_t>(i)].duration_min;
    if (!(d > 0.0)) continue;
    const int side = std::log2(d) >= mid ? 1 : -1;
    if (side != prev) {
      ++runs;
      prev = side;
    }
  }
  return runs > std::max(10, (hi - lo) / 3);
}

Cut best_duration_cut(const std::vector<WindowRec>& ws, int lo, int hi,
                      const Config& cfg) {
  Cut best;
  const int n = hi - lo;
  const int min_seg = std::max(3, cfg.change_min_seg);
  if (n < 2 * min_seg || looks_alternating(ws, lo, hi)) return best;
  const int block = std::max(4, std::min(16, n / 8));
  double best_score = 0.0;
  for (int k = lo + min_seg; k <= hi - min_seg; ++k) {
    const int l0 = std::max(lo, k - block);
    const int r1 = std::min(hi, k + block);
    std::vector<double> lv, rv;
    for (int i = l0; i < k; ++i) {
      const double d = ws[static_cast<std::size_t>(i)].duration_min;
      if (d > 0.0) lv.push_back(std::log2(d));
    }
    for (int i = k; i < r1; ++i) {
      const double d = ws[static_cast<std::size_t>(i)].duration_min;
      if (d > 0.0) rv.push_back(std::log2(d));
    }
    if (lv.size() < 3 || rv.size() < 3) continue;
    const double ml = median(lv);
    const double mr = median(rv);
    const double diff = std::fabs(mr - ml);
    if (diff < cfg.change_min_log2_diff) continue;
    const double lm = std::accumulate(lv.begin(), lv.end(), 0.0) / lv.size();
    const double rm = std::accumulate(rv.begin(), rv.end(), 0.0) / rv.size();
    double lvar = 0.0, rvar = 0.0;
    for (double x : lv) lvar += (x - lm) * (x - lm);
    for (double x : rv) rvar += (x - rm) * (x - rm);
    lvar /= std::max<std::size_t>(1, lv.size() - 1);
    rvar /= std::max<std::size_t>(1, rv.size() - 1);
    const double se = std::sqrt(lvar / lv.size() + rvar / rv.size());
    const double t = se > 0.0 ? std::fabs(rm - lm) / se : 1.0e9;
    if (t < cfg.change_min_t) continue;
    const double score = t * diff;
    if (score > best_score) {
      best_score = score;
      best.pos = k;
      best.score = score;
      best.basis = "duration_regime";
    }
  }
  if (best.pos < 0) return best;

  int refined = best.pos;
  double refined_score = best.score;
  for (int k = std::max(lo + min_seg, best.pos - block);
       k <= std::min(hi - min_seg, best.pos + block); ++k) {
    const double ml = median_log_duration(ws, lo, k);
    const double mr = median_log_duration(ws, k, hi);
    const double diff = std::fabs(mr - ml);
    if (diff >= cfg.change_min_log2_diff) {
      const double score = diff * std::min(k - lo, hi - k);
      if (score > refined_score) {
        refined_score = score;
        refined = k;
      }
    }
  }
  const double ml = median_log_duration(ws, lo, refined);
  const double mr = median_log_duration(ws, refined, hi);
  if (std::fabs(mr - ml) < cfg.change_min_log2_diff * 0.8) return Cut();
  const double mid = 0.5 * (ml + mr);
  int left_ok = 0, left_n = 0, right_ok = 0, right_n = 0;
  for (int i = lo; i < refined; ++i) {
    const double d = ws[static_cast<std::size_t>(i)].duration_min;
    if (!(d > 0.0)) continue;
    ++left_n;
    if (std::log2(d) >= mid) ++left_ok;
  }
  for (int i = refined; i < hi; ++i) {
    const double d = ws[static_cast<std::size_t>(i)].duration_min;
    if (!(d > 0.0)) continue;
    ++right_n;
    if (std::log2(d) <= mid) ++right_ok;
  }
  if (left_n == 0 || right_n == 0 ||
      static_cast<double>(left_ok) / left_n < 0.7 ||
      static_cast<double>(right_ok) / right_n < 0.7) {
    return Cut();
  }
  best.pos = refined;
  best.score = refined_score;
  best.basis = "duration_regime";
  return best;
}

void collect_duration_cuts(const std::vector<WindowRec>& ws, int lo, int hi,
                           const Config& cfg, std::vector<Cut>& cuts,
                           int depth) {
  if (depth > 4 || hi - lo < 2 * std::max(3, cfg.change_min_seg)) return;
  Cut c = best_duration_cut(ws, lo, hi, cfg);
  if (c.pos < 0) return;
  cuts.push_back(c);
  collect_duration_cuts(ws, lo, c.pos, cfg, cuts, depth + 1);
  collect_duration_cuts(ws, c.pos, hi, cfg, cuts, depth + 1);
}

std::vector<Cut> detect_cuts(const std::vector<WindowRec>& ws,
                             const Config& cfg) {
  std::vector<Cut> cuts;
  if (ws.size() < 4) return cuts;

  std::set<std::string> distinct;
  for (const WindowRec& w : ws) {
    if (!w.definition.empty()) distinct.insert(w.definition);
  }
  if (!distinct.empty() && distinct.size() <= 8) {
    std::vector<std::pair<int, std::string>> runs;
    int i = 0;
    while (i < static_cast<int>(ws.size())) {
      int j = i + 1;
      const std::string& d = ws[static_cast<std::size_t>(i)].definition;
      while (j < static_cast<int>(ws.size()) &&
             ws[static_cast<std::size_t>(j)].definition == d) {
        ++j;
      }
      runs.emplace_back(i, d);
      i = j;
    }
    const int min_seg = std::max(3, std::min(6, cfg.change_min_seg));
    for (std::size_t r = 0; r + 1 < runs.size(); ++r) {
      const int first_len = runs[r + 1].first - runs[r].first;
      const int second_len =
          (r + 2 < runs.size() ? runs[r + 2].first
                               : static_cast<int>(ws.size())) -
          runs[r + 1].first;
      if (first_len >= min_seg && second_len >= min_seg &&
          runs[r].second != runs[r + 1].second) {
        Cut c;
        c.pos = runs[r + 1].first;
        c.score = 1.0e6;
        c.basis = "definition_id";
        cuts.push_back(c);
      }
    }
  }

  std::vector<Cut> inferred;
  collect_duration_cuts(ws, 0, static_cast<int>(ws.size()), cfg, inferred, 0);
  for (const Cut& c : inferred) {
    bool close = false;
    for (const Cut& m : cuts) {
      if (std::abs(m.pos - c.pos) <= 2) {
        close = true;
        break;
      }
    }
    if (!close) cuts.push_back(c);
  }
  std::sort(cuts.begin(), cuts.end(),
            [](const Cut& a, const Cut& b) { return a.pos < b.pos; });
  std::vector<Cut> out;
  for (const Cut& c : cuts) {
    if (!out.empty() && std::abs(out.back().pos - c.pos) <= 2) {
      if (c.score > out.back().score) out.back() = c;
    } else {
      out.push_back(c);
    }
  }
  return out;
}

bool same_obs(const RawRow& a, const RawRow& b) {
  const double eps = 1e-9;
  return std::fabs(a.count - b.count) <= eps &&
         std::fabs(a.net_hours - b.net_hours) <= eps &&
         std::fabs(a.declared_net_hours - b.declared_net_hours) <= eps &&
         std::fabs(a.declared_start - b.declared_start) <= eps &&
         std::fabs(a.declared_end - b.declared_end) <= eps;
}

bool material_conflict(const std::vector<const RawRow*>& obs) {
  const RawRow* base = nullptr;
  for (const RawRow* r : obs) {
    if (!r->duplicate && r->valid) {
      base = r;
      break;
    }
  }
  if (!base) return false;
  for (const RawRow* r : obs) {
    if (r == base || r->duplicate || !r->valid) continue;
    if (!same_obs(*base, *r)) return true;
  }
  return false;
}

struct BuiltWindow {
  WindowRec rec;
  std::vector<WindowRec> extras;
  int derived_invalid = 0;
};

Stats compute_stats_adaptive(const std::vector<WindowRec>& windows,
                             const std::vector<int>& positions,
                             const Config& cfg) {
  if (cfg.rebin_minutes <= 0 || positions.size() < 2) {
    return compute_stats(windows, positions, cfg);
  }
  std::vector<WindowRec> bins;
  bins.reserve(positions.size());
  long double bin_count = 0.0L;
  long double bin_effort = 0.0L;
  double bin_duration = 0.0;
  int first_window = 0;
  int last_window = 0;
  double start = 0.0, end = 0.0;
  std::string definition;
  auto flush = [&]() {
    if (bin_duration <= 0.0 && bin_count == 0.0L) return;
    WindowRec b;
    b.site = windows[static_cast<std::size_t>(positions.front())].site;
    b.round = windows[static_cast<std::size_t>(positions.front())].round;
    b.window = first_window;
    b.observed_start = start;
    b.observed_end = end;
    b.declared_start = start;
    b.declared_end = end;
    b.duration_min = bin_duration;
    b.net_hours = static_cast<double>(bin_effort);
    b.has_declaration = true;
    b.weight = 1.0;
    b.count = static_cast<double>(bin_count);
    b.present = true;
    b.disposition = WindowDisposition::Included;
    b.definition = definition;
    bins.push_back(std::move(b));
    bin_count = 0.0L;
    bin_effort = 0.0L;
    bin_duration = 0.0;
  };
  bool have = false;
  for (int pos : positions) {
    const WindowRec& w = windows[static_cast<std::size_t>(pos)];
    if (!w.included()) continue;
    if (!have) {
      have = true;
      first_window = w.window;
      start = w.observed_start;
      definition = w.definition;
    }
    last_window = w.window;
    end = w.observed_end;
    bin_count += static_cast<long double>(w.weight) * w.count;
    bin_effort += static_cast<long double>(w.weight) * w.net_hours;
    bin_duration += w.duration_min;
    if (bin_duration >= static_cast<double>(cfg.rebin_minutes)) {
      flush();
      have = false;
    }
  }
  if (have) flush();
  if (bins.empty()) return compute_stats(windows, positions, cfg);
  std::vector<int> bpos(bins.size());
  for (int i = 0; i < static_cast<int>(bins.size()); ++i) bpos[i] = i;
  return compute_stats(bins, bpos, cfg);
}

BuiltWindow build_window(const std::string& site, int round,
                         const std::vector<const RawRow*>& obs,
                         const std::vector<const RawRow*>& defs,
                         const Config& cfg) {
  BuiltWindow out;
  WindowRec& w = out.rec;
  w.site = site;
  w.round = round;

  const RawRow* canonical = nullptr;
  for (const RawRow* r : obs) {
    if (!r->duplicate && r->valid) {
      canonical = r;
      break;
    }
  }
  if (!canonical) {
    for (const RawRow* r : obs) {
      if (!r->duplicate) {
        canonical = r;
        break;
      }
    }
  }
  if (!canonical && !obs.empty()) canonical = obs.front();

  const RawRow* decl = defs.empty() ? nullptr : defs.front();
  if (!decl) {
    for (const RawRow* r : obs) {
      if (r->has_declaration) {
        decl = r;
        break;
      }
    }
  }

  if (canonical) {
    w.window = canonical->window;
    w.observed_start = canonical->start;
    w.observed_end = canonical->end;
    w.count = canonical->count;
    w.weight = canonical->weight;
    w.declared_valid = canonical->valid;
    w.duplicate = canonical->duplicate;
    w.present = true;
    w.source_line = canonical->source_line;
    w.definition = canonical->definition;
  } else if (decl) {
    w.window = decl->window;
    w.observed_start = decl->start;
    w.observed_end = decl->end;
    w.count = 0.0;
    w.weight = 1.0;
    w.declared_valid = true;
    w.present = false;
    w.source_line = decl->source_line;
  } else {
    return out;
  }

  if (decl) {
    w.has_declaration = true;
    w.declared_start = decl->declared_start;
    w.declared_end = decl->declared_end;
    w.net_hours = decl->declared_net_hours;
    if (!decl->definition.empty()) w.definition = decl->definition;
  } else if (canonical && canonical->has_declaration) {
    w.has_declaration = true;
    w.declared_start = canonical->declared_start;
    w.declared_end = canonical->declared_end;
    w.net_hours = canonical->declared_net_hours;
  } else {
    w.has_declaration = false;
    w.declared_start = w.observed_start;
    w.declared_end = w.observed_end;
    w.net_hours = canonical ? canonical->net_hours : 0.0;
  }
  if (!std::isfinite(w.declared_start)) w.declared_start = w.observed_start;
  if (!std::isfinite(w.declared_end)) w.declared_end = w.observed_end;
  w.duration_min = w.declared_end - w.declared_start;
  if (!(w.duration_min > 0.0)) w.duration_min = w.observed_end - w.observed_start;
  w.short_window =
      w.duration_min > 0.0 && w.duration_min < cfg.min_duration_min;

  const bool conflict = material_conflict(obs);
  if (!w.present) {
    w.disposition = WindowDisposition::ExcludedMissing;
    w.reason = Reason::MissingDeclaredWindow;
  } else if (canonical && canonical->duplicate && obs.size() == 1) {
    w.disposition = WindowDisposition::ExcludedDuplicate;
    w.reason = Reason::DuplicateReturn;
  } else if (conflict) {
    w.disposition = WindowDisposition::ExcludedConflict;
    w.reason = Reason::Conflict;
    out.derived_invalid = 1;
  } else if (!w.declared_valid) {
    w.disposition = WindowDisposition::ExcludedInvalid;
    w.reason = Reason::DeclaredInvalid;
  } else if (!(w.net_hours > 0.0) || !std::isfinite(w.net_hours)) {
    w.disposition = WindowDisposition::ExcludedZeroEffort;
    w.reason = Reason::ZeroEffort;
    out.derived_invalid = 1;
  } else {
    w.disposition = WindowDisposition::Included;
    w.reason = w.short_window ? Reason::TooShort : Reason::None;
  }

  for (const RawRow* r : obs) {
    if (r == canonical) continue;
    WindowRec e;
    e.site = site;
    e.round = round;
    e.window = r->window;
    e.observed_start = r->start;
    e.observed_end = r->end;
    e.declared_start = r->declared_start;
    e.declared_end = r->declared_end;
    e.net_hours = r->has_declaration ? r->declared_net_hours : r->net_hours;
    e.weight = r->weight;
    e.count = r->count;
    e.declared_valid = r->valid;
    e.duplicate = true;
    e.present = true;
    e.has_declaration = r->has_declaration;
    e.definition = r->definition;
    e.disposition = WindowDisposition::ExcludedDuplicate;
    e.reason = Reason::DuplicateReturn;
    e.source_line = r->source_line;
    e.duration_min = e.declared_end - e.declared_start;
    if (!(e.duration_min > 0.0)) e.duration_min = e.observed_end - e.observed_start;
    out.extras.push_back(std::move(e));
  }
  return out;
}

RoundResult reduce_round(const std::string& site, int round,
                         std::vector<BuiltWindow> built, const Config& cfg) {
  RoundResult rr;
  rr.site = site;
  rr.round = round;
  for (BuiltWindow& b : built) {
    rr.windows.push_back(std::move(b.rec));
    rr.n_derived_invalid += b.derived_invalid;
    rr.extra_rows.insert(rr.extra_rows.end(),
                         std::make_move_iterator(b.extras.begin()),
                         std::make_move_iterator(b.extras.end()));
  }
  std::sort(rr.windows.begin(), rr.windows.end(),
            [](const WindowRec& a, const WindowRec& b) {
              if (a.window != b.window) return a.window < b.window;
              return a.declared_start < b.declared_start;
            });
  std::sort(rr.extra_rows.begin(), rr.extra_rows.end(),
            [](const WindowRec& a, const WindowRec& b) {
              if (a.window != b.window) return a.window < b.window;
              return a.source_line < b.source_line;
            });
  rr.n_declared = static_cast<int>(rr.windows.size());
  rr.n_duplicate = static_cast<int>(rr.extra_rows.size());
  int present = 0;
  int included = 0;
  int invalid = 0;
  for (const WindowRec& w : rr.windows) {
    if (w.present) ++present;
    switch (w.disposition) {
      case WindowDisposition::ExcludedInvalid:
        ++invalid;
        ++rr.n_invalid;
        break;
      case WindowDisposition::ExcludedMissing:
        ++rr.n_missing;
        break;
      case WindowDisposition::ExcludedDuplicate:
        ++rr.n_duplicate;
        break;
      default:
        break;
    }
    if (w.included()) {
      ++included;
      if (w.short_window) ++rr.n_short_included;
      if (w.zero_count()) ++rr.n_zero_included;
    } else if (w.present && w.zero_count()) {
      ++rr.n_zero_excluded;
    }
  }
  rr.all_invalid = present > 0 && included == 0 && invalid == present;
  rr.empty = rr.windows.empty() && rr.extra_rows.empty();

  if (!rr.empty && included > 0) {
    std::vector<Cut> cuts = detect_cuts(rr.windows, cfg);
    rr.segmented = !cuts.empty();
    if (rr.segmented) {
      for (const Cut& c : cuts) {
        ChangePoint cp;
        cp.site = site;
        cp.round = round;
        cp.prev_window = rr.windows[static_cast<std::size_t>(c.pos - 1)].window;
        cp.change_window = rr.windows[static_cast<std::size_t>(c.pos)].window;
        cp.basis = c.basis;
        cp.score = c.score;
        cp.inconsistent = true;
        rr.changes.push_back(cp);
      }
    }
    std::vector<int> boundaries;
    boundaries.push_back(0);
    for (const Cut& c : cuts) boundaries.push_back(c.pos);
    boundaries.push_back(static_cast<int>(rr.windows.size()));
    for (std::size_t s = 0; s + 1 < boundaries.size(); ++s) {
      SegmentResult seg;
      seg.segment = static_cast<int>(s + 1);
      seg.first_window =
          rr.windows[static_cast<std::size_t>(boundaries[s])].window;
      seg.last_window =
          rr.windows[static_cast<std::size_t>(boundaries[s + 1] - 1)].window;
      std::vector<int> pos;
      for (int i = boundaries[s]; i < boundaries[s + 1]; ++i) {
        if (rr.windows[static_cast<std::size_t>(i)].included()) {
          pos.push_back(i);
          rr.windows[static_cast<std::size_t>(i)].segment = seg.segment;
        }
      }
      if (!pos.empty()) seg.stats = compute_stats_adaptive(rr.windows, pos, cfg);
      rr.segments.push_back(std::move(seg));
    }
    if (rr.segmented) {
      for (WindowRec& w : rr.windows) {
        if (w.included()) w.reason = Reason::SegmentationPending;
      }
    } else if (!rr.segments.empty()) {
      rr.overall = rr.segments.front().stats;
    }
  }

  if (rr.all_invalid) {
    rr.status = "all_invalid";
  } else if (rr.empty) {
    rr.status = "empty";
  } else if (rr.segmented) {
    rr.status = "segmented";
  } else if (rr.overall.ok) {
    rr.status = "included";
  } else {
    rr.status = "no_valid_effort";
  }
  return rr;
}

}  // namespace

AnalysisResult analyze_legacy(const Corpus& corpus) {
  AnalysisResult result;
  result.cfg = corpus.cfg;
  result.n_rows = static_cast<long long>(corpus.rows.size());

  std::map<Key, std::vector<const RawRow*>> obs_groups;
  std::map<Key, std::vector<const RawRow*>> def_groups;
  std::set<std::string> sites;
  for (const std::string& s : corpus.roster) sites.insert(s);
  for (const RawRow& r : corpus.rows) {
    sites.insert(r.site);
    Key k{r.site, r.round, r.window};
    if (r.definition_only) {
      def_groups[k].push_back(&r);
    } else {
      obs_groups[k].push_back(&r);
    }
  }

  std::set<Key> all_keys;
  for (const auto& kv : obs_groups) all_keys.insert(kv.first);
  for (const auto& kv : def_groups) all_keys.insert(kv.first);
  result.n_unique_windows = static_cast<long long>(all_keys.size());

  std::map<std::pair<std::string, int>, std::vector<BuiltWindow>> round_groups;
  for (const Key& k : all_keys) {
    auto oit = obs_groups.find(k);
    auto dit = def_groups.find(k);
    static const std::vector<const RawRow*> kEmpty;
    BuiltWindow bw = build_window(
        k.site, k.round, oit == obs_groups.end() ? kEmpty : oit->second,
        dit == def_groups.end() ? kEmpty : dit->second, corpus.cfg);
    round_groups[{k.site, k.round}].push_back(std::move(bw));
  }

  std::vector<std::pair<std::pair<std::string, int>,
                        std::vector<BuiltWindow>>>
      jobs;
  jobs.reserve(round_groups.size());
  for (auto& kv : round_groups) {
    jobs.emplace_back(kv.first, std::move(kv.second));
  }
  std::vector<RoundResult> reduced(jobs.size());
  const int nt = worker_count(jobs.size(), corpus.cfg.threads);
  if (nt <= 1) {
    for (std::size_t i = 0; i < jobs.size(); ++i) {
      reduced[i] = reduce_round(jobs[i].first.first, jobs[i].first.second,
                                std::move(jobs[i].second), corpus.cfg);
    }
  } else {
    std::vector<std::thread> threads;
    const std::size_t chunk = (jobs.size() + nt - 1) / nt;
    for (int t = 0; t < nt; ++t) {
      const std::size_t begin = static_cast<std::size_t>(t) * chunk;
      const std::size_t end = std::min(jobs.size(), begin + chunk);
      if (begin >= end) break;
      threads.emplace_back([&, begin, end]() {
        for (std::size_t i = begin; i < end; ++i) {
          reduced[i] = reduce_round(jobs[i].first.first, jobs[i].first.second,
                                    std::move(jobs[i].second), corpus.cfg);
        }
      });
    }
    for (std::thread& th : threads) th.join();
  }
  std::map<std::pair<std::string, int>, RoundResult> rounds;
  for (std::size_t i = 0; i < jobs.size(); ++i) {
    rounds.emplace(jobs[i].first, std::move(reduced[i]));
  }

  for (const std::string& site : sites) {
    SiteResult sr;
    sr.site = site;
    for (auto& kv : rounds) {
      if (kv.first.first != site) continue;
      sr.rounds.push_back(kv.second);
    }
    std::sort(sr.rounds.begin(), sr.rounds.end(),
              [](const RoundResult& a, const RoundResult& b) {
                return a.round < b.round;
              });
    sr.n_rounds = static_cast<int>(sr.rounds.size());

    long double total_count = 0.0L, total_effort = 0.0L;
    long double total_declared = 0.0L, total_raw = 0.0L;
    long double phi_weighted = 0.0L, phi_weight = 0.0L;
    long double all_effort = 0.0L, all_declared = 0.0L;
    int included_all = 0;
    int invalid_rounds = 0;
    for (const RoundResult& rr : sr.rounds) {
      sr.n_windows_declared += rr.n_declared;
      sr.n_invalid += rr.n_invalid;
      sr.n_duplicate += rr.n_duplicate;
      sr.n_zero_included += rr.n_zero_included;
      sr.n_zero_excluded += rr.n_zero_excluded;
      sr.n_derived_invalid += rr.n_derived_invalid;
      sr.n_short_included += rr.n_short_included;
      if (rr.segmented) sr.segmented = true;
      if (rr.all_invalid) ++invalid_rounds;
      for (const ChangePoint& cp : rr.changes) sr.changes.push_back(cp);
      if (rr.segmented) {
        for (const SegmentResult& seg : rr.segments) {
          included_all += seg.stats.n_windows;
          all_effort += seg.stats.effort;
          all_declared += seg.stats.declared_effort;
        }
      } else if (rr.overall.ok) {
        included_all += rr.overall.n_windows;
        all_effort += rr.overall.effort;
        all_declared += rr.overall.declared_effort;
      }
      if (rr.overall.ok) {
        total_count += rr.overall.count;
        total_effort += rr.overall.effort;
        total_declared += rr.overall.declared_effort;
        total_raw += rr.overall.count_raw;
        const long double wgt = std::max<long double>(1.0L, rr.overall.count);
        phi_weighted += rr.overall.phi * wgt;
        phi_weight += wgt;
      }
    }
    sr.n_windows_included = included_all;
    long double phi = 1.0L;
    if (phi_weight > 0.0L) phi = phi_weighted / phi_weight;
    if (!(phi >= 1.0L)) phi = 1.0L;
    if (phi > corpus.cfg.max_phi) phi = corpus.cfg.max_phi;

    if (sr.n_rounds == 0) {
      sr.status = "empty_site";
      sr.included = false;
      sr.conclusion = "整季未上报任何窗口，未纳入区域趋势，需补采";
    } else if (sr.segmented) {
      sr.status = "segmented_pending";
      sr.included = false;
      sr.conclusion =
          "轮次中途切分口径改变，已定位并在 site_segment_summary.tsv "
          "按两侧分段计数；整点合并待核定，不并入区域趋势";
    } else if (total_effort > 0.0L) {
      sr.stats = interval_from_totals(total_count, total_effort, total_declared,
                                      phi, static_cast<int>(sr.n_windows_included),
                                      sr.n_zero_included, corpus.cfg);
      sr.stats.count_raw = total_raw;
      sr.included = sr.stats.ok;
      if (sr.n_windows_included == 1) {
        sr.status = "single_window_included";
        sr.conclusion =
            "单窗口观测点，已明确纳入并给出区间；仅一个窗口，解释力有限";
      } else if (sr.n_invalid > 0 || sr.n_duplicate > 0 ||
                 sr.n_windows_included < sr.n_windows_declared) {
        sr.status = "included_with_gaps";
        sr.conclusion =
            "可并入区域趋势；存在无效/重复/缺失窗口，逐窗处置见 "
            "window_disposition.tsv 与需补采清单";
      } else {
        sr.status = "included";
        sr.conclusion = "可并入区域趋势（全部有效窗口按声明努力量计入）";
      }
    } else if (invalid_rounds == sr.n_rounds && sr.n_rounds > 0) {
      sr.status = "all_windows_invalid";
      sr.included = false;
      sr.conclusion = "整季窗口全部无效，未纳入区域趋势，需补采";
    } else {
      sr.status = "no_valid_windows";
      sr.included = false;
      sr.conclusion = "无可用有效窗口，未纳入区域趋势，需补采";
    }
    if (all_declared > 0.0L) {
      sr.effort_rel_error =
          std::fabs(all_effort - all_declared) / all_declared;
    }
    for (const ChangePoint& cp : sr.changes) result.all_changes.push_back(cp);
    result.sites.push_back(std::move(sr));
  }
  std::sort(result.all_changes.begin(), result.all_changes.end(),
            [](const ChangePoint& a, const ChangePoint& b) {
              return std::tie(a.site, a.round, a.change_window) <
                     std::tie(b.site, b.round, b.change_window);
            });
  return result;
}

AnalysisResult analyze(const Corpus& corpus) {
  const bool timing = std::getenv("BIRDSUM_TIMING") != nullptr;
  auto now = []() { return std::chrono::steady_clock::now(); };
  auto ms = [](auto a, auto b) {
    return std::chrono::duration<double, std::milli>(b - a).count();
  };
  auto ts0 = now();
  AnalysisResult result;
  result.cfg = corpus.cfg;
  result.n_rows = static_cast<long long>(corpus.rows.size());

  std::unordered_set<std::string> unique_sites;
  unique_sites.reserve(corpus.roster.size() * 2 + 17);
  for (const std::string& s : corpus.roster) unique_sites.insert(s);
  for (const RawRow& r : corpus.rows) unique_sites.insert(r.site);
  std::vector<std::string> site_names(unique_sites.begin(), unique_sites.end());
  std::sort(site_names.begin(), site_names.end());
  std::unordered_map<std::string, int> site_index;
  site_index.reserve(site_names.size() * 2 + 1);
  for (int i = 0; i < static_cast<int>(site_names.size()); ++i) {
    site_index.emplace(site_names[static_cast<std::size_t>(i)], i);
  }

  struct RowRef {
    int site = 0;
    int round = 0;
    int window = 0;
    const RawRow* row = nullptr;
  };
  std::vector<RowRef> refs;
  refs.reserve(corpus.rows.size());
  for (const RawRow& r : corpus.rows) {
    refs.push_back(RowRef{site_index[r.site], r.round, r.window, &r});
  }
  std::sort(refs.begin(), refs.end(), [](const RowRef& a, const RowRef& b) {
    if (a.site != b.site) return a.site < b.site;
    if (a.round != b.round) return a.round < b.round;
    if (a.window != b.window) return a.window < b.window;
    return a.row->source_line < b.row->source_line;
  });
  auto ts1 = now();

  struct Group {
    int site = 0;
    int round = 0;
    int window = 0;
    std::size_t begin = 0;
    std::size_t end = 0;
  };
  std::vector<Group> groups;
  for (std::size_t i = 0; i < refs.size();) {
    std::size_t j = i + 1;
    while (j < refs.size() && refs[j].site == refs[i].site &&
           refs[j].round == refs[i].round &&
           refs[j].window == refs[i].window) {
      ++j;
    }
    Group g;
    g.site = refs[i].site;
    g.round = refs[i].round;
    g.window = refs[i].window;
    g.begin = i;
    g.end = j;
    groups.push_back(g);
    i = j;
  }
  result.n_unique_windows = static_cast<long long>(groups.size());
  auto ts2 = now();

  std::vector<BuiltWindow> built(groups.size());
  parallel_for(groups.size(), corpus.cfg.threads, [&](std::size_t gi) {
    const Group& g = groups[gi];
    std::vector<const RawRow*> obs, defs;
    obs.reserve(g.end - g.begin);
    defs.reserve(1);
    for (std::size_t k = g.begin; k < g.end; ++k) {
      if (refs[k].row->definition_only) {
        defs.push_back(refs[k].row);
      } else {
        obs.push_back(refs[k].row);
      }
    }
    built[gi] = build_window(site_names[static_cast<std::size_t>(g.site)],
                             g.round, obs, defs, corpus.cfg);
  });
  auto ts3 = now();

  struct RoundJob {
    int site = 0;
    int round = 0;
    int round_pos = 0;
    std::vector<BuiltWindow> windows;
  };
  std::vector<RoundJob> jobs;
  jobs.reserve(groups.size() / 2 + 1);
  for (std::size_t gi = 0; gi < groups.size(); ++gi) {
    const Group& g = groups[gi];
    if (jobs.empty() || jobs.back().site != g.site ||
        jobs.back().round != g.round) {
      jobs.push_back(RoundJob{g.site, g.round, 0, {}});
      jobs.back().windows.reserve(128);
    }
    jobs.back().windows.push_back(std::move(built[gi]));
  }
  auto ts4 = now();

  std::vector<int> rounds_per_site(site_names.size(), 0);
  for (const RoundJob& job : jobs) {
    ++rounds_per_site[static_cast<std::size_t>(job.site)];
  }
  std::vector<std::vector<RoundResult>> by_site(site_names.size());
  for (std::size_t i = 0; i < by_site.size(); ++i) {
    by_site[i].resize(static_cast<std::size_t>(rounds_per_site[i]));
  }
  std::vector<int> next_pos(site_names.size(), 0);
  for (std::size_t i = 0; i < jobs.size(); ++i) {
    jobs[i].round_pos = next_pos[static_cast<std::size_t>(jobs[i].site)]++;
  }
  parallel_for(jobs.size(), corpus.cfg.threads, [&](std::size_t i) {
    by_site[static_cast<std::size_t>(jobs[i].site)]
           [static_cast<std::size_t>(jobs[i].round_pos)] =
        reduce_round(site_names[static_cast<std::size_t>(jobs[i].site)],
                     jobs[i].round, std::move(jobs[i].windows), corpus.cfg);
  });
  auto ts5 = now();

  for (std::size_t site_i = 0; site_i < site_names.size(); ++site_i) {
    SiteResult sr;
    sr.site = site_names[site_i];
    sr.rounds = std::move(by_site[site_i]);
    std::sort(sr.rounds.begin(), sr.rounds.end(),
              [](const RoundResult& a, const RoundResult& b) {
                return a.round < b.round;
              });
    sr.n_rounds = static_cast<int>(sr.rounds.size());

    long double total_count = 0.0L, total_effort = 0.0L;
    long double total_declared = 0.0L, total_raw = 0.0L;
    long double phi_weighted = 0.0L, phi_weight = 0.0L;
    long double all_effort = 0.0L, all_declared = 0.0L;
    int included_all = 0;
    int invalid_rounds = 0;
    for (const RoundResult& rr : sr.rounds) {
      sr.n_windows_declared += rr.n_declared;
      sr.n_invalid += rr.n_invalid;
      sr.n_duplicate += rr.n_duplicate;
      sr.n_zero_included += rr.n_zero_included;
      sr.n_zero_excluded += rr.n_zero_excluded;
      sr.n_derived_invalid += rr.n_derived_invalid;
      sr.n_short_included += rr.n_short_included;
      if (rr.segmented) sr.segmented = true;
      if (rr.all_invalid) ++invalid_rounds;
      for (const ChangePoint& cp : rr.changes) sr.changes.push_back(cp);
      if (rr.segmented) {
        for (const SegmentResult& seg : rr.segments) {
          included_all += seg.stats.n_windows;
          all_effort += seg.stats.effort;
          all_declared += seg.stats.declared_effort;
        }
      } else if (rr.overall.ok) {
        included_all += rr.overall.n_windows;
        all_effort += rr.overall.effort;
        all_declared += rr.overall.declared_effort;
      }
      if (rr.overall.ok) {
        total_count += rr.overall.count;
        total_effort += rr.overall.effort;
        total_declared += rr.overall.declared_effort;
        total_raw += rr.overall.count_raw;
        const long double wgt = std::max<long double>(1.0L, rr.overall.count);
        phi_weighted += rr.overall.phi * wgt;
        phi_weight += wgt;
      }
    }
    sr.n_windows_included = included_all;
    long double phi = 1.0L;
    if (phi_weight > 0.0L) phi = phi_weighted / phi_weight;
    if (!(phi >= 1.0L)) phi = 1.0L;
    if (phi > corpus.cfg.max_phi) phi = corpus.cfg.max_phi;

    if (sr.n_rounds == 0) {
      sr.status = "empty_site";
      sr.included = false;
      sr.conclusion = "整季未上报任何窗口，未纳入区域趋势，需补采";
    } else if (sr.segmented) {
      sr.status = "segmented_pending";
      sr.included = false;
      sr.conclusion =
          "轮次中途切分口径改变，已定位并在 site_segment_summary.tsv "
          "按两侧分段计数；整点合并待核定，不并入区域趋势";
    } else if (total_effort > 0.0L) {
      sr.stats = interval_from_totals(total_count, total_effort, total_declared,
                                      phi, included_all, sr.n_zero_included,
                                      corpus.cfg);
      sr.stats.count_raw = total_raw;
      sr.included = sr.stats.ok;
      if (sr.n_windows_included == 1) {
        sr.status = "single_window_included";
        sr.conclusion =
            "单窗口观测点，已明确纳入并给出区间；仅一个窗口，解释力有限";
      } else if (sr.n_invalid > 0 || sr.n_duplicate > 0 ||
                 sr.n_windows_included < sr.n_windows_declared) {
        sr.status = "included_with_gaps";
        sr.conclusion =
            "可并入区域趋势；存在无效/重复/缺失窗口，逐窗处置见 "
            "window_disposition.tsv 与需补采清单";
      } else {
        sr.status = "included";
        sr.conclusion = "可并入区域趋势（全部有效窗口按声明努力量计入）";
      }
    } else if (invalid_rounds == sr.n_rounds && sr.n_rounds > 0) {
      sr.status = "all_windows_invalid";
      sr.included = false;
      sr.conclusion = "整季窗口全部无效，未纳入区域趋势，需补采";
    } else {
      sr.status = "no_valid_windows";
      sr.included = false;
      sr.conclusion = "无可用有效窗口，未纳入区域趋势，需补采";
    }
    if (all_declared > 0.0L) {
      sr.effort_rel_error =
          std::fabs(all_effort - all_declared) / all_declared;
    }
    for (const ChangePoint& cp : sr.changes) result.all_changes.push_back(cp);
    result.sites.push_back(std::move(sr));
  }
  auto ts6 = now();

  std::sort(result.all_changes.begin(), result.all_changes.end(),
            [](const ChangePoint& a, const ChangePoint& b) {
              return std::tie(a.site, a.round, a.change_window) <
                     std::tie(b.site, b.round, b.change_window);
            });
  if (timing) {
    auto ts7 = now();
    std::cerr << "analyze_stage_ms index=" << ms(ts0, ts1)
              << " groups=" << ms(ts1, ts2) << " build=" << ms(ts2, ts3)
              << " roundjobs=" << ms(ts3, ts4) << " reduce=" << ms(ts4, ts5)
              << " bysite=" << ms(ts5, ts6) << " sites=" << ms(ts6, ts7)
              << "\n";
  }
  return result;
}

}  // namespace birdsum
