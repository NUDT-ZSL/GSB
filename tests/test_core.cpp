#include "birdsum/core.hpp"

#include <cmath>
#include <iostream>

namespace {

int failures = 0;

void check(bool cond, const char* what) {
  if (!cond) {
    std::cerr << "FAIL: " << what << "\n";
    ++failures;
  }
}

}  // namespace

int main() {
  // Garwood interval sanity: the 95% upper limit for zero counts is
  // -ln(0.025) = 3.6889.
  const long double q = birdsum::gamma_quantile(0.975L, 1.0L);
  check(std::fabs(static_cast<double>(q) - 3.6888794541139363) < 1e-7,
        "gamma quantile 0.975 shape 1");

  birdsum::Config cfg;
  std::vector<birdsum::WindowRec> ws;
  for (int i = 0; i < 20; ++i) {
    birdsum::WindowRec w;
    w.site = "A";
    w.round = 1;
    w.window = i + 1;
    w.count = (i == 3) ? 2.0 : 0.0;
    w.net_hours = 4.0;
    w.declared_start = i * 60.0;
    w.declared_end = w.declared_start + 60.0;
    w.duration_min = 60.0;
    w.has_declaration = true;
    w.disposition = birdsum::WindowDisposition::Included;
    ws.push_back(w);
  }
  std::vector<int> pos;
  for (int i = 0; i < 20; ++i) pos.push_back(i);
  birdsum::Stats s = birdsum::compute_stats(ws, pos, cfg);
  check(s.ok, "stats ok");
  check(std::fabs(static_cast<double>(s.count) - 2.0) < 1e-12, "count sum");
  check(std::fabs(static_cast<double>(s.effort) - 80.0) < 1e-12,
        "effort sum");
  check(std::fabs(static_cast<double>(s.cpue) - 0.025) < 1e-12, "cpue");
  check(s.effort_rel_error < 1e-12L, "effort accounting");
  check(s.width_ratio <= cfg.max_width_ratio + 1e-9L, "width cap");

  birdsum::Corpus corpus;
  corpus.cfg = cfg;
  corpus.roster.push_back("EMPTY");
  birdsum::AnalysisResult ar = birdsum::analyze(corpus);
  check(ar.sites.size() == 1, "empty site retained");
  check(ar.sites[0].status == "empty_site", "empty site status");

  if (failures == 0) {
    std::cout << "all core tests passed\n";
    return 0;
  }
  return 1;
}
