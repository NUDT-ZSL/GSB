#include "stats.hpp"

#include <algorithm>
#include <cmath>
#include <numeric>

namespace gsb {

constexpr double kPi = 3.1415926535897932384626433832795;

DeterministicRng::DeterministicRng(uint64_t seed) : state_(seed == 0 ? 0x9e3779b97f4a7c15ULL : seed) {}

uint64_t DeterministicRng::nextU64() {
    uint64_t z = (state_ += 0x9e3779b97f4a7c15ULL);
    z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
    z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
    return z ^ (z >> 31);
}

double DeterministicRng::nextUniform() {
    return static_cast<double>(nextU64() >> 11) * (1.0 / 9007199254740992.0);
}

double DeterministicRng::nextNormal() {
    if (hasSpare_) {
        hasSpare_ = false;
        return spareNormal_;
    }
    double u1 = std::max(nextUniform(), 1e-12);
    double u2 = nextUniform();
    double radius = std::sqrt(-2.0 * std::log(u1));
    double angle = 2.0 * kPi * u2;
    spareNormal_ = radius * std::sin(angle);
    hasSpare_ = true;
    return radius * std::cos(angle);
}

double medianValue(std::vector<double> values) {
    if (values.empty()) return 0.0;
    std::sort(values.begin(), values.end());
    size_t mid = values.size() / 2;
    if (values.size() % 2 == 1) return values[mid];
    return 0.5 * (values[mid - 1] + values[mid]);
}

double medianConst(const std::vector<double>& values) {
    std::vector<double> copy = values;
    return medianValue(std::move(copy));
}

double meanValue(const std::vector<double>& values) {
    if (values.empty()) return 0.0;
    double sum = 0.0;
    for (double value : values) sum += value;
    return sum / static_cast<double>(values.size());
}

double madScale(const std::vector<double>& values, double center) {
    if (values.empty()) return 0.0;
    std::vector<double> deviations;
    deviations.reserve(values.size());
    for (double value : values) deviations.push_back(std::fabs(value - center));
    double mad = medianValue(std::move(deviations));
    return 1.4826 * mad;
}

double robustSigmaFromResiduals(const std::vector<double>& residuals) {
    if (residuals.empty()) return 0.0;
    std::vector<double> absolute;
    absolute.reserve(residuals.size());
    for (double residual : residuals) absolute.push_back(std::fabs(residual));
    return 1.4826 * medianValue(std::move(absolute));
}

double percentileNearestRank(std::vector<double> values, double probability) {
    if (values.empty()) return 0.0;
    std::sort(values.begin(), values.end());
    double rank = std::ceil(probability * static_cast<double>(values.size()));
    size_t index = static_cast<size_t>(std::max(1.0, rank)) - 1;
    index = std::min(index, values.size() - 1);
    return values[index];
}

double percentileLinear(const std::vector<double>& values, double probability) {
    if (values.empty()) return 0.0;
    std::vector<double> sorted = values;
    std::sort(sorted.begin(), sorted.end());
    if (sorted.size() == 1) return sorted[0];
    double position = probability * static_cast<double>(sorted.size() - 1);
    size_t lower = static_cast<size_t>(std::floor(position));
    size_t upper = static_cast<size_t>(std::ceil(position));
    double fraction = position - static_cast<double>(lower);
    return sorted[lower] + fraction * (sorted[upper] - sorted[lower]);
}

double robustZ(double value, double center, double scale) {
    if (scale <= 1e-12) return 0.0;
    return 0.6745 * (value - center) / scale;
}

double robustZSigma(double value, double center, double robustSigma) {
    if (robustSigma <= 1e-12) return 0.0;
    return (value - center) / robustSigma;
}

double pooledRepeatabilitySigma(const std::vector<std::vector<double>>& cells) {
    std::vector<double> residuals;
    std::vector<double> rangeEstimates;
    for (const std::vector<double>& readings : cells) {
        if (readings.empty()) continue;
        double center = meanValue(readings);
        for (double value : readings) residuals.push_back(value - center);
        if (readings.size() >= 2) {
            double low = *std::min_element(readings.begin(), readings.end());
            double high = *std::max_element(readings.begin(), readings.end());
            double d2;
            switch (readings.size()) {
                case 2: d2 = 1.128; break;
                case 3: d2 = 1.693; break;
                case 4: d2 = 2.059; break;
                case 5: d2 = 2.326; break;
                default: d2 = 2.534; break;
            }
            rangeEstimates.push_back((high - low) / d2);
        }
    }
    if (residuals.size() >= 4) {
        double center = medianValue(residuals);
        std::vector<double> absolute;
        absolute.reserve(residuals.size());
        for (double residual : residuals) absolute.push_back(std::fabs(residual - center));
        double madScale = 1.4826 * medianValue(std::move(absolute));
        if (madScale > 1e-9) return madScale;
    }
    if (!rangeEstimates.empty()) {
        double estimate = medianValue(std::move(rangeEstimates));
        if (estimate > 1e-9) return estimate;
    }
    return robustSigmaFromResiduals(residuals);
}

CellStat summarizeCell(const std::vector<double>& values) {
    CellStat stat;
    stat.n = static_cast<int>(values.size());
    if (values.empty()) return stat;
    stat.mean = meanValue(values);
    stat.median = medianConst(values);
    stat.sigma = madScale(values, stat.median);
    stat.mad = stat.sigma / 1.4826;
    if (stat.sigma <= 1e-9) {
        double variance = 0.0;
        for (double value : values) variance += (value - stat.mean) * (value - stat.mean);
        stat.sigma = std::sqrt(variance / static_cast<double>(values.size()));
    }
    return stat;
}

}  // namespace gsb
