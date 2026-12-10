#include "pollinator/generator.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <random>
#include <set>
#include <sstream>

namespace pollinator {

namespace {

struct GroupProfile {
  double presence = 0.0;
  double duration = 0.0;
  double rate_per_sec = 0.0;
  bool single_plot = false;
  bool force_zero = false;
  bool force_singleton = false;
};

std::vector<GroupProfile> baseline_profiles() {
  return {
      {0.030, 180.0, 2.500, false, false, false},
      {0.050, 220.0, 1.600, false, false, false},
      {0.080, 260.0, 1.000, false, false, false},
      {0.110, 320.0, 0.620, false, false, false},
      {0.150, 380.0, 0.400, false, false, false},
      {0.200, 450.0, 0.260, false, false, false},
      {0.270, 520.0, 0.170, false, false, false},
      {0.350, 600.0, 0.110, false, false, false},
      {0.450, 680.0, 0.072, true, false, false},
      {0.550, 760.0, 0.048, false, false, false},
      {0.650, 800.0, 0.032, false, false, false},
      {0.750, 850.0, 0.022, false, false, false},
      {0.700, 1000.0, 0.001100, false, false, false},
      {0.700, 1000.0, 0.001095, false, false, false},
      {0.850, 1100.0, 0.000000, false, false, true},
      {0.850, 1100.0, 0.000000, false, true, false},
  };
}

std::vector<GroupProfile> triple_profiles() {
  std::vector<GroupProfile> profiles;
  profiles.reserve(48);
  for (int index = 0; index < 44; ++index) {
    GroupProfile profile;
    profile.presence = 0.050 + 0.018 * static_cast<double>(index);
    profile.duration = 180.0 + 20.0 * static_cast<double>(index);
    profile.rate_per_sec = 2.5 * std::pow(0.87, static_cast<double>(index));
    profile.single_plot = index == 22;
    profiles.push_back(profile);
  }
  profiles.push_back({0.700, 1000.0, 0.001100, false, false, false});
  profiles.push_back({0.700, 1000.0, 0.001095, false, false, false});
  profiles.push_back({0.850, 1100.0, 0.000000, false, false, true});
  profiles.push_back({0.850, 1100.0, 0.000000, false, true, false});
  return profiles;
}

}  // namespace

GeneratedCorpus generate_corpus(const GeneratorOptions& options) {
  const int scale = std::max(1, options.scale);
  const int period_count = scale == 3 ? 1080 : 360;
  const int plot_count = scale == 3 ? 8 : 6;
  const std::vector<GroupProfile> profiles =
      scale == 3 ? triple_profiles() : baseline_profiles();
  const int group_count = static_cast<int>(profiles.size());

  std::mt19937_64 random(
      static_cast<std::uint64_t>(options.seed) ^ (0x9e3779b97f4a7c15ULL * scale));
  std::uniform_real_distribution<double> uniform(0.0, 1.0);
  std::uniform_real_distribution<double> duration_jitter(0.88, 1.12);
  std::normal_distribution<double> normal(0.0, 1.0);

  GeneratedCorpus corpus;
  corpus.scale = scale;
  corpus.ledger.schema = "pollinator-ledger-v1";
  corpus.ledger.seed = options.seed;
  corpus.ledger.declared_periods = period_count;
  corpus.ledger.declared_plots = plot_count;
  corpus.ledger.declared_groups = group_count;
  corpus.close_pair_first_group = scale == 3 ? 45 : 13;
  corpus.close_pair_second_group = scale == 3 ? 46 : 14;
  corpus.singleton_group = scale == 3 ? 47 : 15;
  corpus.zero_count_group = scale == 3 ? 48 : 16;
  corpus.single_plot_group = scale == 3 ? 23 : 9;

  for (int period = 1; period <= period_count; ++period) {
    const double period_effect = std::exp(0.055 * normal(random));
    for (int plot = 1; plot <= plot_count; ++plot) {
      for (int group = 1; group <= group_count; ++group) {
        const GroupProfile& profile = profiles[group - 1];
        if (profile.single_plot && plot != 1) {
          continue;
        }
        if (uniform(random) >= profile.presence) {
          continue;
        }
        std::int64_t duration = static_cast<std::int64_t>(
            std::llround(profile.duration * duration_jitter(random)));
        if (duration < 20) {
          duration = 20;
        }
        duration -= duration % 2;

        std::int64_t count = 0;
        if (!profile.force_zero && !profile.force_singleton) {
          const double group_effect = std::exp(0.09 * normal(random));
          const double lambda = std::max(
              0.0, profile.rate_per_sec * static_cast<double>(duration) * period_effect *
                       group_effect);
          std::poisson_distribution<std::int64_t> poisson(lambda);
          count = poisson(random);
        }
        Record record;
        record.period = period;
        record.plot = plot;
        record.group = group;
        record.duration_sec = duration;
        record.count = count;
        record.interrupted = false;
        corpus.ledger.records.push_back(record);
      }
    }
  }

  bool singleton_seeded = false;
  for (Record& record : corpus.ledger.records) {
    if (record.group == corpus.singleton_group) {
      record.count = 0;
      if (!singleton_seeded) {
        record.count = 1;
        singleton_seeded = true;
      }
    }
  }

  const int target_group = scale == 3 ? 41 : 12;
  std::vector<bool> target_present(static_cast<std::size_t>(period_count) + 1, false);
  for (const Record& record : corpus.ledger.records) {
    if (record.group == target_group) {
      target_present[static_cast<std::size_t>(record.period)] = true;
    }
  }
  std::vector<int> candidate_periods;
  for (int period = 2; period <= period_count - 1; ++period) {
    if (target_present[static_cast<std::size_t>(period)]) {
      candidate_periods.push_back(period);
    }
  }
  std::shuffle(candidate_periods.begin(), candidate_periods.end(), random);
  const int wanted_periods = std::max(1, static_cast<int>(std::llround(period_count * 0.080)));
  if (static_cast<int>(candidate_periods.size()) > wanted_periods) {
    candidate_periods.resize(wanted_periods);
  }
  std::sort(candidate_periods.begin(), candidate_periods.end());
  corpus.interrupted_periods = candidate_periods;
  std::set<int> interrupted_set(candidate_periods.begin(), candidate_periods.end());
  for (Record& record : corpus.ledger.records) {
    if (record.group != target_group || interrupted_set.count(record.period) == 0) {
      continue;
    }
    record.interrupted = true;
    record.count = 0;
    record.duration_sec = std::max<std::int64_t>(1, record.duration_sec / 4);
  }
  return corpus;
}

std::string generate_corpus_json(const GeneratedCorpus& corpus, const GeneratorOptions& options) {
  std::ostringstream output;
  output << "{\n";
  output << "  \"schema\": \"pollinator-corpus-v1\",\n";
  output << "  \"seed\": " << options.seed << ",\n";
  output << "  \"scale\": " << corpus.scale << ",\n";
  output << "  \"periods\": " << corpus.ledger.declared_periods << ",\n";
  output << "  \"plots\": " << corpus.ledger.declared_plots << ",\n";
  output << "  \"groups\": " << corpus.ledger.declared_groups << ",\n";
  output << "  \"records\": " << corpus.ledger.records.size() << ",\n";
  output << "  \"interrupted_periods\": " << corpus.interrupted_periods.size() << ",\n";
  output << "  \"close_pair_groups\": [" << corpus.close_pair_first_group << ", "
         << corpus.close_pair_second_group << "],\n";
  output << "  \"singleton_group\": " << corpus.singleton_group << ",\n";
  output << "  \"zero_count_group\": " << corpus.zero_count_group << ",\n";
  output << "  \"single_plot_group\": " << corpus.single_plot_group << ",\n";
  output << "  \"generator\": \"deterministic C++17 std::mt19937_64 Poisson ledger\"\n";
  output << "}\n";
  return output.str();
}

}  // namespace pollinator
