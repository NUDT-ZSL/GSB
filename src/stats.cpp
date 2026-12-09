#include "acoustic/stats.hpp"
#include "acoustic/types.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <fstream>
#include <sstream>

namespace acoustic {

double clampDouble(double value, double low, double high) {
  return std::max(low, std::min(high, value));
}

double quantileLinear(const std::vector<double>& sorted_values, double probability) {
  if (sorted_values.empty()) return 0.0;
  if (sorted_values.size() == 1) return sorted_values.front();
  double position = clampDouble(probability, 0.0, 1.0) *
                    static_cast<double>(sorted_values.size() - 1);
  size_t lower = static_cast<size_t>(std::floor(position));
  size_t upper = static_cast<size_t>(std::ceil(position));
  if (lower == upper) return sorted_values[lower];
  double fraction = position - static_cast<double>(lower);
  return sorted_values[lower] * (1.0 - fraction) +
         sorted_values[upper] * fraction;
}

double medianDouble(std::vector<double> values) {
  if (values.empty()) return 0.0;
  std::sort(values.begin(), values.end());
  size_t middle = values.size() / 2;
  if (values.size() % 2 == 1) return values[middle];
  return 0.5 * (values[middle - 1] + values[middle]);
}

long long monotonicMedian(const std::vector<long long>& values) {
  if (values.empty()) return 0;
  std::vector<long long> sorted = values;
  std::sort(sorted.begin(), sorted.end());
  return sorted[sorted.size() / 2];
}

long long peakRssKb() {
  std::ifstream status("/proc/self/status");
  std::string line;
  while (std::getline(status, line)) {
    if (line.rfind("VmHWM:", 0) == 0) {
      std::istringstream stream(line.substr(6));
      long long value = 0;
      std::string unit;
      stream >> value >> unit;
      return value;
    }
  }
  return 0;
}

double logistic(double value) {
  if (value >= 0.0) {
    double exp_value = std::exp(-value);
    return 1.0 / (1.0 + exp_value);
  }
  double exp_value = std::exp(value);
  return exp_value / (1.0 + exp_value);
}

double robustMean(const std::vector<double>& values) {
  if (values.empty()) return 0.0;
  double sum = 0.0;
  for (double value : values) sum += value;
  return sum / static_cast<double>(values.size());
}

double standardDeviation(const std::vector<double>& values, double mean) {
  if (values.size() < 2) return 0.0;
  double sum_squares = 0.0;
  for (double value : values) {
    double delta = value - mean;
    sum_squares += delta * delta;
  }
  return std::sqrt(sum_squares / static_cast<double>(values.size() - 1));
}

QuantileReport makeQuantileReport(std::vector<double> values, const std::string& note) {
  QuantileReport report;
  report.sample_size = values.size();
  report.note = note;
  if (values.empty()) {
    report.defined = false;
    return report;
  }
  std::sort(values.begin(), values.end());
  report.defined = true;
  report.q05 = quantileLinear(values, 0.05);
  report.q25 = quantileLinear(values, 0.25);
  report.q50 = quantileLinear(values, 0.50);
  report.q75 = quantileLinear(values, 0.75);
  report.q95 = quantileLinear(values, 0.95);
  return report;
}

namespace {

double binomialLogLikelihood(double probability, double rare, double total) {
  double p = clampDouble(probability, 1e-10, 1.0 - 1e-10);
  double y = clampDouble(rare, 0.0, total);
  double failures = std::max(0.0, total - y);
  return y * std::log(p) + failures * std::log1p(-p);
}

void sumRange(const std::vector<double>& y, const std::vector<double>& n,
              size_t begin, size_t end, double& sum_y, double& sum_n) {
  sum_y = 0.0;
  sum_n = 0.0;
  for (size_t i = begin; i < end; ++i) {
    sum_y += y[i];
    sum_n += n[i];
  }
}

}  // namespace

BinomialStepResult findPersistentStep(const std::vector<int>& rounds,
                                     const std::vector<double>& y,
                                     const std::vector<double>& n,
                                     int minimum_pre_rounds,
                                     int minimum_post_rounds,
                                     double minimum_effect,
                                     double minimum_gain) {
  BinomialStepResult best;
  const size_t count = rounds.size();
  if (count < static_cast<size_t>(minimum_pre_rounds + minimum_post_rounds)) {
    return best;
  }
  double total_y = 0.0;
  double total_n = 0.0;
  for (size_t i = 0; i < count; ++i) {
    total_y += y[i];
    total_n += n[i];
  }
  if (total_n <= kRatioEpsilon || total_y < 0.0) return best;
  double null_rate = clampDouble(total_y / total_n, 1e-10, 1.0 - 1e-10);
  double null_ll = binomialLogLikelihood(null_rate, total_y, total_n);

  for (size_t split = static_cast<size_t>(minimum_pre_rounds);
       split + static_cast<size_t>(minimum_post_rounds) <= count; ++split) {
    double pre_y, pre_n, post_y, post_n;
    sumRange(y, n, 0, split, pre_y, pre_n);
    sumRange(y, n, split, count, post_y, post_n);
    if (pre_n <= kRatioEpsilon || post_n <= kRatioEpsilon) continue;
    double pre_rate = clampDouble(pre_y / pre_n, 1e-10, 1.0 - 1e-10);
    double post_rate = clampDouble(post_y / post_n, 1e-10, 1.0 - 1e-10);
    double effect = post_rate - pre_rate;
    if (effect < minimum_effect) continue;
    double gain = 2.0 * (binomialLogLikelihood(pre_rate, pre_y, pre_n) +
                         binomialLogLikelihood(post_rate, post_y, post_n) - null_ll);
    if (gain < minimum_gain) continue;
    if (!best.valid || gain > best.likelihood_gain) {
      best.valid = true;
      best.first_round = rounds[split];
      best.null_rate = null_rate;
      best.pre_rate = pre_rate;
      best.post_rate = post_rate;
      best.effect = effect;
      best.likelihood_gain = gain;
      best.pre_rounds = static_cast<int>(split);
      best.post_rounds = static_cast<int>(count - split);
    }
  }
  return best;
}

}  // namespace acoustic
