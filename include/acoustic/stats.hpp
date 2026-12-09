#pragma once

#include <cstddef>
#include <vector>

namespace acoustic {

double clampDouble(double value, double low, double high);
double quantileLinear(const std::vector<double>& sorted_values, double probability);
double medianDouble(std::vector<double> values);
long long monotonicMedian(const std::vector<long long>& values);
long long peakRssKb();
double logistic(double value);
double robustMean(const std::vector<double>& values);
double standardDeviation(const std::vector<double>& values, double mean);

struct BinomialStepResult {
  bool valid = false;
  int first_round = 0;
  double null_rate = 0.0;
  double pre_rate = 0.0;
  double post_rate = 0.0;
  double effect = 0.0;
  double likelihood_gain = 0.0;
  int pre_rounds = 0;
  int post_rounds = 0;
};

// Observations are aligned by round index 0..rounds-1.  y and n may be
// fractional calibrated counts; n must be positive for measurable rounds.
BinomialStepResult findPersistentStep(const std::vector<int>& rounds,
                                     const std::vector<double>& y,
                                     const std::vector<double>& n,
                                     int minimum_pre_rounds = 2,
                                     int minimum_post_rounds = 2,
                                     double minimum_effect = 0.008,
                                     double minimum_gain = 18.0);

}  // namespace acoustic
