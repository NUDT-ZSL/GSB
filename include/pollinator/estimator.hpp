#pragma once

#include "pollinator/types.hpp"

#include <string>
#include <vector>

namespace pollinator {

struct EstimateOptions {
  bool exclude_interrupted = true;
  std::string estimator_name = "period_normalized_ratio";
};

Window native_window(int period);
std::vector<Window> native_windows(const std::vector<int>& periods);
std::vector<Window> cohort_windows(const std::vector<int>& periods, int cohort_size);
std::vector<Window> mixed_cohort_windows(const std::vector<int>& periods);

AggregateResult aggregate_windows(const Ledger& ledger,
                                  const std::vector<Window>& windows,
                                  const EstimateOptions& options);

std::vector<int> rank_groups(const AggregateResult& aggregate);
double relative_deviation(double estimate, double reference);

AnalysisReport analyze_ledger(const Ledger& ledger,
                              const std::string& ledger_path,
                              int bench_repeat = 0);

}  // namespace pollinator
