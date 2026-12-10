#pragma once

#include <cstdint>
#include <vector>

namespace gsb {

class DeterministicRng {
public:
    explicit DeterministicRng(uint64_t seed);
    uint64_t nextU64();
    double nextUniform();
    double nextNormal();

private:
    uint64_t state_;
    double spareNormal_ = 0.0;
    bool hasSpare_ = false;
};

double medianValue(std::vector<double> values);
double medianConst(const std::vector<double>& values);
double meanValue(const std::vector<double>& values);
double madScale(const std::vector<double>& values, double center);
double robustSigmaFromResiduals(const std::vector<double>& residuals);
double percentileNearestRank(std::vector<double> values, double probability);
double percentileLinear(const std::vector<double>& values, double probability);
double robustZ(double value, double center, double scale);
double robustZSigma(double value, double center, double robustSigma);
double pooledRepeatabilitySigma(const std::vector<std::vector<double>>& cells);

struct CellStat {
    int n = 0;
    double median = 0.0;
    double mad = 0.0;
    double sigma = 0.0;
    double mean = 0.0;
};

CellStat summarizeCell(const std::vector<double>& values);

}  // namespace gsb
