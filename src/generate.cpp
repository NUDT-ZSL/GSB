#include "birdsum/core.hpp"

#include <algorithm>
#include <cmath>
#include <fstream>
#include <iomanip>
#include <map>
#include <random>
#include <sstream>

namespace birdsum {
namespace {

double poisson(std::mt19937_64& rng, double lambda) {
  if (!(lambda > 0.0)) return 0.0;
  if (lambda < 40.0) {
    std::uniform_real_distribution<double> u(0.0, 1.0);
    const double limit = std::exp(-lambda);
    double product = 1.0;
    int k = 0;
    do {
      ++k;
      product *= u(rng);
    } while (product > limit && k < 100000);
    return static_cast<double>(k - 1);
  }
  std::normal_distribution<double> n(0.0, 1.0);
  const double x = lambda + std::sqrt(lambda) * n(rng);
  return std::max(0.0, std::round(x));
}

struct SiteSpec {
  std::string id;
  std::string scenario;
  double rate = 0.15;
  int base_index = 0;
};

struct WindowPlan {
  int round = 1;
  int window = 1;
  double start = 0.0;
  double duration = 60.0;
  double nets = 4.0;
  double rate = 0.15;
  bool valid = true;
  std::string definition = "regular_60";
  int change_window = 0;
  bool duplicate = false;
};

std::string site_id(int i) {
  std::ostringstream os;
  os << 'S' << std::setw(4) << std::setfill('0') << i;
  return os.str();
}

void add_row(Corpus& corpus, const std::string& site, const WindowPlan& p,
             std::mt19937_64& rng, bool duplicate_row) {
  RawRow r;
  r.site = site;
  r.round = p.round;
  r.window = p.window;
  r.start = p.start;
  r.end = p.start + p.duration;
  const double effort = p.duration / 60.0 * p.nets;
  const double lambda = p.rate * effort;
  r.count = poisson(rng, lambda);
  r.net_hours = effort;
  r.valid = p.valid;
  r.weight = 1.0;
  r.duplicate = duplicate_row;
  r.declared_start = r.start;
  r.declared_end = r.end;
  r.declared_net_hours = effort;
  r.has_declaration = true;
  r.definition = p.definition;
  r.source_line = static_cast<long>(corpus.rows.size() + 1);
  corpus.rows.push_back(std::move(r));
}

void add_site(Corpus& corpus, std::vector<TruthRound>& truth,
              std::mt19937_64& rng, const SiteSpec& spec, int windows,
              int rounds, bool coarse) {
  (void)coarse;
  corpus.roster.push_back(spec.id);
  if (spec.scenario == "empty_site") {
    TruthRound t;
    t.site = spec.id;
    t.round = 0;
    t.scenario = spec.scenario;
    t.true_rate = spec.rate;
    t.true_effort = 0.0;
    t.true_count = 0.0;
    t.included = false;
    truth.push_back(t);
    return;
  }

  const int base_per_round = windows / std::max(1, rounds);
  int remainder = windows % std::max(1, rounds);
  double round_start = 0.0;
  for (int rd = 1; rd <= rounds; ++rd) {
    const int count = base_per_round + (remainder-- > 0 ? 1 : 0);
    std::vector<WindowPlan> plans;
    plans.reserve(static_cast<std::size_t>(count));
    double t = round_start;
    const int change_at =
        (spec.scenario == "change_point" && rd == std::max(2, rounds / 2 + 1))
            ? std::max(3, count / 2 + 1)
            : 0;
    const bool invalid_round =
        (spec.scenario == "invalid_round") && rd == rounds;
    const bool all_invalid =
        (spec.scenario == "all_invalid_site");
    for (int wi = 1; wi <= count; ++wi) {
      WindowPlan p;
      p.round = rd;
      p.window = wi;
      p.start = t;
      p.rate = spec.rate;
      p.definition = "regular_60";
      if (spec.scenario == "zero_chain") {
        p.duration = 10.0;
        p.nets = 2.0;
        p.rate = 0.02;
        p.definition = "zero_chain_10";
      } else if (spec.scenario == "alternating") {
        p.duration = (wi % 2 == 1) ? 2.0 : 180.0;
        p.nets = 4.0;
        p.definition = "alternating_pair";
      } else if (spec.scenario == "change_point" && change_at > 0) {
        if (wi < change_at) {
          p.duration = 60.0;
          p.nets = 4.0;
          p.definition = "segA_60";
        } else {
          p.duration = 30.0;
          p.nets = 4.0;
          p.definition = "segB_30";
          p.change_window = change_at;
        }
      } else if (spec.scenario == "mixed_invalid") {
        p.duration = 60.0;
        p.nets = 4.0;
        p.valid = !(wi % 23 == 0);
      }
      if (invalid_round || all_invalid) p.valid = false;
      p.duplicate = (spec.scenario == "duplicate" && wi % 17 == 0);
      plans.push_back(p);
      t += p.duration + 1.0;
    }

    double true_effort = 0.0;
    int change_window = 0;
    for (const WindowPlan& p : plans) {
      add_row(corpus, spec.id, p, rng, false);
      if (p.valid && !p.duplicate) {
        true_effort += p.duration / 60.0 * p.nets;
      }
      if (p.duplicate) {
        add_row(corpus, spec.id, p, rng, true);
      }
      if (p.change_window > 0) change_window = p.change_window;
    }

    TruthRound tr;
    tr.site = spec.id;
    tr.round = rd;
    tr.scenario = spec.scenario;
    tr.true_rate = spec.rate;
    tr.true_effort = true_effort;
    tr.true_count = spec.rate * true_effort;
    tr.change_window = change_window;
    tr.all_invalid = invalid_round || all_invalid;
    tr.included = !tr.all_invalid;
    truth.push_back(tr);
    round_start = t + 120.0;
  }
}

void coarsen(Corpus& corpus) {
  std::map<std::pair<std::string, int>, std::vector<RawRow>> groups;
  for (const RawRow& r : corpus.rows) {
    if (r.duplicate) continue;  // duplicates are re-sends, not extra sampling
    groups[{r.site, r.round}].push_back(r);
  }
  corpus.rows.clear();
  for (auto& kv : groups) {
    std::vector<RawRow>& v = kv.second;
    std::sort(v.begin(), v.end(), [](const RawRow& a, const RawRow& b) {
      return a.window < b.window;
    });
    for (std::size_t i = 0; i < v.size();) {
      if (i + 1 < v.size() && v[i].definition == v[i + 1].definition &&
          v[i].valid == v[i + 1].valid &&
          v[i].has_declaration == v[i + 1].has_declaration) {
        RawRow r = v[i];
        r.end = v[i + 1].end;
        r.declared_end = v[i + 1].declared_end;
        r.count += v[i + 1].count;
        r.net_hours += v[i + 1].net_hours;
        r.declared_net_hours += v[i + 1].declared_net_hours;
        r.source_line = static_cast<long>(corpus.rows.size() + 1);
        corpus.rows.push_back(std::move(r));
        i += 2;
      } else {
        RawRow r = v[i];
        r.source_line = static_cast<long>(corpus.rows.size() + 1);
        corpus.rows.push_back(std::move(r));
        ++i;
      }
    }
  }
  std::map<std::pair<std::string, int>, int> next_window;
  for (RawRow& r : corpus.rows) {
    r.window = ++next_window[{r.site, r.round}];
  }
  std::sort(corpus.rows.begin(), corpus.rows.end(),
            [](const RawRow& a, const RawRow& b) {
              return std::tie(a.site, a.round, a.window) <
                     std::tie(b.site, b.round, b.window);
            });
}

}  // namespace

Generated generate_corpus(const GenOptions& options) {
  Generated gen;
  std::mt19937_64 rng(options.seed);
  std::normal_distribution<double> z(0.0, 1.0);

  const int copies = std::max(1, options.replicates);
  const int base_sites = options.dense_sites;
  static const char* cycle[] = {"normal",       "normal",     "zero_chain",
                                "alternating",  "change_point",
                                "invalid_round", "duplicate",  "mixed_invalid"};
  const int cycle_n = static_cast<int>(sizeof(cycle) / sizeof(cycle[0]));

  for (int r = 0; r < copies; ++r) {
    for (int i = 0; i < base_sites; ++i) {
      SiteSpec spec;
      spec.id = site_id(i);
      if (copies > 1) {
        std::ostringstream os;
        os << spec.id << "_R" << std::setw(2) << std::setfill('0') << r;
        spec.id = os.str();
      }
      spec.scenario = cycle[i % cycle_n];
      spec.rate = std::exp(std::log(0.18) + 0.7 * z(rng));
      if (spec.scenario == "zero_chain") spec.rate = 0.02;
      add_site(gen.corpus, gen.truth, rng, spec, options.windows_per_site,
               options.rounds, options.coarse);
    }
  }

  if (options.specials) {
    SiteSpec single;
    single.id = "X_SINGLE_01";
    single.scenario = "single_window";
    single.rate = 0.18;
    gen.corpus.roster.push_back(single.id);
    WindowPlan p;
    p.round = 1;
    p.window = 1;
    p.start = 0.0;
    p.duration = 120.0;
    p.nets = 4.0;
    p.rate = single.rate;
    p.definition = "single_120";
    add_row(gen.corpus, single.id, p, rng, false);
    TruthRound t;
    t.site = single.id;
    t.round = 1;
    t.scenario = "single_window";
    t.true_rate = single.rate;
    t.true_effort = p.duration / 60.0 * p.nets;
    t.true_count = single.rate * t.true_effort;
    t.included = true;
    gen.truth.push_back(t);
    gen.special_sites.push_back(single.id);

    SiteSpec empty;
    empty.id = "X_EMPTY_01";
    empty.scenario = "empty_site";
    empty.rate = 0.1;
    add_site(gen.corpus, gen.truth, rng, empty, 0, 0, false);
    gen.special_sites.push_back(empty.id);

    SiteSpec bad;
    bad.id = "X_ALLINVALID_01";
    bad.scenario = "all_invalid_site";
    bad.rate = 0.12;
    add_site(gen.corpus, gen.truth, rng, bad, 30, 1, false);
    gen.special_sites.push_back(bad.id);

    SiteSpec zero;
    zero.id = "X_ZEROCHAIN_01";
    zero.scenario = "zero_chain";
    zero.rate = 0.02;
    add_site(gen.corpus, gen.truth, rng, zero, options.windows_per_site,
             options.rounds, options.coarse);
    gen.special_sites.push_back(zero.id);
  }

  std::sort(gen.corpus.roster.begin(), gen.corpus.roster.end());
  gen.corpus.roster.erase(
      std::unique(gen.corpus.roster.begin(), gen.corpus.roster.end()),
      gen.corpus.roster.end());
  gen.corpus.cfg = Config();
  if (options.coarse) coarsen(gen.corpus);
  return gen;
}

bool write_truth(const std::vector<TruthRound>& truth, const std::string& path,
                 std::string& error) {
  std::ofstream out(path, std::ios::binary);
  if (!out) {
    error = "cannot write truth: " + path;
    return false;
  }
  out << "site\tround\tscenario\ttrue_rate\ttrue_effort\ttrue_count\t"
         "change_window\tall_invalid\tincluded\n";
  out.setf(std::ios::fixed);
  out.precision(12);
  for (const TruthRound& t : truth) {
    out << t.site << '\t' << t.round << '\t' << t.scenario << '\t'
        << t.true_rate << '\t' << t.true_effort << '\t' << t.true_count << '\t'
        << t.change_window << '\t' << (t.all_invalid ? 1 : 0) << '\t'
        << (t.included ? 1 : 0) << '\n';
  }
  return static_cast<bool>(out);
}

}  // namespace birdsum
