#include "birdsum/core.hpp"

#include <algorithm>
#include <cmath>
#include <limits>

namespace birdsum {
namespace {

double normal_quantile(double p) {
  // Peter J. Acklam's rational approximation.
  static const double a[] = {
      -3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02,
      1.383577518672690e+02,  -3.066479806614716e+01, 2.506628277459239e+00};
  static const double b[] = {
      -5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
      6.680131188771972e+01,  -1.328068155288572e+01};
  static const double c[] = {
      -7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
      -2.549732539343734e+00, 4.374664141464968e+00,  2.938163982698783e+00};
  static const double d[] = {
      7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00,
      3.754408661907416e+00};
  const double plow = 0.02425;
  const double phigh = 1.0 - plow;
  if (p <= 0.0) return -std::numeric_limits<double>::infinity();
  if (p >= 1.0) return std::numeric_limits<double>::infinity();
  double q = 0.0, r = 0.0;
  if (p < plow) {
    q = std::sqrt(-2.0 * std::log(p));
    return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q +
            c[5]) /
           ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0);
  }
  if (p > phigh) {
    q = std::sqrt(-2.0 * std::log(1.0 - p));
    return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q +
             c[5]) /
           ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0);
  }
  q = p - 0.5;
  r = q * q;
  return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r +
          a[5]) *
         q /
         (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r +
          1.0);
}

double gamma_p_series(double a, double x) {
  const double eps = 3.0e-14;
  const int max_iter = 10000;
  const double gln = std::lgamma(a);
  if (x <= 0.0) return 0.0;
  double ap = a;
  double sum = 1.0 / a;
  double del = sum;
  for (int n = 1; n <= max_iter; ++n) {
    ap += 1.0;
    del *= x / ap;
    sum += del;
    if (std::fabs(del) < std::fabs(sum) * eps) break;
  }
  return sum * std::exp(-x + a * std::log(x) - gln);
}

double gamma_q_contfrac(double a, double x) {
  const double eps = 3.0e-14;
  const double fpmin = 1.0e-300;
  const int max_iter = 10000;
  const double gln = std::lgamma(a);
  double b = x + 1.0 - a;
  double c = 1.0 / fpmin;
  double d = 1.0 / b;
  double h = d;
  for (int i = 1; i <= max_iter; ++i) {
    const double an = -static_cast<double>(i) * (static_cast<double>(i) - a);
    b += 2.0;
    d = an * d + b;
    if (std::fabs(d) < fpmin) d = fpmin;
    c = b + an / c;
    if (std::fabs(c) < fpmin) c = fpmin;
    d = 1.0 / d;
    const double del = d * c;
    h *= del;
    if (std::fabs(del - 1.0) < eps) break;
  }
  return std::exp(-x + a * std::log(x) - gln) * h;
}

double gamma_p(double a, double x) {
  if (!(a > 0.0) || x < 0.0) return 0.0;
  if (x == 0.0) return 0.0;
  if (x < a + 1.0) return gamma_p_series(a, x);
  return 1.0 - gamma_q_contfrac(a, x);
}

}  // namespace

long double gamma_quantile(long double p, long double shape) {
  if (p <= 0.0L) return 0.0L;
  if (p >= 1.0L) return std::numeric_limits<long double>::infinity();
  if (shape <= 0.0L) return 0.0L;
  const double a = static_cast<double>(shape);
  const double pp = static_cast<double>(p);
  double z = normal_quantile(pp);
  double guess = a * std::pow(1.0 - 1.0 / (9.0 * a) + z / (3.0 * std::sqrt(a)),
                              3.0);
  if (!(guess > 0.0) || !std::isfinite(guess)) {
    guess = (pp < 0.5) ? a * 0.5 : a + 5.0 * std::sqrt(a) + 5.0;
  }
  double lo = 0.0;
  double hi = std::max(guess, 1.0e-12);
  int guard = 0;
  while (gamma_p(a, hi) < pp && guard < 200) {
    hi *= 2.0;
    ++guard;
  }
  if (guard >= 200) return static_cast<long double>(hi);
  for (int it = 0; it < 200; ++it) {
    const double mid = 0.5 * (lo + hi);
    if (mid <= lo || mid >= hi) break;
    if (gamma_p(a, mid) < pp) {
      lo = mid;
    } else {
      hi = mid;
    }
    if (hi - lo <= 1.0e-13 * std::max(1.0, hi)) break;
  }
  return static_cast<long double>(0.5 * (lo + hi));
}

namespace {

struct Interval {
  long double lo = 0.0L;
  long double hi = 0.0L;
  long double phi = 1.0L;
};

Interval count_interval(long double count, long double phi) {
  Interval iv;
  iv.phi = phi;
  if (count <= 0.0L || phi <= 0.0L) {
    iv.lo = 0.0L;
    iv.hi = gamma_quantile(0.975L, 1.0L) * std::max(phi, 1.0L);
    return iv;
  }
  const long double shape = count / phi;
  iv.lo = gamma_quantile(0.025L, shape) * phi;
  iv.hi = gamma_quantile(0.975L, shape + 1.0L) * phi;
  return iv;
}

}  // namespace

Stats compute_stats(const std::vector<WindowRec>& windows,
                    const std::vector<int>& positions, const Config& cfg) {
  Stats s;
  long double count = 0.0L;
  long double count_raw = 0.0L;
  long double effort = 0.0L;
  long double effort_raw = 0.0L;
  long double declared_effort = 0.0L;
  std::vector<long double> ys;
  std::vector<long double> es;
  ys.reserve(positions.size());
  es.reserve(positions.size());
  for (int pos : positions) {
    if (pos < 0 || pos >= static_cast<int>(windows.size())) continue;
    const WindowRec& w = windows[static_cast<std::size_t>(pos)];
    if (!w.included()) continue;
    const long double wt = static_cast<long double>(w.weight);
    const long double e = static_cast<long double>(w.net_hours);
    const long double e_decl =
        static_cast<long double>(w.has_declaration ? w.net_hours : w.net_hours);
    count += wt * static_cast<long double>(w.count);
    count_raw += static_cast<long double>(w.count);
    effort += wt * e;
    effort_raw += e;
    declared_effort += wt * e_decl;
    ys.push_back(static_cast<long double>(w.count));
    es.push_back(e);
    if (w.count == 0.0) ++s.n_zero;
  }
  s.count = count;
  s.count_raw = count_raw;
  s.effort = effort;
  s.effort_raw = effort_raw;
  s.declared_effort = declared_effort;
  s.n_windows = static_cast<int>(positions.size());
  if (declared_effort != 0.0L) {
    s.effort_rel_error =
        std::fabs(effort - declared_effort) / std::fabs(declared_effort);
  }
  long double phi = 1.0L;
  if (cfg.dispersion == DispersionMode::Auto && es.size() >= 2 &&
      effort_raw > 0.0L && count_raw > 0.0L) {
    const long double rate = count_raw / effort_raw;
    long double pearson = 0.0L;
    int df = 0;
    for (std::size_t i = 0; i < es.size(); ++i) {
      const long double mu = rate * es[i];
      if (mu > 0.0L) {
        const long double r = ys[i] - mu;
        pearson += r * r / mu;
        ++df;
      }
    }
    if (df > 0) {
      phi = pearson / static_cast<long double>(df);
      if (!std::isfinite(static_cast<double>(phi)) || phi < 1.0L) phi = 1.0L;
      if (phi > cfg.max_phi) phi = cfg.max_phi;
    }
  }
  if (!(phi >= 1.0L)) phi = 1.0L;
  Stats out = interval_from_totals(count, effort, declared_effort, phi,
                                   s.n_windows, s.n_zero, cfg);
  out.count_raw = count_raw;
  out.effort_raw = effort_raw;
  return out;
}

Stats interval_from_totals(long double count, long double effort,
                           long double declared_effort, long double phi,
                           int n_windows, int n_zero, const Config& cfg) {
  Stats s;
  s.count = count;
  s.effort = effort;
  s.declared_effort = declared_effort;
  s.n_windows = n_windows;
  s.n_zero = n_zero;
  if (declared_effort != 0.0L) {
    s.effort_rel_error =
        std::fabs(effort - declared_effort) / std::fabs(declared_effort);
  }
  if (effort <= 0.0L || !std::isfinite(static_cast<double>(effort))) {
    s.ok = false;
    s.phi = 1.0L;
    return s;
  }
  s.cpue = count / effort;
  if (!(phi >= 1.0L)) phi = 1.0L;
  if (phi > cfg.max_phi) phi = cfg.max_phi;

  const Interval poisson = count_interval(count, 1.0L);
  const long double base_width = poisson.hi - poisson.lo;
  Interval iv = count_interval(count, phi);
  long double ratio =
      base_width > 0.0L ? (iv.hi - iv.lo) / base_width : 1.0L;
  if (ratio > cfg.max_width_ratio && phi > 1.0L) {
    long double lo = 1.0L;
    long double hi = phi;
    for (int it = 0; it < 22; ++it) {
      const long double mid = 0.5L * (lo + hi);
      const Interval mi = count_interval(count, mid);
      const long double mr =
          base_width > 0.0L ? (mi.hi - mi.lo) / base_width : 1.0L;
      if (mr <= cfg.max_width_ratio) {
        lo = mid;
      } else {
        hi = mid;
      }
    }
    phi = lo;
    iv = count_interval(count, phi);
    ratio = base_width > 0.0L ? (iv.hi - iv.lo) / base_width : 1.0L;
    if (ratio > cfg.max_width_ratio) {
      phi = 1.0L;
      iv = count_interval(count, phi);
      ratio = 1.0L;
    }
  }

  s.phi = phi;
  s.count_lo = iv.lo;
  s.count_hi = iv.hi;
  s.cpue_lo = iv.lo / effort;
  s.cpue_hi = iv.hi / effort;
  s.width = s.cpue_hi - s.cpue_lo;
  s.poisson_width = (poisson.hi - poisson.lo) / effort;
  s.width_ratio = ratio;
  s.ok = true;
  return s;
}

}  // namespace birdsum
