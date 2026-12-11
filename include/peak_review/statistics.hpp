#pragma once

#include <cstddef>
#include <string>
#include <vector>

#include "peak_review/model.hpp"

namespace peak_review {

struct Interval {
  double low = 0.0;
  double high = 1.0;
  double width = 1.0;
  double point = 0.0;
  double standard_error = 0.0;
  double effective_n = 1.0;
  double independent_width = 0.0;
  double width_ratio = 0.0;
};

double normal_quantile_975();
double student_t_quantile_975(int df);
double wilson_low(double x, double n, double z);
double wilson_high(double x, double n, double z);
double clamp_probability(double x);

Interval clustered_proportion_interval(double point, const std::vector<double>& injection_rates,
                                       u64 total_records, int min_injections,
                                       bool have_reference, double reference_p);

struct TrendStats {
  bool valid = false;
  double slope = 0.0;
  double intercept = 0.0;
  double slope_se = 0.0;
  double t_stat = 0.0;
  double residual_sd = 0.0;
  double total_change = 0.0;
  int n = 0;
};

TrendStats linear_trend(const std::vector<double>& x, const std::vector<double>& y);

}  // namespace peak_review
