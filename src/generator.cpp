#include "energyledger/model.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <map>
#include <sstream>
#include <vector>

namespace energyledger {

namespace fs = std::filesystem;

namespace {

uint64_t SplitMix64(uint64_t& state) {
  uint64_t z = (state += 0x9e3779b97f4a7c15ULL);
  z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
  z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
  return z ^ (z >> 31);
}

uint64_t Hash64(uint64_t value) {
  uint64_t z = value + 0x9e3779b97f4a7c15ULL;
  z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
  z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
  return z ^ (z >> 31);
}

std::string DateAdd(const std::string& start, int offset) {
  int year = std::stoi(start.substr(0, 4));
  int month = std::stoi(start.substr(5, 2));
  int day = std::stoi(start.substr(8, 2));
  static const int month_days[] = {31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
  day += offset;
  while (true) {
    int dimension = month_days[month - 1];
    if (month == 2 && ((year % 4 == 0 && year % 100 != 0) || year % 400 == 0)) ++dimension;
    if (day <= dimension) break;
    day -= dimension;
    ++month;
    if (month > 12) {
      month = 1;
      ++year;
    }
  }
  char buffer[16];
  std::snprintf(buffer, sizeof(buffer), "%04d-%02d-%02d", year, month, day);
  return buffer;
}

struct SlotDefinition {
  std::string id;
  std::string start;
  std::string end;
  int end_day_offset;
};

const std::vector<SlotDefinition>& Slots() {
  static const std::vector<SlotDefinition> slots = {
      {"P1", "00:00", "07:00", 0},
      {"P2", "07:00", "12:00", 0},
      {"P3", "12:00", "18:00", 0},
      {"P4", "18:00", "24:00", 1},
  };
  return slots;
}

struct CategoryGenerationSpec {
  std::string code;
  std::string chinese;
  std::vector<int> multipliers;
  int delta_low;
  int delta_high;
  double error_bias;
  std::string direction;
  std::array<double, 4> slot_factors;
};

const std::map<std::string, CategoryGenerationSpec>& CategorySpecs() {
  static const std::map<std::string, CategoryGenerationSpec> specs = {
      {"AC", {"AC", "空调", {20, 40, 100}, 6, 18, 0.30, "up", {0.55, 1.00, 1.25, 0.90}}},
      {"LIGHT", {"LIGHT", "照明", {5, 10, 20}, 8, 24, -0.35, "down", {0.25, 1.15, 0.80, 1.35}}},
      {"SOCKET", {"SOCKET", "插座", {1, 2, 5, 10}, 20, 80, 0.24, "up", {0.45, 0.90, 1.10, 1.00}}},
      {"ELEV", {"ELEV", "电梯", {20, 40}, 4, 12, -0.18, "down", {0.20, 1.20, 1.00, 1.10}}},
      {"POWER", {"POWER", "动力", {40, 80, 160}, 3, 10, 0.22, "up", {0.90, 1.00, 1.05, 1.00}}},
  };
  return specs;
}

struct ReadingLine {
  std::string building;
  std::string meter;
  std::string registration;
  std::string category;
  std::string floor;
  std::string period;
  std::string slot;
  std::string start_time;
  std::string end_time;
  int index = 0;
  long long previous_reading = 0;
  std::string reading_raw;
  long long reading = 0;
  long long multiplier = 1;
  std::string recorded_raw;
  long long recorded_kwh = 0;
  bool has_recorded = true;
  std::string shift;
  std::string crew;
  std::string source;
  std::string quality = "ok";
};

void WriteReading(std::ofstream& output, const ReadingLine& reading) {
  output << "@reading building=" << reading.building << " meter=" << reading.meter
         << " registration=" << reading.registration << " category=" << reading.category
         << " floor=" << reading.floor << " period=" << reading.period << " slot=" << reading.slot
         << " start=" << reading.start_time << " end=" << reading.end_time
         << " index=" << reading.index << " prev=" << reading.previous_reading;
  if (!reading.reading_raw.empty()) {
    output << " reading=" << reading.reading_raw;
  } else {
    output << " reading=" << reading.reading;
  }
  output << " multiplier=" << reading.multiplier;
  if (reading.has_recorded) {
    if (!reading.recorded_raw.empty()) output << " recorded_kwh=" << reading.recorded_raw;
    else output << " recorded_kwh=" << reading.recorded_kwh;
  }
  output << " shift=" << reading.shift << " crew=" << reading.crew
         << " source=" << reading.source << " quality=" << reading.quality << '\n';
}

std::string PeriodId(int index, int slots_per_day) {
  int day = index / slots_per_day + 1;
  int slot = index % slots_per_day + 1;
  char buffer[32];
  std::snprintf(buffer, sizeof(buffer), "D%03d-P%d", day, slot);
  return buffer;
}

std::pair<std::string, std::string> PeriodTimes(const std::string& start_date, int index,
                                                 int slots_per_day) {
  const auto& slots = Slots();
  int day = index / slots_per_day;
  int slot_index = index % slots_per_day;
  const SlotDefinition& slot = slots[slot_index];
  std::string date = DateAdd(start_date, day);
  std::string start = date + "T" + slot.start;
  std::string end_date = DateAdd(start_date, day + slot.end_day_offset);
  std::string end = end_date + "T" + slot.end;
  if (slot.end == "24:00") end = end_date + "T00:00";
  return {start, end};
}

std::string JsonString(const std::string& value) {
  std::string result = "\"";
  result += JsonEscape(value);
  result += '"';
  return result;
}

}  // namespace

void GenerateCorpus(const GenerateOptions& options) {
  fs::create_directories(options.out_dir);
  const std::string ledger_path = options.out_dir + "/ledger.txt";
  std::ofstream ledger(ledger_path, std::ios::binary | std::ios::trunc);
  if (!ledger) throw std::runtime_error("cannot write ledger: " + ledger_path);

  uint64_t rng_state = options.seed ^ 0x123456789abcdef0ULL;
  auto random_int = [&](int low, int high) {
    return low + static_cast<int>(SplitMix64(rng_state) % static_cast<uint64_t>(high - low + 1));
  };

  const int days = options.days;
  const int slots_per_day = options.slots_per_day;
  const int period_count = days * slots_per_day;
  const std::string start_date = "2026-07-01";
  const std::vector<std::string> category_order = {"AC", "LIGHT", "SOCKET", "ELEV", "POWER"};

  ledger << "# Energy Ledger Text (ELT1) deterministic quarterly building ledger\n";
  ledger << "# Generated by energy_ledger generate-corpus; do not edit for acceptance.\n";
  ledger << "@meta schema=" << kSchema << " seed=" << options.seed
         << " quarter=2026Q3 quarter_start=" << start_date << " period_days=" << days
         << " slots_per_day=" << slots_per_day
         << " error_model=interval_signed_coefficient levels=0.005,0.010,0.020,0.040,0.060,0.080\n";
  for (int building_index = 0; building_index < std::max(1, options.buildings); ++building_index) {
    ledger << "@building id=B" << std::setw(2) << std::setfill('0') << building_index + 1
           << " name=办公楼" << (building_index + 1) << " floors=12\n";
  }
  for (const std::string& code : category_order) {
    ledger << "@category code=" << code << " name=" << CategorySpecs().at(code).chinese << '\n';
  }

  std::map<std::string, long long> truth_energy;
  std::vector<std::string> pair_truth_json;
  std::vector<std::string> merge_truth_json;
  std::vector<std::string> boundary_truth_json;
  struct TruthMerge {
    std::string building;
    std::string meter;
    std::string registration;
    std::string source;
    std::string category;
    long long energy;
  };
  std::vector<TruthMerge> truth_merges;
  int meter_sequence = 0;

  std::vector<int> weights = {14, 12, 10, 7, 5};
  std::vector<int> counts;
  int assigned = 0;
  for (size_t i = 0; i < category_order.size(); ++i) {
    int count = std::max(1, options.regular_meters * weights[i] / 48);
    counts.push_back(count);
    assigned += count;
  }
  counts[0] += std::max(0, options.regular_meters - assigned);

  for (int building_index = 0; building_index < std::max(1, options.buildings); ++building_index) {
    std::string building =
        std::string("B") + (building_index < 9 ? "0" : "") + std::to_string(building_index + 1);
    for (size_t category_index = 0; category_index < category_order.size(); ++category_index) {
      const std::string& code = category_order[category_index];
      const CategoryGenerationSpec& spec = CategorySpecs().at(code);
      for (int meter_index = 1; meter_index <= counts[category_index]; ++meter_index) {
        ++meter_sequence;
        std::string meter = "M-" + building + "-" + code + "-" +
                            (meter_index < 10 ? "0" : "") + std::to_string(meter_index);
        std::string registration = "REG-" + meter;
        int multiplier = spec.multipliers[random_int(0, static_cast<int>(spec.multipliers.size()) - 1)];
        int floor = (meter_sequence % 12) + 1;
        ledger << "@meter registration=" << registration << " meter=" << meter
               << " building=" << building << " category=" << code << " floor=" << floor
               << " name=" << spec.chinese << "分项计量点-" << meter_index
               << " multiplier=" << multiplier << " nameplate_multiplier=" << multiplier
               << " source=MIXED shift=ROTATING error_bias=" << FormatDouble(spec.error_bias, 2)
               << " calibrated=false\n";

        long long cursor = 1000000LL + meter_sequence * 100000LL + meter_index * 1000LL;
        for (int index = 0; index < period_count; ++index) {
          int day = index / slots_per_day;
          int slot = index % slots_per_day;
          uint64_t hash = Hash64(options.seed + static_cast<uint64_t>(meter_sequence) * 1000003ULL +
                                 static_cast<uint64_t>(index) * 97ULL);
          int bucket = static_cast<int>(hash % 10000);
          bool weekend = (day % 7 >= 5);
          double profile = spec.slot_factors[slot] * (weekend ? (code == "POWER" ? 0.85 : 0.55) : 1.0);
          int base_delta = random_int(spec.delta_low, spec.delta_high);
          int delta = std::max(1, static_cast<int>(std::llround(
                                        base_delta * profile * (0.90 + (hash % 200) / 1000.0))));
          long long energy = 1LL * delta * multiplier;
          auto [start_time, end_time] = PeriodTimes(start_date, index, slots_per_day);
          std::string period = PeriodId(index, slots_per_day);
          std::string slot_id = Slots()[slot].id;
          std::string shift = slot == 0 ? "SHIFT_C" : (slot <= 2 ? "SHIFT_A" : "SHIFT_B");
          std::string crew = "CREW-" + std::string(1, static_cast<char>('A' + (meter_sequence % 3)));

          if (bucket < 35) {
            bool conflict = (hash % 3 != 0);
            std::string good_source = ((hash >> 8) & 1ULL) ? "REMOTE" : "MANUAL";
            std::string bad_source = good_source == "REMOTE" ? "MANUAL" : "REMOTE";
            int bad_delta = delta;
            double discrepancy = 0.0;
            if (conflict) {
              discrepancy = 0.08 + (hash % 80) / 1000.0;
              int rounded_delta =
                  std::max(1, static_cast<int>(std::llround(delta * (1.0 + discrepancy))));
              bad_delta = std::max(delta + 1, rounded_delta);
            }
            ReadingLine good;
            good.building = building; good.meter = meter; good.registration = registration;
            good.category = code; good.floor = std::to_string(floor); good.period = period;
            good.slot = slot_id; good.start_time = start_time; good.end_time = end_time;
            good.index = index; good.previous_reading = cursor; good.reading = cursor + delta;
            good.multiplier = multiplier; good.recorded_kwh = energy;
            good.shift = shift; good.crew = crew; good.source = good_source; good.quality = "ok";
            WriteReading(ledger, good);
            long long bad_energy = 1LL * bad_delta * multiplier;
            ReadingLine bad;
            bad = good;
            bad.reading = cursor + bad_delta;
            bad.recorded_kwh = bad_energy;
            bad.source = bad_source;
            bad.quality = conflict ? "transcription_difference" : "ok";
            WriteReading(ledger, bad);
            if (conflict) {
              discrepancy =
                  std::abs(static_cast<double>(bad_energy) - static_cast<double>(energy)) /
                  std::max(static_cast<double>(bad_energy + energy), 1.0);
            }
            truth_energy[code] += energy;
            std::ostringstream pair;
            pair << "{\"building_id\":" << JsonString(building)
                 << ",\"meter_id\":" << JsonString(meter)
                 << ",\"period_id\":" << JsonString(period)
                 << ",\"conflict\":" << (conflict ? "true" : "false")
                 << ",\"true_energy_kwh\":" << energy
                 << ",\"discrepancy_ratio\":" << FormatDouble(discrepancy, 6) << "}";
            pair_truth_json.push_back(pair.str());
            cursor += delta;
          } else {
            std::string source = ((hash >> 16) % 100 < 60) ? "REMOTE" : "MANUAL";
            ReadingLine reading;
            reading.building = building; reading.meter = meter; reading.registration = registration;
            reading.category = code; reading.floor = std::to_string(floor); reading.period = period;
            reading.slot = slot_id; reading.start_time = start_time; reading.end_time = end_time;
            reading.index = index; reading.previous_reading = cursor; reading.reading = cursor + delta;
            reading.multiplier = multiplier; reading.recorded_kwh = energy;
            reading.shift = shift; reading.crew = crew; reading.source = source;
            WriteReading(ledger, reading);
            cursor += delta;
            truth_energy[code] += energy;
          }
        }
      }
    }

    if (building_index != 0) continue;

    auto write_special_meter = [&](const std::string& meter, const std::string& code,
                                   int multiplier, double bias, bool calibrated = false) {
      std::string registration = "REG-" + meter;
      ledger << "@meter registration=" << registration << " meter=" << meter
             << " building=" << building << " category=" << code << " floor=1"
             << " name=边界专项-" << meter << " multiplier=" << multiplier
             << " nameplate_multiplier=" << multiplier << " source=REMOTE shift=ROTATING"
             << " error_bias=" << FormatDouble(bias, 2)
             << " calibrated=" << (calibrated ? "true" : "false") << '\n';
      return registration;
    };

    // Constant whole-meter register.
    {
      std::string meter = "M-" + building + "-AC-CONST";
      std::string registration = write_special_meter(meter, "AC", 100, 0.30);
      long long base = 250000;
      for (int index = 0; index < period_count; ++index) {
        auto [start_time, end_time] = PeriodTimes(start_date, index, slots_per_day);
        ReadingLine reading;
        reading.building = building; reading.meter = meter; reading.registration = registration;
        reading.category = "AC"; reading.floor = "1"; reading.period = PeriodId(index, slots_per_day);
        reading.slot = Slots()[index % slots_per_day].id;
        reading.start_time = start_time; reading.end_time = end_time; reading.index = index;
        reading.previous_reading = base; reading.reading = base; reading.multiplier = 100;
        reading.recorded_kwh = 0; reading.shift = "SHIFT_C"; reading.crew = "CREW-C";
        reading.source = "REMOTE";
        WriteReading(ledger, reading);
      }
      boundary_truth_json.push_back("{\"meter_id\":" + JsonString(meter) +
                                    ",\"type\":\"CONSTANT_READING\",\"period_start\":\"D001-P1\","
                                    "\"period_end\":\"D" + std::to_string(days) + "-P4\",\"count\":" +
                                    std::to_string(period_count) + ",\"contribution_kwh\":0}");
    }

    // Embedded constant segment in an otherwise normal lighting meter.
    {
      std::string meter = "M-" + building + "-LIGHT-CONST";
      std::string registration = write_special_meter(meter, "LIGHT", 20, -0.35);
      long long cursor = 320000;
      const int constant_begin = 19 * slots_per_day;
      const int constant_end = 22 * slots_per_day + 3;
      long long segment_truth = 0;
      for (int index = 0; index < period_count; ++index) {
        int slot = index % slots_per_day;
        const CategoryGenerationSpec& spec = CategorySpecs().at("LIGHT");
        int delta = std::max(1, random_int(spec.delta_low, spec.delta_high));
        if (index >= constant_begin && index <= constant_end) delta = 0;
        long long energy = 1LL * delta * 20;
        segment_truth += energy;
        auto [start_time, end_time] = PeriodTimes(start_date, index, slots_per_day);
        ReadingLine reading;
        reading.building = building; reading.meter = meter; reading.registration = registration;
        reading.category = "LIGHT"; reading.floor = "2"; reading.period = PeriodId(index, slots_per_day);
        reading.slot = Slots()[slot].id; reading.start_time = start_time; reading.end_time = end_time;
        reading.index = index; reading.previous_reading = cursor; reading.reading = cursor + delta;
        reading.multiplier = 20; reading.recorded_kwh = energy;
        reading.shift = slot == 0 ? "SHIFT_C" : "SHIFT_A"; reading.crew = "CREW-A";
        reading.source = index % 2 ? "MANUAL" : "REMOTE";
        WriteReading(ledger, reading);
        cursor += delta;
      }
      truth_energy["LIGHT"] += segment_truth;
      boundary_truth_json.push_back("{\"meter_id\":" + JsonString(meter) +
                                    ",\"type\":\"CONSTANT_READING\",\"period_start\":\"D020-P1\","
                                    "\"period_end\":\"D023-P4\",\"count\":16,\"contribution_kwh\":0}");
    }

    // Rollback segment with negative raw recomputation.
    {
      std::string meter = "M-" + building + "-SOCKET-ROLLBACK";
      std::string registration = write_special_meter(meter, "SOCKET", 10, 0.08);
      long long cursor = 410000;
      const int rollback_begin = 39 * slots_per_day;
      const int rollback_end = 40 * slots_per_day + 1;
      long long truth_total = 0;
      for (int index = 0; index < period_count; ++index) {
        int slot = index % slots_per_day;
        const CategoryGenerationSpec& spec = CategorySpecs().at("SOCKET");
        int intended_delta = std::max(1, random_int(spec.delta_low, spec.delta_high));
        long long intended_energy = 1LL * intended_delta * 10;
        truth_total += intended_energy;
        auto [start_time, end_time] = PeriodTimes(start_date, index, slots_per_day);
        ReadingLine reading;
        reading.building = building; reading.meter = meter; reading.registration = registration;
        reading.category = "SOCKET"; reading.floor = "4"; reading.period = PeriodId(index, slots_per_day);
        reading.slot = Slots()[slot].id; reading.start_time = start_time; reading.end_time = end_time;
        reading.index = index; reading.multiplier = 10;
        reading.shift = "SHIFT_A"; reading.crew = "CREW-B"; reading.source = "MANUAL";
        if (index >= rollback_begin && index <= rollback_end) {
          int rollback_units = random_int(20, 80);
          reading.previous_reading = cursor;
          reading.reading = cursor - rollback_units;
          reading.recorded_kwh = -1LL * rollback_units * 10;
          reading.quality = "meter_rollback";
        } else {
          reading.previous_reading = cursor;
          reading.reading = cursor + intended_delta;
          reading.recorded_kwh = intended_energy;
          cursor += intended_delta;
        }
        WriteReading(ledger, reading);
      }
      truth_energy["SOCKET"] += truth_total;
      boundary_truth_json.push_back("{\"meter_id\":" + JsonString(meter) +
                                    ",\"type\":\"ROLLBACK_REPAIRED\",\"period_start\":\"D040-P1\","
                                    "\"period_end\":\"D041-P2\",\"count\":6}");
    }

    // Whole missing segment: no reading rows for 18 grid periods.
    {
      std::string meter = "M-" + building + "-ELEV-GAP";
      std::string registration = write_special_meter(meter, "ELEV", 40, -0.18);
      long long cursor = 520000;
      const int gap_begin = 49 * slots_per_day;
      const int gap_end = 53 * slots_per_day + 1;
      long long truth_total = 0;
      for (int index = 0; index < period_count; ++index) {
        int slot = index % slots_per_day;
        const CategoryGenerationSpec& spec = CategorySpecs().at("ELEV");
        int delta = std::max(1, random_int(spec.delta_low, spec.delta_high));
        long long energy = 1LL * delta * 40;
        truth_total += energy;
        cursor += delta;
        if (index >= gap_begin && index <= gap_end) continue;
        auto [start_time, end_time] = PeriodTimes(start_date, index, slots_per_day);
        ReadingLine reading;
        reading.building = building; reading.meter = meter; reading.registration = registration;
        reading.category = "ELEV"; reading.floor = "6"; reading.period = PeriodId(index, slots_per_day);
        reading.slot = Slots()[slot].id; reading.start_time = start_time; reading.end_time = end_time;
        reading.index = index; reading.previous_reading = cursor - delta;
        reading.reading = cursor; reading.multiplier = 40; reading.recorded_kwh = energy;
        reading.shift = "SHIFT_A"; reading.crew = "CREW-E"; reading.source = "REMOTE";
        WriteReading(ledger, reading);
      }
      truth_energy["ELEV"] += truth_total;
      boundary_truth_json.push_back("{\"meter_id\":" + JsonString(meter) +
                                    ",\"type\":\"MISSING_SEGMENT\",\"period_start\":\"D050-P1\","
                                    "\"period_end\":\"D054-P2\",\"count\":18}");
    }

    // Single-point meter.
    {
      std::string meter = "M-" + building + "-POWER-ONE";
      std::string registration = write_special_meter(meter, "POWER", 80, 0.22);
      auto [start_time, end_time] = PeriodTimes(start_date, 0, slots_per_day);
      ReadingLine reading;
      reading.building = building; reading.meter = meter; reading.registration = registration;
      reading.category = "POWER"; reading.floor = "8"; reading.period = "D001-P1";
      reading.slot = "P1"; reading.start_time = start_time; reading.end_time = end_time;
      reading.index = 0; reading.previous_reading = 300000; reading.reading = 300005;
      reading.multiplier = 80; reading.recorded_kwh = 400;
      reading.shift = "SHIFT_C"; reading.crew = "CREW-P"; reading.source = "MANUAL";
      WriteReading(ledger, reading);
      truth_energy["POWER"] += 400;
      boundary_truth_json.push_back("{\"meter_id\":" + JsonString(meter) +
                                    ",\"type\":\"SINGLE_POINT\",\"period_start\":\"D001-P1\","
                                    "\"period_end\":\"D001-P1\",\"count\":1,\"contribution_kwh\":400}");
    }

    // Jump-bearing power meter, including one non-finite raw row.
    std::string jump_meter = "M-" + building + "-POWER-JUMP";
    {
      std::string registration = write_special_meter(jump_meter, "POWER", 160, 0.22);
      long long cursor = 610000;
      const int invalid_index = 25 * slots_per_day;
      long long truth_total = 0;
      for (int index = 0; index < period_count; ++index) {
        int slot = index % slots_per_day;
        const CategoryGenerationSpec& spec = CategorySpecs().at("POWER");
        int delta = std::max(1, random_int(spec.delta_low, spec.delta_high));
        long long energy = 1LL * delta * 160;
        truth_total += energy;
        auto [start_time, end_time] = PeriodTimes(start_date, index, slots_per_day);
        ReadingLine reading;
        reading.building = building; reading.meter = jump_meter; reading.registration = registration;
        reading.category = "POWER"; reading.floor = "9"; reading.period = PeriodId(index, slots_per_day);
        reading.slot = Slots()[slot].id; reading.start_time = start_time; reading.end_time = end_time;
        reading.index = index; reading.previous_reading = cursor; reading.multiplier = 160;
        reading.shift = slot == 0 ? "SHIFT_C" : "SHIFT_B"; reading.crew = "CREW-P";
        reading.source = index % 3 == 0 ? "MANUAL" : "REMOTE";
        if (index == invalid_index) {
          reading.reading_raw = "nan";
          reading.has_recorded = false;
          reading.quality = "invalid_numeric";
        } else {
          reading.reading = cursor + delta;
          reading.recorded_kwh = energy;
          cursor += delta;
        }
        WriteReading(ledger, reading);
      }
      truth_energy["POWER"] += truth_total;
      boundary_truth_json.push_back("{\"meter_id\":" + JsonString(jump_meter) +
                                    ",\"type\":\"NONFINITE_REPAIRED\",\"period_start\":\"D026-P1\","
                                    "\"period_end\":\"D026-P1\",\"count\":1}");
    }

    // Five duplicate registrations with conflicting readings and multipliers.
    struct DuplicateSpec {
      std::string code;
      int correct_multiplier;
      int wrong_multiplier;
    };
    const std::vector<DuplicateSpec> duplicate_specs = {
        {"AC", 40, 10}, {"LIGHT", 20, 5}, {"SOCKET", 10, 2}, {"ELEV", 40, 20}, {"POWER", 80, 40}};
    std::ofstream manual_csv(options.out_dir + "/manual_allocation.csv", std::ios::binary | std::ios::trunc);
    manual_csv << "meter_id,adopted_registration,energy_kwh,source,category,accounting_basis\n";
    for (const DuplicateSpec& duplicate : duplicate_specs) {
      std::string meter = "M-" + building + "-DUP-" + duplicate.code;
      std::string correct_registration = "REG-" + meter + "-B";
      std::string wrong_registration = "REG-" + meter + "-A";
      const CategoryGenerationSpec& spec = CategorySpecs().at(duplicate.code);
      ledger << "@meter registration=" << wrong_registration << " meter=" << meter
             << " building=" << building << " category=" << duplicate.code << " floor=10"
             << " name=重复登记-旧口径 source=MANUAL shift=SHIFT_A error_bias="
             << FormatDouble(spec.error_bias, 2) << " multiplier=" << duplicate.wrong_multiplier
             << " nameplate_multiplier=" << duplicate.correct_multiplier << " calibrated=false\n";
      ledger << "@meter registration=" << correct_registration << " meter=" << meter
             << " building=" << building << " category=" << duplicate.code << " floor=10"
             << " name=重复登记-校表口径 source=REMOTE shift=SHIFT_B error_bias="
             << FormatDouble(spec.error_bias, 2) << " multiplier=" << duplicate.correct_multiplier
             << " nameplate_multiplier=" << duplicate.correct_multiplier << " calibrated=true\n";

      const int duplicate_periods = 36 * slots_per_day;
      long long correct_total = 0;
      long long wrong_total = 0;
      long long correct_cursor = 700000 + duplicate.correct_multiplier * 1000;
      long long wrong_cursor = 720000 + duplicate.wrong_multiplier * 1000;
      for (int index = 0; index < duplicate_periods; ++index) {
        int slot = index % slots_per_day;
        int delta = std::max(1, random_int(spec.delta_low, spec.delta_high));
        auto [start_time, end_time] = PeriodTimes(start_date, index, slots_per_day);
        std::string period = PeriodId(index, slots_per_day);
        ReadingLine correct;
        correct.building = building; correct.meter = meter; correct.registration = correct_registration;
        correct.category = duplicate.code; correct.floor = "10"; correct.period = period;
        correct.slot = Slots()[slot].id; correct.start_time = start_time; correct.end_time = end_time;
        correct.index = index; correct.previous_reading = correct_cursor;
        correct.reading = correct_cursor + delta; correct.multiplier = duplicate.correct_multiplier;
        correct.recorded_kwh = 1LL * delta * duplicate.correct_multiplier;
        correct.shift = "SHIFT_B"; correct.crew = "CREW-DUP"; correct.source = "REMOTE";
        WriteReading(ledger, correct);
        correct_cursor += delta;
        correct_total += correct.recorded_kwh;

        ReadingLine wrong = correct;
        wrong.registration = wrong_registration;
        wrong.previous_reading = wrong_cursor;
        wrong.reading = wrong_cursor + delta;
        wrong.multiplier = duplicate.wrong_multiplier;
        wrong.recorded_kwh = 1LL * delta * duplicate.wrong_multiplier;
        wrong.shift = "SHIFT_A"; wrong.source = "MANUAL"; wrong.quality = "duplicate_conflict";
        WriteReading(ledger, wrong);
        wrong_cursor += delta;
        wrong_total += wrong.recorded_kwh;
      }
      truth_energy[duplicate.code] += correct_total;
      TruthMerge truth_merge{building, meter, correct_registration, "REMOTE", duplicate.code,
                            correct_total};
      truth_merges.push_back(truth_merge);
      std::ostringstream merge_json;
      merge_json << "{\"building_id\":" << JsonString(building)
                 << ",\"meter_id\":" << JsonString(meter)
                 << ",\"adopted_registration\":" << JsonString(correct_registration)
                 << ",\"source\":\"REMOTE\",\"category\":" << JsonString(duplicate.code)
                 << ",\"energy_kwh\":" << correct_total
                 << ",\"alternative_registration\":" << JsonString(wrong_registration)
                 << ",\"alternative_energy_kwh\":" << wrong_total << "}";
      merge_truth_json.push_back(merge_json.str());
      manual_csv << meter << ',' << correct_registration << ',' << correct_total
                 << ",REMOTE," << duplicate.code << ",field_calibrated_nameplate\n";
      ledger << "@manual-merge meter=" << meter << " adopted=" << correct_registration
             << " energy_kwh=" << correct_total << " source=REMOTE"
             << " reason=field_calibrated_nameplate_and_complete_sequence\n";
    }
    manual_csv.close();

    long long power_truth = truth_energy["POWER"];
    long long jump_magnitude = std::max(100000LL, static_cast<long long>(std::llround(power_truth * 0.42)));
    ledger << "@error-event id=EV-JUMP-POWER meter=" << jump_meter
           << " category=POWER start_period=D060-P1 end_period=D062-P4"
           << " trigger_level=0.040 magnitude_kwh=" << jump_magnitude
           << " direction=up correction_id=CAL-JUMP-POWER"
           << " explanation=动力主干抄录误差在4%档出现台阶，需按现场校表校正项冲回\n";
    ledger << "@field-correction id=CAL-JUMP-POWER meter=" << jump_meter
           << " start_period=D060-P1 end_period=D062-P4 measured_kwh=0"
           << " adjustment_kwh=" << jump_magnitude << " source=field_calibration\n";
    boundary_truth_json.push_back("{\"meter_id\":" + JsonString(jump_meter) +
                                  ",\"type\":\"ERROR_JUMP_LOCATION\",\"period_start\":\"D060-P1\","
                                  "\"period_end\":\"D062-P4\",\"trigger_level\":0.04,"
                                    "\"magnitude_kwh\":" + std::to_string(jump_magnitude) + "}");
  }

  long long total_truth = 0;
  for (const std::string& code : category_order) total_truth += truth_energy[code];
  ledger << "@calibration quarter=2026Q3 source=field_calibration total_kwh=" << total_truth << '\n';
  const std::map<std::string, std::string> directions = {
      {"AC", "up"}, {"LIGHT", "down"}, {"SOCKET", "up"}, {"ELEV", "down"}, {"POWER", "up"}};
  for (const std::string& code : category_order) {
    double share = total_truth > 0 ? static_cast<double>(truth_energy[code]) / total_truth : 0.0;
    ledger << "@calibration-share category=" << code << " share=" << FormatDouble(share, 12)
           << " direction=" << directions.at(code) << '\n';
  }
  ledger.close();

  std::ofstream truth(options.out_dir + "/ground_truth.json", std::ios::binary | std::ios::trunc);
  truth << "{\n";
  truth << "  \"schema\": \"energy-ledger-ground-truth/v1\",\n";
  truth << "  \"seed\": " << options.seed << ",\n";
  truth << "  \"levels\": [0.005, 0.010, 0.020, 0.040, 0.060, 0.080],\n";
  truth << "  \"period_days\": " << days << ", \"slots_per_day\": " << slots_per_day << ",\n";
  truth << "  \"total_truth_kwh\": " << total_truth << ",\n";
  truth << "  \"truth_category_energy_kwh\": {";
  for (size_t i = 0; i < category_order.size(); ++i) {
    if (i) truth << ',';
    truth << JsonString(category_order[i]) << ':' << truth_energy[category_order[i]];
  }
  truth << "},\n";
  truth << "  \"calibration_shares\": {";
  for (size_t i = 0; i < category_order.size(); ++i) {
    const std::string& code = category_order[i];
    double share = total_truth ? static_cast<double>(truth_energy[code]) / total_truth : 0.0;
    if (i) truth << ',';
    truth << JsonString(code) << ':' << FormatDouble(share, 12);
  }
  truth << "},\n";
  truth << "  \"trend_directions\": {\"AC\":\"up\",\"LIGHT\":\"down\",\"SOCKET\":\"up\","
           "\"ELEV\":\"down\",\"POWER\":\"up\"},\n";
  truth << "  \"source_pairs\": [";
  for (size_t i = 0; i < pair_truth_json.size(); ++i) {
    if (i) truth << ',';
    truth << "\n    " << pair_truth_json[i];
  }
  truth << (pair_truth_json.empty() ? "],\n" : "\n  ],\n");
  truth << "  \"manual_merges\": [";
  for (size_t i = 0; i < merge_truth_json.size(); ++i) {
    if (i) truth << ',';
    truth << "\n    " << merge_truth_json[i];
  }
  truth << (merge_truth_json.empty() ? "],\n" : "\n  ],\n");
  truth << "  \"boundary_forms\": [";
  for (size_t i = 0; i < boundary_truth_json.size(); ++i) {
    if (i) truth << ',';
    truth << "\n    " << boundary_truth_json[i];
  }
  truth << (boundary_truth_json.empty() ? "],\n" : "\n  ],\n");
  truth << "  \"jump\": {\"category\":\"POWER\",\"meter_id\":\"M-B01-POWER-JUMP\","
           "\"period_start\":\"D060-P1\",\"period_end\":\"D062-P4\","
           "\"trigger_level\":0.04,\"expected_explained\":true}\n";
  truth << "}\n";
  truth.close();

  std::ofstream manifest(options.out_dir + "/manifest.json", std::ios::binary | std::ios::trunc);
  manifest << "{\n  \"schema\": \"energy-corpus-manifest/v1\",\n"
           << "  \"seed\": " << options.seed << ",\n"
           << "  \"buildings\": " << std::max(1, options.buildings) << ",\n"
           << "  \"regular_meters\": " << options.regular_meters << ",\n"
           << "  \"periods_per_meter\": " << period_count << ",\n"
           << "  \"ledger\": \"ledger.txt\",\n"
           << "  \"ground_truth\": \"ground_truth.json\",\n"
           << "  \"manual_allocation\": \"manual_allocation.csv\"\n}\n";
  manifest.close();
}

}  // namespace energyledger
