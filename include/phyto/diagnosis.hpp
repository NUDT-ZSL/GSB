#pragma once

#include "phyto/types.hpp"

namespace phyto {

DiagnosisResult diagnose(ParsedState&& parsed, const PriorReport& prior = {});

// Deterministic interval used by the report. It is scale invariant and its
// effective sample size is capped so an extreme-length voyage cannot dominate
// the interval width.
Interval weighted_wilson_interval(double proportion, i64 count, i128 weighted,
                                  i128 weighted_sq, double cluster_factor);

std::string category_decision(const CategoryEstimate& estimate);

}  // namespace phyto
