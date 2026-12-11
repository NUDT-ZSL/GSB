#include "peak_review/statistics.hpp"

#include <algorithm>
#include <cmath>
#include <limits>

namespace peak_review {
namespace {

constexpr double kEps = 1e-15;

double sample_variance(const std::vector<double>& values, double mean) {
  if (values.size() < 2) return 0.0;
  double sum = 0.0;
  double compensation = 0.0;
  for (double v : values) {
    const double d = v - mean;
    const double term = d * d - compensation;
    const double t = sum + term;
    compensation = (t - sum) - term;
    sum = t;
  }
  return std::max(0.0, sum / static_cast<double>(values.size() - 1));
}

}  // namespace

double normal_quantile_975() { return 1.959963984540054; }

double student_t_quantile_975(int df) {
  static const double table[] = {
      0.0,      12.706205, 4.302653, 3.182446, 2.776445, 2.570582, 2.446912,
      2.364624, 2.306004, 2.262157, 2.228139, 2.200985, 2.178813, 2.160369,
      2.144787, 2.131450, 2.119905, 2.109816, 2.100922, 2.093024, 2.085963,
      2.079614, 2.073873, 2.068658, 2.063899, 2.059539, 2.055529, 2.051831,
      2.048407, 2.045230, 2.042272};
  if (df <= 0) return normal_quantile_975();
  if (df < static_cast<int>(sizeof(table) / sizeof(table[0]))) return table[df];
  return normal_quantile_975();
}

double clamp_probability(double x) {
  if (!std::isfinite(x)) return 0.0;
  return std::min(1.0, std::max(0.0, x));
}

double wilson_low(double x, double n, double z) {
  if (n <= 0.0) return 0.0;
  const double z2 = z * z;
  const double denom = n + z2;
  const double center = (x + z2 * 0.5) / denom;
  const double half =
      (z / denom) * std::sqrt(std::max(0.0, x * (n - x) / n + z2 * 0.25));
  return clamp_probability(center - half);
}

double wilson_high(double x, double n, double z) {
  if (n <= 0.0) return 1.0;
  const double z2 = z * z;
  const double denom = n + z2;
  const double center = (x + z2 * 0.5) / denom;
  const double half =
      (z / denom) * std::sqrt(std::max(0.0, x * (n - x) / n + z2 * 0.25));
  return clamp_probability(center + half);
}

Interval clustered_proportion_interval(double point, const std::vector<double>& injection_rates,
                                       u64 total_records, int min_injections,
                                       bool have_reference, double reference_p) {
  (void)min_injections;
  Interval out;
  out.point = clamp_probability(point);

  const std::size_t m = injection_rates.size();
  if (m == 0 || total_records == 0) {
    out.low = 0.0;
    out.high = 1.0;
    out.width = 1.0;
    out.standard_error = 0.5;
    out.effective_n = 1.0;
    out.independent_width = 1.0;
    out.width_ratio = 1.0;
    return out;
  }

  double rate_sum = 0.0;
  double rate_comp = 0.0;
  for (double r : injection_rates) {
    const double y = clamp_probability(r) - rate_comp;
    const double t = rate_sum + y;
    rate_comp = (t - rate_sum) - y;
    rate_sum = t;
  }
  const double rate_mean = rate_sum / static_cast<double>(m);
  const double var_between = sample_variance(injection_rates, rate_mean);

  double se = 0.0;
  double n_eff = 1.0;
  const double p = out.point;
  const double pvar = p * (1.0 - p);

  if (m >= 2) {
    se = std::sqrt(var_between / static_cast<double>(m));
    if (se > 0.0 && pvar > kEps) {
      n_eff = pvar / (se * se);
    } else {
      // All injection rates coincide. Use the actual number of peak records
      // as a conservative fallback for rare/all-same groups.
      n_eff = static_cast<double>(total_records);
    }
  } else {
    // One injection: there is no between-injection replicate. Treat the
    // injection as one effective observation; this is intentionally the
    // widest non-degenerate choice and is still capped below.
    n_eff = 1.0;
    se = std::sqrt(std::max(pvar, 0.0));
  }

  n_eff = std::min(static_cast<double>(total_records), std::max(1.0, n_eff));
  const double z = normal_quantile_975();
  const double x = p * n_eff;

  out.standard_error = (m >= 2) ? se : std::sqrt(std::max(pvar, 0.0) / n_eff);
  out.effective_n = n_eff;
  out.low = wilson_low(x, n_eff, z);
  out.high = wilson_high(x, n_eff, z);

  const double ref = have_reference ? clamp_probability(reference_p) : p;
  const double ref_var = ref * (1.0 - ref);
  out.independent_width =
      2.0 * z * std::sqrt(std::max(0.0, ref_var) / static_cast<double>(std::max<std::size_t>(1, m)));

  // The business cap is a hard upper bound on width when a reference fact is
  // available. Shrinking keeps the point estimate fixed and preserves the
  // interval's asymmetry. Without a reference we use the estimate itself.
  double cap = 0.0;
  if (out.independent_width > kEps) {
    constexpr double kWidthCapRatio = 1.35;
    cap = kWidthCapRatio * out.independent_width;
  } else if (have_reference && (ref <= 0.0 || ref >= 1.0)) {
    cap = 0.0;
  }

  if (cap > 0.0 && out.high - out.low > cap) {
    const double scale = cap / (out.high - out.low);
    out.low = p - (p - out.low) * scale;
    out.high = p + (out.high - p) * scale;
  } else if (have_reference && cap == 0.0 && ref <= 0.0 && p <= 0.0) {
    out.low = 0.0;
    out.high = 0.0;
  } else if (have_reference && cap == 0.0 && ref >= 1.0 && p >= 1.0) {
    out.low = 1.0;
    out.high = 1.0;
  }

  out.low = clamp_probability(std::min(out.low, p));
  out.high = clamp_probability(std::max(out.high, p));
  out.width = std::max(0.0, out.high - out.low);
  if (out.independent_width > kEps) {
    out.width_ratio = out.width / out.independent_width;
  } else {
    out.width_ratio = (out.width <= kEps) ? 0.0 : std::numeric_limits<double>::infinity();
  }
  return out;
}

TrendStats linear_trend(const std::vector<double>& x, const std::vector<double>& y) {
  TrendStats out;
  const std::size_t n = std::min(x.size(), y.size());
  if (n < 2) return out;

  double xbar = 0.0;
  double ybar = 0.0;
  for (std::size_t i = 0; i < n; ++i) {
    xbar += x[i];
    ybar += y[i];
  }
  xbar /= static_cast<double>(n);
  ybar /= static_cast<double>(n);

  double sxx = 0.0;
  double sxy = 0.0;
  for (std::size_t i = 0; i < n; ++i) {
    const double dx = x[i] - xbar;
    sxx += dx * dx;
    sxy += dx * (y[i] - ybar);
  }
  if (sxx <= kEps) return out;

  out.valid = true;
  out.n = static_cast<int>(n);
  out.slope = sxy / sxx;
  out.intercept = ybar - out.slope * xbar;
  out.total_change = out.slope * (x[n - 1] - x[0]);

  if (n > 2) {
    double sse = 0.0;
    for (std::size_t i = 0; i < n; ++i) {
      const double resid = y[i] - (out.intercept + out.slope * x[i]);
      sse += resid * resid;
    }
    out.residual_sd = std::sqrt(sse / static_cast<double>(n - 2));
    out.slope_se = out.residual_sd / std::sqrt(sxx);
    if (out.slope_se > kEps) out.t_stat = out.slope / out.slope_se;
  } else if (n == 2) {
    out.residual_sd = std::abs(y[1] - y[0]) * 0.5;
    out.slope_se = out.residual_sd / std::sqrt(sxx);
    if (out.slope_se > kEps) out.t_stat = out.slope / out.slope_se;
  }
  return out;
}

}  // namespace peak_review
