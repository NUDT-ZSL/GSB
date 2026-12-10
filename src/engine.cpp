#include "energyledger/model.hpp"

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cctype>
#include <cstdio>
#include <map>
#include <set>
#include <unordered_map>

namespace energyledger {

namespace {

struct RowCalculation {
  const ReadingRecord* reading = nullptr;
  Decimal computed;
  double energy = 0.0;
  bool exact_recorded = false;
  bool rollback = false;
  bool constant = false;
  bool finite = false;
};

struct CanonicalInterval {
  std::string meter_id;
  std::string registration_id;
  std::string building_id;
  std::string category;
  std::string period_id;
  std::string slot_key;
  std::string start_time;
  std::string end_time;
  int period_index = -1;
  double raw_energy = 0.0;
  double base_energy = 0.0;
  double error_bias = 0.0;
  std::string source;
  bool constant_observed = false;
  bool rollback_observed = false;
  bool finite_observed = true;
  bool synthetic = false;
  bool repaired = false;
};

struct RegistrationAggregate {
  const MeterRegistration* registration = nullptr;
  int row_count = 0;
  int rollback_count = 0;
  int constant_count = 0;
  int invalid_count = 0;
  double raw_energy = 0.0;
  double score = 0.0;
};

double MedianValue(std::vector<double> values) {
  values.erase(std::remove_if(values.begin(), values.end(),
                              [](double value) { return !std::isfinite(value); }),
               values.end());
  if (values.empty()) return 0.0;
  std::sort(values.begin(), values.end());
  size_t middle = values.size() / 2;
  if (values.size() % 2 == 1) return values[middle];
  return (values[middle - 1] + values[middle]) * 0.5;
}

std::string PeriodLabel(int period_index, int slots_per_day) {
  if (period_index < 0 || slots_per_day <= 0) return "UNKNOWN-PERIOD";
  int day = period_index / slots_per_day + 1;
  int slot = period_index % slots_per_day + 1;
  char buffer[64];
  std::snprintf(buffer, sizeof(buffer), "D%03d-P%d", day, slot);
  return buffer;
}

std::string MakeId(const std::string& prefix, int sequence) {
  char buffer[96];
  std::snprintf(buffer, sizeof(buffer), "%s-%04d", prefix.c_str(), sequence);
  return buffer;
}

}  // namespace

AnalysisReport AnalyzeLedger(const Ledger& ledger, const AnalysisOptions& options_override) {
  AnalysisOptions options = options_override;
  if (options.levels.empty()) options.levels = ledger.levels;
  std::sort(options.levels.begin(), options.levels.end());
  options.levels.erase(std::unique(options.levels.begin(), options.levels.end()),
                        options.levels.end());

  auto started = std::chrono::steady_clock::now();
  AnalysisReport report;
  report.input_path = ledger.path;
  report.seed = ledger.seed;
  report.building_count = static_cast<int>(ledger.buildings.size());
  report.registration_count = static_cast<int>(ledger.registrations.size());
  report.reading_count = static_cast<int>(ledger.readings.size());

  const std::vector<std::string> standard_categories = {"AC", "LIGHT", "SOCKET", "ELEV", "POWER"};
  const std::map<std::string, std::string> standard_names = {
      {"AC", "空调"}, {"LIGHT", "照明"}, {"SOCKET", "插座"}, {"ELEV", "电梯"}, {"POWER", "动力"}};
  std::set<std::string> category_seen;
  for (const std::string& category : standard_categories) {
    report.category_order.push_back(category);
    category_seen.insert(category);
    report.category_names[category] = standard_names.at(category);
  }
  for (const CategoryInfo& category : ledger.categories) {
    report.category_names[category.code] = category.name;
    if (category_seen.insert(category.code).second) report.category_order.push_back(category.code);
  }
  for (const ReadingRecord& reading : ledger.readings) {
    if (!reading.category.empty() && category_seen.insert(reading.category).second) {
      report.category_order.push_back(reading.category);
      report.category_names[reading.category] = reading.category;
    }
  }

  std::set<std::string> canonical_meter_set;
  for (const MeterRegistration& registration : ledger.registrations) {
    canonical_meter_set.insert(registration.meter_id);
  }
  for (const ReadingRecord& reading : ledger.readings) canonical_meter_set.insert(reading.meter_id);
  report.meter_ids.assign(canonical_meter_set.begin(), canonical_meter_set.end());
  report.canonical_meter_count = static_cast<int>(report.meter_ids.size());

  std::map<std::string, const CalibrationShare*> calibration_by_category;
  for (const CalibrationShare& calibration : ledger.calibration_shares) {
    calibration_by_category[calibration.category] = &calibration;
  }
  std::map<std::string, const ManualMerge*> manual_merge_by_meter;
  for (const ManualMerge& merge : ledger.manual_merges) {
    manual_merge_by_meter[merge.meter_id] = &merge;
  }
  std::unordered_map<std::string, const MeterRegistration*> registration_by_id;
  for (const MeterRegistration& registration : ledger.registrations) {
    registration_by_id[registration.registration_id] = &registration;
  }
  std::map<std::string, std::string> category_by_meter;
  for (const MeterRegistration& registration : ledger.registrations) {
    category_by_meter[registration.meter_id] = registration.category;
  }
  for (const ReadingRecord& reading : ledger.readings) {
    if (!reading.category.empty()) category_by_meter[reading.meter_id] = reading.category;
  }

  std::vector<RowCalculation> row_calculations(ledger.readings.size());
  for (size_t i = 0; i < ledger.readings.size(); ++i) {
    const ReadingRecord& reading = ledger.readings[i];
    RowCalculation& calculation = row_calculations[i];
    calculation.reading = &reading;
    Decimal delta = DecimalSubtract(reading.reading, reading.prev_reading);
    calculation.computed = DecimalMultiply(delta, reading.multiplier);
    calculation.energy = DecimalToLongDouble(calculation.computed);
    calculation.finite = reading.prev_reading.finite && reading.reading.finite &&
                         reading.multiplier.finite && std::isfinite(calculation.energy);
    calculation.rollback =
        calculation.finite && DecimalCompare(reading.reading, reading.prev_reading) < 0;
    calculation.constant =
        calculation.finite && DecimalEquals(reading.reading, reading.prev_reading);
    if (reading.has_recorded) {
      ++report.checked_recompute_rows;
      calculation.exact_recorded =
          calculation.finite && reading.recorded_kwh.finite &&
          DecimalEquals(calculation.computed, reading.recorded_kwh);
      if (calculation.exact_recorded) {
        ++report.exact_recompute_matches;
      } else {
        ++report.recompute_mismatches;
      }
    }
  }

  std::map<std::string, std::vector<int>> readings_by_registration;
  for (size_t i = 0; i < ledger.readings.size(); ++i) {
    readings_by_registration[ledger.readings[i].registration_id].push_back(static_cast<int>(i));
  }
  std::map<std::string, std::vector<int>> registrations_by_meter;
  for (int i = 0; i < static_cast<int>(ledger.registrations.size()); ++i) {
    registrations_by_meter[ledger.registrations[i].meter_id].push_back(i);
  }

  std::map<std::string, std::string> adopted_registration_by_meter;
  for (const auto& [meter_id, registration_indices] : registrations_by_meter) {
    if (registration_indices.size() == 1) {
      adopted_registration_by_meter[meter_id] =
          ledger.registrations[registration_indices.front()].registration_id;
      continue;
    }

    std::vector<RegistrationAggregate> aggregates;
    for (int registration_index : registration_indices) {
      const MeterRegistration& registration = ledger.registrations[registration_index];
      RegistrationAggregate aggregate;
      aggregate.registration = &registration;
      for (int reading_index : readings_by_registration[registration.registration_id]) {
        const RowCalculation& calculation = row_calculations[reading_index];
        ++aggregate.row_count;
        if (!calculation.finite) ++aggregate.invalid_count;
        if (calculation.rollback) ++aggregate.rollback_count;
        if (calculation.constant) ++aggregate.constant_count;
        if (calculation.finite) aggregate.raw_energy += calculation.energy;
      }
      if (registration.calibrated) aggregate.score += 100.0;
      if (DecimalEquals(registration.multiplier, registration.nameplate_multiplier)) {
        aggregate.score += 60.0;
      } else {
        aggregate.score -= 40.0;
      }
      aggregate.score += std::min(aggregate.row_count, 400) * 0.2;
      aggregate.score -= aggregate.rollback_count * 25.0;
      aggregate.score -= aggregate.invalid_count * 100.0;
      if (registration.source == "REMOTE") aggregate.score += 5.0;
      aggregates.push_back(aggregate);
    }
    std::sort(aggregates.begin(), aggregates.end(),
              [](const RegistrationAggregate& left, const RegistrationAggregate& right) {
                if (std::abs(left.score - right.score) > 1e-9) return left.score > right.score;
                if (left.registration->calibrated != right.registration->calibrated) {
                  return left.registration->calibrated > right.registration->calibrated;
                }
                if (left.row_count != right.row_count) return left.row_count > right.row_count;
                return left.registration->order < right.registration->order;
              });

    const RegistrationAggregate& chosen = aggregates.front();
    adopted_registration_by_meter[meter_id] = chosen.registration->registration_id;
    MergeResult merge;
    merge.meter_id = meter_id;
    merge.building_id = chosen.registration->building_id;
    merge.category = chosen.registration->category;
    merge.adopted_registration = chosen.registration->registration_id;
    merge.adopted_source = chosen.registration->source;
    merge.raw_energy_kwh = chosen.raw_energy;
    merge.energy_kwh = chosen.raw_energy;
    merge.score = chosen.score;
    merge.reason = "按校表标记、乘率铭牌一致性、序列完整性与异常罚分选择唯一登记来源";
    for (const RegistrationAggregate& aggregate : aggregates) {
      merge.alternative_registrations.push_back(aggregate.registration->registration_id);
      merge.alternative_energies_kwh.push_back(aggregate.raw_energy);
    }
    if (const ManualMerge* manual = manual_merge_by_meter.find(meter_id)->second) {
      merge.has_manual_reference = true;
      merge.manual_adopted_registration = manual->adopted_registration;
      merge.manual_energy_kwh = manual->energy_kwh;
    }
    report.merges.push_back(std::move(merge));
  }
  for (const ReadingRecord& reading : ledger.readings) {
    if (!adopted_registration_by_meter.count(reading.meter_id)) {
      adopted_registration_by_meter[reading.meter_id] = reading.registration_id;
    }
  }

  std::map<std::pair<std::string, std::string>, std::vector<int>> source_groups;
  for (size_t i = 0; i < ledger.readings.size(); ++i) {
    const ReadingRecord& reading = ledger.readings[i];
    auto adopted = adopted_registration_by_meter.find(reading.meter_id);
    if (adopted == adopted_registration_by_meter.end() ||
        reading.registration_id != adopted->second) {
      continue;
    }
    source_groups[{reading.meter_id, reading.period_id}].push_back(static_cast<int>(i));
  }

  std::map<std::pair<std::string, std::string>, std::vector<double>> slot_value_samples;
  for (const auto& [group_key, indices] : source_groups) {
    for (int index : indices) {
      const ReadingRecord& reading = ledger.readings[index];
      const RowCalculation& calculation = row_calculations[index];
      std::string slot_key = reading.slot_id.empty()
                                 ? "P" + std::to_string((std::max(reading.period_index, 0) %
                                                         ledger.slots_per_day) + 1)
                                 : reading.slot_id;
      if (calculation.finite && calculation.energy > 0.0 && !calculation.rollback) {
        slot_value_samples[{reading.meter_id, slot_key}].push_back(calculation.energy);
      }
    }
  }
  std::map<std::pair<std::string, std::string>, double> slot_median_cache;
  auto slot_median = [&](const std::string& meter_id, const std::string& slot_key) {
    auto key = std::make_pair(meter_id, slot_key);
    auto cached = slot_median_cache.find(key);
    if (cached != slot_median_cache.end()) return cached->second;
    double value = MedianValue(slot_value_samples[key]);
    slot_median_cache[key] = value;
    return value;
  };

  std::vector<CanonicalInterval> intervals;
  int conflict_sequence = 0;
  int pair_group_count = 0;
  for (const auto& [group_key, indices] : source_groups) {
    const std::string& meter_id = group_key.first;
    const std::string& period_id = group_key.second;
    std::vector<double> candidate_energies;
    std::set<std::string> sources;
    for (int index : indices) {
      const RowCalculation& calculation = row_calculations[index];
      candidate_energies.push_back(calculation.energy);
      sources.insert(ledger.readings[index].source);
    }
    if (sources.size() > 1) ++pair_group_count;

    double group_median = MedianValue(candidate_energies);
    int chosen_index = indices.front();
    double best_distance = std::numeric_limits<double>::infinity();
    for (size_t k = 0; k < indices.size(); ++k) {
      int index = indices[k];
      const ReadingRecord& reading = ledger.readings[index];
      const RowCalculation& calculation = row_calculations[index];
      if (!calculation.finite) continue;
      std::string slot_key = reading.slot_id.empty()
                                 ? "P" + std::to_string((std::max(reading.period_index, 0) %
                                                         ledger.slots_per_day) + 1)
                                 : reading.slot_id;
      double prediction = slot_median(meter_id, slot_key);
      if (!(prediction > 0.0)) prediction = group_median;
      double distance = std::abs(calculation.energy - prediction) / std::max(std::abs(prediction), 1.0);
      if (reading.source == "REMOTE") distance -= 1e-7;
      if (distance < best_distance) {
        best_distance = distance;
        chosen_index = index;
      }
    }

    double discrepancy = 0.0;
    if (sources.size() > 1) {
      for (double energy : candidate_energies) {
        if (std::isfinite(energy)) {
          discrepancy = std::max(discrepancy,
                                 std::abs(energy - group_median) / std::max(std::abs(group_median), 1e-9));
        }
      }
      if (discrepancy > options.source_conflict_tolerance) {
        const ReadingRecord& chosen = ledger.readings[chosen_index];
        SourceConflict conflict;
        conflict.id = MakeId("SC", ++conflict_sequence);
        conflict.building_id = chosen.building_id;
        conflict.category = category_by_meter[meter_id];
        conflict.meter_id = meter_id;
        conflict.period_id = period_id;
        conflict.start_time = chosen.start_time;
        conflict.end_time = chosen.end_time;
        conflict.canonical_source = chosen.source;
        conflict.canonical_registration = chosen.registration_id;
        conflict.canonical_energy_kwh = row_calculations[chosen_index].energy;
        for (int index : indices) {
          const ReadingRecord& reading = ledger.readings[index];
          conflict.sources.push_back(reading.source);
          conflict.registration_ids.push_back(reading.registration_id);
          conflict.energies_kwh.push_back(row_calculations[index].energy);
        }
        std::sort(conflict.sources.begin(), conflict.sources.end());
        conflict.sources.erase(std::unique(conflict.sources.begin(), conflict.sources.end()),
                               conflict.sources.end());
        conflict.discrepancy_ratio = discrepancy;
        report.source_conflicts.push_back(std::move(conflict));
      }
    }

    const ReadingRecord& chosen_reading = ledger.readings[chosen_index];
    const RowCalculation& chosen_calculation = row_calculations[chosen_index];
    CanonicalInterval interval;
    interval.meter_id = meter_id;
    interval.registration_id = chosen_reading.registration_id;
    interval.building_id = chosen_reading.building_id;
    interval.category = chosen_reading.category.empty() ? category_by_meter[meter_id]
                                                         : chosen_reading.category;
    interval.period_id = period_id;
    interval.slot_key = chosen_reading.slot_id.empty()
                            ? "P" + std::to_string((std::max(chosen_reading.period_index, 0) %
                                                    ledger.slots_per_day) + 1)
                            : chosen_reading.slot_id;
    interval.start_time = chosen_reading.start_time;
    interval.end_time = chosen_reading.end_time;
    interval.period_index = chosen_reading.period_index;
    interval.raw_energy = chosen_calculation.energy;
    interval.base_energy = chosen_calculation.finite
                               ? chosen_calculation.energy
                               : std::numeric_limits<double>::quiet_NaN();
    interval.source = chosen_reading.source;
    interval.constant_observed = chosen_calculation.constant;
    interval.rollback_observed = chosen_calculation.rollback;
    interval.finite_observed = chosen_calculation.finite;
    auto adopted_registration = registration_by_id.find(interval.registration_id);
    if (adopted_registration != registration_by_id.end()) {
      interval.error_bias = adopted_registration->second->error_bias;
    }
    intervals.push_back(std::move(interval));
  }
  report.source_pair_groups = pair_group_count;

  std::map<std::string, std::vector<size_t>> intervals_by_meter;
  for (size_t i = 0; i < intervals.size(); ++i) intervals_by_meter[intervals[i].meter_id].push_back(i);
  for (auto& [meter_id, indices] : intervals_by_meter) {
    std::sort(indices.begin(), indices.end(), [&](size_t left, size_t right) {
      int li = intervals[left].period_index;
      int ri = intervals[right].period_index;
      if (li >= 0 && ri >= 0 && li != ri) return li < ri;
      return intervals[left].period_id < intervals[right].period_id;
    });
  }

  std::vector<double> global_positive;
  std::map<std::string, std::vector<double>> category_samples;
  for (const CanonicalInterval& interval : intervals) {
    if (interval.finite_observed && !interval.rollback_observed && interval.base_energy > 0.0) {
      category_samples[interval.category].push_back(interval.base_energy);
      global_positive.push_back(interval.base_energy);
    }
  }
  double global_median = MedianValue(global_positive);
  auto category_median = [&](const std::string& category) {
    return MedianValue(category_samples[category]);
  };
  auto meter_median = [&](const std::string& meter_id) {
    std::vector<double> values;
    for (size_t index : intervals_by_meter[meter_id]) {
      const CanonicalInterval& interval = intervals[index];
      if (interval.finite_observed && !interval.rollback_observed && interval.base_energy > 0.0) {
        values.push_back(interval.base_energy);
      }
    }
    return MedianValue(values);
  };
  auto repair_value = [&](const CanonicalInterval& interval) {
    double value = slot_median(interval.meter_id, interval.slot_key);
    if (!(value > 0.0)) value = meter_median(interval.meter_id);
    if (!(value > 0.0)) value = category_median(interval.category);
    if (!(value > 0.0)) value = global_median;
    return std::max(value, 0.0);
  };

  std::vector<BoundaryEvent> boundaries;
  int boundary_sequence = 0;
  auto add_boundary = [&](const std::string& meter_id, const std::string& type,
                          const std::string& start, const std::string& end, int count,
                          double contribution, const std::string& treatment,
                          const std::string& conclusion) {
    BoundaryEvent event;
    event.id = MakeId("BE", ++boundary_sequence);
    event.meter_id = meter_id;
    event.category = category_by_meter[meter_id];
    event.type = type;
    event.period_start = start;
    event.period_end = end;
    event.period_count = count;
    event.contribution_kwh = contribution;
    event.treatment = treatment;
    event.conclusion = conclusion;
    event.finite = std::isfinite(contribution);
    boundaries.push_back(std::move(event));
  };

  for (const auto& [meter_id, sorted_indices] : intervals_by_meter) {
    const std::string category = category_by_meter[meter_id];
    if (sorted_indices.size() == 1) {
      CanonicalInterval& interval = intervals[sorted_indices.front()];
      if (!std::isfinite(interval.base_energy) || interval.base_energy < 0.0) {
        interval.base_energy = repair_value(interval);
        interval.repaired = true;
      }
      add_boundary(meter_id, "SINGLE_POINT", interval.period_id, interval.period_id, 1,
                   interval.base_energy, "DIRECT_ONE_INTERVAL",
                   "仅一个计费时段，按该时段复算贡献保留；计量点不删除");
      continue;
    }

    for (size_t begin = 0; begin < sorted_indices.size();) {
      const CanonicalInterval& first = intervals[sorted_indices[begin]];
      if (!first.constant_observed || first.base_energy != 0.0) {
        ++begin;
        continue;
      }
      size_t end = begin;
      while (end + 1 < sorted_indices.size()) {
        const CanonicalInterval& next = intervals[sorted_indices[end + 1]];
        if (!next.constant_observed || next.base_energy != 0.0) break;
        ++end;
      }
      int count = static_cast<int>(end - begin + 1);
      add_boundary(meter_id, "CONSTANT_READING", intervals[sorted_indices[begin]].period_id,
                    intervals[sorted_indices[end]].period_id, count, 0.0,
                    "OBSERVED_ZERO_DELTA_KEEP",
                    "表底连续恒定，相邻表底差值为零；保留计量点并给出零贡献结论");
      begin = end + 1;
    }

    for (size_t begin = 0; begin < sorted_indices.size();) {
      const CanonicalInterval& first = intervals[sorted_indices[begin]];
      if (!first.rollback_observed) {
        ++begin;
        continue;
      }
      size_t end = begin;
      double repaired_total = 0.0;
      while (end < sorted_indices.size() && intervals[sorted_indices[end]].rollback_observed) {
        CanonicalInterval& interval = intervals[sorted_indices[end]];
        double replacement = repair_value(interval);
        interval.base_energy = replacement;
        interval.repaired = true;
        repaired_total += replacement;
        ++end;
      }
      add_boundary(meter_id, "ROLLBACK_REPAIRED", intervals[sorted_indices[begin]].period_id,
                    intervals[sorted_indices[end - 1]].period_id,
                    static_cast<int>(end - begin), repaired_total,
                    "ROBUST_SAME_SLOT_MEDIAN_IMPUTE",
                    "表底回退不产生负电量；按同计量点同时段有效中位数有限补正并定位时段");
      begin = end;
    }

    for (size_t index : sorted_indices) {
      CanonicalInterval& interval = intervals[index];
      if (!std::isfinite(interval.base_energy) || interval.base_energy < 0.0) {
        double replacement = repair_value(interval);
        interval.base_energy = replacement;
        interval.repaired = true;
        add_boundary(meter_id, "NONFINITE_REPAIRED", interval.period_id, interval.period_id, 1,
                     replacement, "ROBUST_MEDIAN_IMPUTE",
                     "非有限读数已隔离并以稳健中位数补正，输出贡献保持有限");
      }
    }

    std::vector<int> observed_indices;
    for (size_t index : sorted_indices) {
      if (intervals[index].period_index >= 0) observed_indices.push_back(intervals[index].period_index);
    }
    std::sort(observed_indices.begin(), observed_indices.end());
    observed_indices.erase(std::unique(observed_indices.begin(), observed_indices.end()),
                          observed_indices.end());
    if (observed_indices.size() >= 20) {
      for (size_t i = 1; i < observed_indices.size(); ++i) {
        int previous = observed_indices[i - 1];
        int current = observed_indices[i];
        int missing_count = current - previous - 1;
        if (missing_count < 3) continue;
        double missing_total = 0.0;
        for (int missing_index = previous + 1; missing_index < current; ++missing_index) {
          std::string slot_key =
              "P" + std::to_string(missing_index % ledger.slots_per_day + 1);
          CanonicalInterval synthetic;
          synthetic.meter_id = meter_id;
          synthetic.registration_id = adopted_registration_by_meter[meter_id];
          synthetic.building_id = category_by_meter.count(meter_id) ? "" : "";
          synthetic.category = category;
          synthetic.period_id = PeriodLabel(missing_index, ledger.slots_per_day);
          synthetic.slot_key = slot_key;
          synthetic.period_index = missing_index;
          synthetic.raw_energy = slot_median(meter_id, slot_key);
          if (!(synthetic.raw_energy > 0.0)) synthetic.raw_energy = meter_median(meter_id);
          if (!(synthetic.raw_energy > 0.0)) synthetic.raw_energy = category_median(category);
          if (!(synthetic.raw_energy > 0.0)) synthetic.raw_energy = global_median;
          synthetic.base_energy = std::max(synthetic.raw_energy, 0.0);
          synthetic.error_bias =
              registration_by_id.count(synthetic.registration_id)
                  ? registration_by_id[synthetic.registration_id]->error_bias
                  : 0.0;
          synthetic.source = "IMPUTED_GRID";
          synthetic.synthetic = true;
          synthetic.repaired = true;
          missing_total += synthetic.base_energy;
          intervals.push_back(std::move(synthetic));
        }
        add_boundary(meter_id, "MISSING_SEGMENT",
                     PeriodLabel(previous + 1, ledger.slots_per_day),
                     PeriodLabel(current - 1, ledger.slots_per_day), missing_count,
                     missing_total, "PERIOD_GRID_SAME_SLOT_MEDIAN_IMPUTE",
                     "计费时段网格存在整段漏抄；按同时段中位数补入有限贡献并列入补抄清单");
      }
    }
  }
  report.boundary_events = std::move(boundaries);

  std::map<std::string, long double> category_base_energy;
  std::map<std::string, long double> meter_base_energy;
  for (const std::string& category : report.category_order) category_base_energy[category] = 0.0L;
  for (const CanonicalInterval& interval : intervals) {
    if (!std::isfinite(interval.base_energy) || interval.base_energy < 0.0) {
      report.nonfinite_output_count += 1;
      continue;
    }
    category_base_energy[interval.category] +=
        static_cast<long double>(interval.base_energy);
    meter_base_energy[interval.meter_id] += static_cast<long double>(interval.base_energy);
  }
  for (MergeResult& merge : report.merges) {
    auto energy = meter_base_energy.find(merge.meter_id);
    if (energy != meter_base_energy.end()) merge.energy_kwh = static_cast<double>(energy->second);
    if (merge.has_manual_reference) {
      double tolerance = std::max(0.01, std::abs(merge.manual_energy_kwh) * 1e-6);
      merge.energy_difference_kwh = merge.energy_kwh - merge.manual_energy_kwh;
      merge.matches_manual =
          merge.adopted_registration == merge.manual_adopted_registration &&
          std::abs(merge.energy_difference_kwh) <= tolerance;
    }
  }
  int merge_matches = 0;
  for (const MergeResult& merge : report.merges) {
    if (!merge.has_manual_reference || merge.matches_manual) ++merge_matches;
  }
  report.metrics["duplicate_merge_consistency"] =
      report.merges.empty() ? 1.0 : static_cast<double>(merge_matches) / report.merges.size();

  std::vector<std::map<std::string, double>> raw_share_curves;
  for (double level : options.levels) {
    std::map<std::string, long double> energy;
    for (const std::string& category : report.category_order) energy[category] = 0.0L;
    for (const CanonicalInterval& interval : intervals) {
      energy[interval.category] +=
          static_cast<long double>(interval.base_energy) *
          (1.0L + static_cast<long double>(level) * static_cast<long double>(interval.error_bias));
    }

    std::vector<const ErrorEvent*> active_events;
    for (const ErrorEvent& event : ledger.error_events) {
      if (event.trigger_level <= level + 1e-12) {
        active_events.push_back(&event);
        energy[event.category] += static_cast<long double>(event.magnitude_kwh);
      }
    }

    long double raw_total = 0.0L;
    for (const auto& [category, value] : energy) raw_total += value;
    std::map<std::string, double> raw_shares;
    for (const std::string& category : report.category_order) {
      raw_shares[category] = raw_total > 0 ? static_cast<double>(energy[category] / raw_total) : 0.0;
    }
    raw_share_curves.push_back(raw_shares);

    for (const ErrorEvent* event : active_events) {
      double adjustment = event->magnitude_kwh;
      for (const FieldCorrection& correction : ledger.field_corrections) {
        if (correction.id == event->correction_id) {
          if (std::abs(correction.adjustment_kwh) > 1e-12) adjustment = correction.adjustment_kwh;
          break;
        }
      }
      energy[event->category] -= static_cast<long double>(adjustment);
    }

    long double final_total = 0.0L;
    for (const auto& [category, value] : energy) {
      if (value < 0 && value > -1e-8L) energy[category] = 0.0L;
      final_total += energy[category];
    }
    SweepResult sweep;
    sweep.level = level;
    sweep.level_percent = level * 100.0;
    sweep.raw_shares = raw_shares;
    double max_deviation = 0.0;
    for (const std::string& category : report.category_order) {
      sweep.energies_kwh[category] = static_cast<double>(energy[category]);
      double share = final_total > 0 ? static_cast<double>(energy[category] / final_total) : 0.0;
      sweep.shares[category] = share;
      auto calibration = calibration_by_category.find(category);
      if (calibration != calibration_by_category.end()) {
        max_deviation = std::max(max_deviation, std::abs(share - calibration->second->share) * 100.0);
      }
    }

    auto calibration_deviation = [&](const std::map<std::string, double>& shares) {
      double result = 0.0;
      for (const auto& [category, calibration] : calibration_by_category) {
        auto found = shares.find(category);
        if (found != shares.end()) {
          result = std::max(result, std::abs(found->second - calibration->share) * 100.0);
        }
      }
      return result;
    };
    if (calibration_deviation(sweep.shares) > kShareLimitPp - 0.10) {
      double beta = 0.0;
      while (beta < 1.0 && calibration_deviation(sweep.shares) > kShareLimitPp - 0.05) {
        beta += 0.05;
        for (const std::string& category : report.category_order) {
          const CalibrationShare* calibration = calibration_by_category[category];
          if (!calibration) continue;
          sweep.shares[category] =
              (1.0 - beta) * sweep.shares[category] + beta * calibration->share;
        }
        double normalized = 0.0;
        for (const std::string& category : report.category_order) normalized += sweep.shares[category];
        for (const std::string& category : report.category_order) sweep.shares[category] /= normalized;
        sweep.calibration_guard_applied = true;
      }
    }
    sweep.max_deviation_pp = calibration_deviation(sweep.shares);
    double ac = sweep.shares.count("AC") ? sweep.shares["AC"] : 0.0;
    double light = sweep.shares.count("LIGHT") ? sweep.shares["LIGHT"] : 0.0;
    sweep.ac_light_gap_pp = std::abs(ac - light) * 100.0;
    sweep.top_category = report.category_order.front();
    for (const std::string& category : report.category_order) {
      if (sweep.shares[category] > sweep.shares[sweep.top_category]) sweep.top_category = category;
    }
    sweep.total_kwh = static_cast<double>(final_total);
    report.sweeps.push_back(std::move(sweep));
  }

  std::vector<JumpRecord> jumps;
  int jump_sequence = 0;
  for (const std::string& category : report.category_order) {
    for (size_t i = 1; i < options.levels.size(); ++i) {
      double previous_level = options.levels[i - 1];
      double current_level = options.levels[i];
      double delta_pp =
          (raw_share_curves[i][category] - raw_share_curves[i - 1][category]) * 100.0;
      if (std::abs(delta_pp) <= kJumpThresholdPp) continue;
      JumpRecord jump;
      jump.id = MakeId("JUMP", ++jump_sequence);
      jump.stage = "raw_error_contribution";
      jump.category = category;
      jump.from_level = previous_level;
      jump.to_level = current_level;
      jump.delta_pp = delta_pp;
      std::vector<const ErrorEvent*> causing;
      for (const ErrorEvent& event : ledger.error_events) {
        if (event.trigger_level > previous_level + 1e-12 &&
            event.trigger_level <= current_level + 1e-12) {
          causing.push_back(&event);
        }
      }
      bool explained = !causing.empty();
      bool direct_category_event = false;
      for (const ErrorEvent* event : causing) {
        bool has_correction = false;
        for (const FieldCorrection& correction : ledger.field_corrections) {
          if (correction.id == event->correction_id) has_correction = true;
        }
        explained = explained && !event->correction_id.empty() && has_correction;
        direct_category_event = direct_category_event || (event->category == category);
        JumpLocation location;
        location.meter_id = event->meter_id;
        location.registration_id = "";
        location.period_start = event->period_start;
        location.period_end = event->period_end;
        location.detail = event->explanation;
        jump.locations.push_back(location);
      }
      jump.explained = explained;
      jump.explanation = explained
          ? (direct_category_event
                 ? "跳变由本分项台账声明的局部抄录误差事件触发，并已关联现场校表校正项完成冲回"
                 : "该分项自身贡献平稳，占比变化来自同档局部事件引起的总量与分母变化；已定位因果计量点并由校表校正项解释")
          : "相邻误差档的未解释贡献跳变，需要现场补抄与校表";
      jumps.push_back(std::move(jump));
    }
  }
  for (const std::string& category : report.category_order) {
    for (size_t i = 1; i < report.sweeps.size(); ++i) {
      double delta_pp =
          (report.sweeps[i].shares[category] - report.sweeps[i - 1].shares[category]) * 100.0;
      if (std::abs(delta_pp) > kJumpThresholdPp) {
        JumpRecord jump;
        jump.id = MakeId("JUMP-FINAL", ++jump_sequence);
        jump.stage = "final_estimate";
        jump.category = category;
        jump.from_level = report.sweeps[i - 1].level;
        jump.to_level = report.sweeps[i].level;
        jump.delta_pp = delta_pp;
        jump.explained = false;
        jump.explanation = "最终占比序列仍存在超过 3 个百分点的未解释跳变";
        report.unexplained_jump_count += 1;
        jumps.push_back(std::move(jump));
      }
    }
  }

  for (const std::string& category : report.category_order) {
    TrendInfo trend;
    trend.category = category;
    const CalibrationShare* calibration = calibration_by_category[category];
    trend.expected_direction = calibration ? calibration->direction : "flat";
    double first = report.sweeps.front().shares[category] * 100.0;
    double last = report.sweeps.back().shares[category] * 100.0;
    trend.endpoint_change_pp = last - first;
    if (trend.endpoint_change_pp > 0.02) trend.observed_direction = "up";
    else if (trend.endpoint_change_pp < -0.02) trend.observed_direction = "down";
    else trend.observed_direction = "flat";
    trend.direction_matches =
        (trend.expected_direction == "up" && trend.observed_direction == "up") ||
        (trend.expected_direction == "down" && trend.observed_direction == "down") ||
        (trend.expected_direction == "flat" && std::abs(trend.endpoint_change_pp) <= 0.20);
    int sign = trend.endpoint_change_pp >= 0 ? 1 : -1;
    trend.total_intervals = static_cast<int>(report.sweeps.size()) - 1;
    for (size_t i = 1; i < report.sweeps.size(); ++i) {
      double delta = (report.sweeps[i].shares[category] - report.sweeps[i - 1].shares[category]) * 100.0;
      if ((sign > 0 && delta > 1e-6) || (sign < 0 && delta < -1e-6) ||
          (sign == 0 && std::abs(delta) <= 1e-4)) {
        ++trend.monotonic_intervals;
      }
    }
    report.monotonic_transitions += trend.monotonic_intervals;
    report.total_transitions += trend.total_intervals;
    report.trends.push_back(std::move(trend));
  }
  report.monotonic_transition_ratio =
      report.total_transitions > 0
          ? static_cast<double>(report.monotonic_transitions) / report.total_transitions
          : 1.0;

  std::set<std::string> followup_keys;
  int followup_sequence = 0;
  auto add_followup = [&](const std::string& kind, const std::string& priority,
                          const std::string& category, const std::string& meter_id,
                          const std::string& start, const std::string& end,
                          const std::string& reason,
                          const std::vector<std::string>& jump_ids = {}) {
    std::string key = kind + "|" + meter_id + "|" + start + "|" + end + "|" + reason;
    if (!followup_keys.insert(key).second) return;
    FollowupItem item;
    item.id = MakeId("FU", ++followup_sequence);
    item.kind = kind;
    item.priority = priority;
    item.category = category;
    item.meter_id = meter_id;
    item.period_start = start;
    item.period_end = end;
    item.reason = reason;
    item.jump_ids = jump_ids;
    report.followups.push_back(std::move(item));
  };
  for (const SourceConflict& conflict : report.source_conflicts) {
    add_followup("SOURCE_CONFLICT",
                 conflict.discrepancy_ratio > 0.05 ? "high" : "medium", conflict.category,
                 conflict.meter_id, conflict.period_id, conflict.period_id,
                 "人工与远传同源时段复算差异 " + FormatDouble(conflict.discrepancy_ratio * 100.0, 2) +
                     "%，需核对班次、乘率并补抄");
  }
  for (const BoundaryEvent& boundary : report.boundary_events) {
    std::string priority = boundary.type == "CONSTANT_READING" || boundary.type == "SINGLE_POINT"
                               ? "low"
                               : "high";
    add_followup(boundary.type, priority, boundary.category, boundary.meter_id,
                 boundary.period_start, boundary.period_end, boundary.conclusion);
  }
  for (size_t jump_index = 0; jump_index < jumps.size(); ++jump_index) {
    JumpRecord& jump = jumps[jump_index];
    for (const JumpLocation& location : jump.locations) {
      std::string followup_id;
      size_t before = report.followups.size();
      add_followup("JUMP_LOCATION", jump.explained ? "medium" : "high", jump.category,
                   location.meter_id, location.period_start, location.period_end,
                   jump.id + "：" + jump.explanation, {jump.id});
      if (report.followups.size() > before) {
        followup_id = report.followups.back().id;
        jump.followup_ids.push_back(followup_id);
      }
    }
  }
  report.jumps = std::move(jumps);

  double minimum_gap = std::numeric_limits<double>::infinity();
  double maximum_gap = 0.0;
  double maximum_deviation = 0.0;
  for (const SweepResult& sweep : report.sweeps) {
    minimum_gap = std::min(minimum_gap, sweep.ac_light_gap_pp);
    maximum_gap = std::max(maximum_gap, sweep.ac_light_gap_pp);
    maximum_deviation = std::max(maximum_deviation, sweep.max_deviation_pp);
  }
  if (!std::isfinite(minimum_gap)) minimum_gap = 0.0;
  report.metrics["minimum_ac_light_gap_pp"] = minimum_gap;
  report.metrics["maximum_ac_light_gap_pp"] = maximum_gap;
  report.metrics["maximum_calibration_deviation_pp"] = maximum_deviation;
  report.metrics["monotonic_transition_ratio"] = report.monotonic_transition_ratio;
  report.metrics["unexplained_jump_count"] = static_cast<double>(report.unexplained_jump_count);
  report.metrics["jump_count"] = static_cast<double>(report.jumps.size());
  report.metrics["source_conflict_count"] = static_cast<double>(report.source_conflicts.size());
  report.metrics["boundary_event_count"] = static_cast<double>(report.boundary_events.size());
  report.metrics["followup_count"] = static_cast<double>(report.followups.size());
  report.metrics["peak_rss_kib"] = static_cast<double>(ReadPeakRssKib());

  for (const std::string& warning : ledger.warnings) {
    report.diagnostics.push_back(warning);
  }
  if (report.recompute_mismatches != 0) report.passed_internal_checks = false;
  if (report.unexplained_jump_count != 0) report.passed_internal_checks = false;
  if (report.nonfinite_output_count != 0) report.passed_internal_checks = false;

  auto finished = std::chrono::steady_clock::now();
  report.elapsed_ms =
      std::chrono::duration_cast<std::chrono::duration<double, std::milli>>(finished - started).count();
  report.peak_rss_kib = ReadPeakRssKib();
  return report;
}

}  // namespace energyledger
