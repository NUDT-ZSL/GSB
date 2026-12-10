#include "energyledger/model.hpp"

#include <algorithm>
#include <cctype>
#include <fstream>
#include <sstream>
#include <stdexcept>

namespace energyledger {

namespace {

std::string TrimCopy(std::string value) {
  auto not_space = [](unsigned char ch) { return !std::isspace(ch); };
  value.erase(value.begin(), std::find_if(value.begin(), value.end(), not_space));
  value.erase(std::find_if(value.rbegin(), value.rend(), not_space).base(), value.end());
  return value;
}

std::string ToLowerAscii(std::string value) {
  std::transform(value.begin(), value.end(), value.begin(),
                 [](unsigned char ch) { return static_cast<char>(std::tolower(ch)); });
  return value;
}

std::string ToUpperAscii(std::string value) {
  std::transform(value.begin(), value.end(), value.begin(),
                 [](unsigned char ch) { return static_cast<char>(std::toupper(ch)); });
  return value;
}

bool ParseBoolFlag(const std::string& value, bool fallback = false) {
  std::string text = ToLowerAscii(TrimCopy(value));
  if (text == "1" || text == "true" || text == "yes" || text == "y" || text == "on") return true;
  if (text == "0" || text == "false" || text == "no" || text == "n" || text == "off") return false;
  return fallback;
}

double ParseDoubleOr(const std::string& value, double fallback) {
  try {
    if (value.empty()) return fallback;
    return std::stod(value);
  } catch (...) {
    return fallback;
  }
}

std::vector<double> ParseDoubleList(const std::string& value) {
  std::vector<double> result;
  std::stringstream stream(value);
  std::string item;
  while (std::getline(stream, item, ',')) {
    item = TrimCopy(item);
    if (item.empty()) continue;
    try {
      result.push_back(std::stod(item));
    } catch (...) {
      // Invalid level is ignored; the caller can use the default sweep.
    }
  }
  return result;
}

int ParsePeriodIndex(const std::string& period_id, int slots_per_day) {
  size_t first = period_id.find_first_of("0123456789");
  if (first == std::string::npos) return -1;
  size_t day_end = period_id.find_first_not_of("0123456789", first);
  if (day_end == std::string::npos) day_end = period_id.size();
  int day = 0;
  for (size_t i = first; i < day_end; ++i) day = day * 10 + (period_id[i] - '0');
  size_t p_pos = period_id.find('P', day_end);
  int slot = 1;
  if (p_pos != std::string::npos) {
    size_t slot_start = p_pos + 1;
    size_t slot_end = period_id.find_first_not_of("0123456789", slot_start);
    if (slot_end == std::string::npos) slot_end = period_id.size();
    slot = 0;
    for (size_t i = slot_start; i < slot_end; ++i) slot = slot * 10 + (period_id[i] - '0');
  }
  if (day <= 0 || slot <= 0 || slot > slots_per_day + 2) return -1;
  return (day - 1) * slots_per_day + (slot - 1);
}

using AttributeList = std::vector<std::pair<std::string, std::string>>;

AttributeList TokenizeAttributes(const std::string& line) {
  AttributeList attributes;
  size_t i = 0;
  while (i < line.size()) {
    while (i < line.size() && std::isspace(static_cast<unsigned char>(line[i]))) ++i;
    if (i >= line.size()) break;
    std::string token;
    if (line[i] == '"' || line[i] == '\'') {
      char quote = line[i++];
      while (i < line.size() && line[i] != quote) {
        if (line[i] == '\\' && i + 1 < line.size()) {
          ++i;
          token.push_back(line[i]);
        } else {
          token.push_back(line[i]);
        }
        ++i;
      }
      if (i < line.size()) ++i;
    } else {
      while (i < line.size() && !std::isspace(static_cast<unsigned char>(line[i]))) {
        token.push_back(line[i]);
        ++i;
      }
    }
    if (token.empty()) continue;
    size_t equals = token.find('=');
    if (equals == std::string::npos) {
      attributes.emplace_back(ToLowerAscii(token), "true");
    } else {
      attributes.emplace_back(ToLowerAscii(token.substr(0, equals)), token.substr(equals + 1));
    }
  }
  return attributes;
}

std::string GetAttribute(const AttributeList& attributes, const std::string& key,
                        const std::string& fallback = "") {
  for (const auto& [name, value] : attributes) {
    if (name == key) return value;
  }
  return fallback;
}

double GetDoubleAttribute(const AttributeList& attributes, const std::string& key, double fallback) {
  return ParseDoubleOr(GetAttribute(attributes, key), fallback);
}

Decimal GetDecimalAttribute(const AttributeList& attributes, const std::string& key,
                           const Decimal& fallback = Decimal{1, 0, true, "1"}) {
  std::string text = GetAttribute(attributes, key);
  if (text.empty()) return fallback;
  return ParseDecimal(text);
}

std::string NormalizeCategory(const std::string& value) {
  std::string text = TrimCopy(value);
  if (text == "空调" || text == "AC" || text == "air_conditioning") return "AC";
  if (text == "照明" || text == "LIGHT" || text == "lighting") return "LIGHT";
  if (text == "插座" || text == "SOCKET" || text == "socket") return "SOCKET";
  if (text == "电梯" || text == "ELEV" || text == "elevator") return "ELEV";
  if (text == "动力" || text == "POWER" || text == "power") return "POWER";
  return ToLowerAscii(text);
}

Ledger ParseText(const std::string& text, const std::string& source_path) {
  Ledger ledger;
  ledger.path = source_path;
  if (ledger.levels.empty()) {
    ledger.levels = {0.005, 0.010, 0.020, 0.040, 0.060, 0.080};
  }

  std::istringstream input(text);
  std::string line;
  size_t line_number = 0;
  int registration_order = 0;
  while (std::getline(input, line)) {
    ++line_number;
    std::string trimmed = TrimCopy(line);
    if (trimmed.empty() || trimmed[0] == '#') continue;
    if (trimmed.rfind("//", 0) == 0) continue;
    if (trimmed[0] != '@') {
      ledger.warnings.push_back("line " + std::to_string(line_number) + ": ignored non-directive text");
      continue;
    }

    size_t command_end = 1;
    while (command_end < trimmed.size() &&
           !std::isspace(static_cast<unsigned char>(trimmed[command_end]))) {
      ++command_end;
    }
    std::string command = ToLowerAscii(trimmed.substr(1, command_end - 1));
    AttributeList attributes = TokenizeAttributes(trimmed.substr(command_end));

    if (command == "meta" || command == "ledger") {
      ledger.schema = GetAttribute(attributes, "schema", ledger.schema);
      ledger.seed = GetAttribute(attributes, "seed", ledger.seed);
      ledger.quarter = GetAttribute(attributes, "quarter", ledger.quarter);
      ledger.quarter_start = GetAttribute(attributes, "quarter_start", ledger.quarter_start);
      ledger.period_days = static_cast<int>(GetDoubleAttribute(attributes, "period_days", ledger.period_days));
      ledger.slots_per_day =
          static_cast<int>(GetDoubleAttribute(attributes, "slots_per_day", ledger.slots_per_day));
      ledger.error_model = GetAttribute(attributes, "error_model", ledger.error_model);
      std::string levels = GetAttribute(attributes, "levels");
      if (!levels.empty()) ledger.levels = ParseDoubleList(levels);
    } else if (command == "levels") {
      std::string values = GetAttribute(attributes, "values", GetAttribute(attributes, "levels"));
      std::vector<double> parsed = ParseDoubleList(values);
      if (!parsed.empty()) ledger.levels = parsed;
    } else if (command == "building") {
      BuildingInfo building;
      building.id = GetAttribute(attributes, "id");
      building.name = GetAttribute(attributes, "name", building.id);
      ledger.buildings.push_back(std::move(building));
    } else if (command == "category") {
      CategoryInfo category;
      category.code = NormalizeCategory(GetAttribute(attributes, "code", GetAttribute(attributes, "id")));
      category.name = GetAttribute(attributes, "name", category.code);
      ledger.categories.push_back(std::move(category));
    } else if (command == "calibration") {
      ledger.calibration_source = GetAttribute(attributes, "source", "field_calibration");
      ledger.calibration_total_kwh =
          GetDoubleAttribute(attributes, "total_kwh", ledger.calibration_total_kwh);
      ledger.quarter = GetAttribute(attributes, "quarter", ledger.quarter);
    } else if (command == "calibration-share" || command == "calibration_share") {
      CalibrationShare share;
      share.category = NormalizeCategory(GetAttribute(attributes, "category", GetAttribute(attributes, "code")));
      share.share = GetDoubleAttribute(attributes, "share", 0.0);
      share.direction = ToLowerAscii(GetAttribute(attributes, "direction", "flat"));
      ledger.calibration_shares.push_back(std::move(share));
    } else if (command == "meter") {
      MeterRegistration meter;
      meter.order = registration_order++;
      meter.registration_id = GetAttribute(attributes, "registration", GetAttribute(attributes, "registration_id"));
      meter.meter_id = GetAttribute(attributes, "meter", GetAttribute(attributes, "meter_id"));
      if (meter.registration_id.empty()) meter.registration_id = meter.meter_id;
      meter.building_id = GetAttribute(attributes, "building", GetAttribute(attributes, "building_id"));
      meter.category = NormalizeCategory(GetAttribute(attributes, "category", GetAttribute(attributes, "category_id")));
      meter.floor = GetAttribute(attributes, "floor");
      meter.name = GetAttribute(attributes, "name", meter.meter_id);
      meter.multiplier = GetDecimalAttribute(attributes, "multiplier");
      meter.nameplate_multiplier = GetDecimalAttribute(
          attributes, "nameplate_multiplier", meter.multiplier);
      meter.source = ToUpperAscii(GetAttribute(attributes, "source", "UNKNOWN"));
      meter.shift = GetAttribute(attributes, "shift");
      meter.error_bias = GetDoubleAttribute(attributes, "error_bias", 0.0);
      meter.calibrated = ParseBoolFlag(GetAttribute(attributes, "calibrated"), false);
      ledger.registrations.push_back(std::move(meter));
    } else if (command == "reading") {
      ReadingRecord reading;
      reading.line_number = line_number;
      reading.building_id = GetAttribute(attributes, "building", GetAttribute(attributes, "building_id"));
      reading.meter_id = GetAttribute(attributes, "meter", GetAttribute(attributes, "meter_id"));
      reading.registration_id = GetAttribute(attributes, "registration", GetAttribute(attributes, "registration_id"));
      reading.category = NormalizeCategory(GetAttribute(attributes, "category"));
      reading.floor = GetAttribute(attributes, "floor");
      reading.period_id = GetAttribute(attributes, "period", GetAttribute(attributes, "period_id"));
      reading.slot_id = GetAttribute(attributes, "slot", GetAttribute(attributes, "slot_id"));
      reading.start_time = GetAttribute(attributes, "start", GetAttribute(attributes, "start_time"));
      reading.end_time = GetAttribute(attributes, "end", GetAttribute(attributes, "end_time"));
      reading.period_index = static_cast<int>(GetDoubleAttribute(attributes, "index", -1.0));
      if (reading.period_index < 0) {
        reading.period_index = ParsePeriodIndex(reading.period_id, ledger.slots_per_day);
      }
      reading.prev_reading = GetDecimalAttribute(attributes, "prev", GetDecimalAttribute(attributes, "prev_reading", Decimal{0, 0, true, "0"}));
      reading.reading = GetDecimalAttribute(attributes, "reading", GetAttribute(attributes, "value").empty()
                                                                 ? Decimal{0, 0, true, "0"}
                                                                 : ParseDecimal(GetAttribute(attributes, "value")));
      reading.multiplier = GetDecimalAttribute(attributes, "multiplier", Decimal{1, 0, true, "1"});
      std::string recorded = GetAttribute(attributes, "recorded_kwh", GetAttribute(attributes, "recorded"));
      if (!recorded.empty()) {
        reading.recorded_kwh = ParseDecimal(recorded);
        reading.has_recorded = reading.recorded_kwh.finite;
      }
      reading.shift = GetAttribute(attributes, "shift");
      reading.crew = GetAttribute(attributes, "crew");
      reading.source = ToUpperAscii(GetAttribute(attributes, "source", "UNKNOWN"));
      reading.quality = ToLowerAscii(GetAttribute(attributes, "quality", "ok"));
      if (reading.registration_id.empty()) reading.registration_id = reading.meter_id;
      ledger.readings.push_back(std::move(reading));
    } else if (command == "manual-merge" || command == "manual_merge") {
      ManualMerge merge;
      merge.meter_id = GetAttribute(attributes, "meter", GetAttribute(attributes, "meter_id"));
      merge.adopted_registration =
          GetAttribute(attributes, "adopted", GetAttribute(attributes, "registration"));
      merge.energy_kwh = GetDoubleAttribute(attributes, "energy_kwh", GetDoubleAttribute(attributes, "energy", 0.0));
      merge.source = ToUpperAscii(GetAttribute(attributes, "source"));
      merge.reason = GetAttribute(attributes, "reason");
      ledger.manual_merges.push_back(std::move(merge));
    } else if (command == "error-event" || command == "error_event") {
      ErrorEvent event;
      event.id = GetAttribute(attributes, "id");
      event.category = NormalizeCategory(GetAttribute(attributes, "category"));
      event.meter_id = GetAttribute(attributes, "meter", GetAttribute(attributes, "meter_id"));
      event.period_start = GetAttribute(attributes, "start_period", GetAttribute(attributes, "period_start"));
      event.period_end = GetAttribute(attributes, "end_period", GetAttribute(attributes, "period_end"));
      event.trigger_level = GetDoubleAttribute(attributes, "trigger_level", 0.0);
      event.magnitude_kwh = GetDoubleAttribute(attributes, "magnitude_kwh", GetDoubleAttribute(attributes, "magnitude", 0.0));
      event.direction = ToLowerAscii(GetAttribute(attributes, "direction", "up"));
      event.correction_id = GetAttribute(attributes, "correction_id");
      event.explanation = GetAttribute(attributes, "explanation");
      ledger.error_events.push_back(std::move(event));
    } else if (command == "field-correction" || command == "field_correction") {
      FieldCorrection correction;
      correction.id = GetAttribute(attributes, "id");
      correction.meter_id = GetAttribute(attributes, "meter", GetAttribute(attributes, "meter_id"));
      correction.period_start = GetAttribute(attributes, "start_period", GetAttribute(attributes, "period_start"));
      correction.period_end = GetAttribute(attributes, "end_period", GetAttribute(attributes, "period_end"));
      correction.measured_kwh = GetDoubleAttribute(attributes, "measured_kwh", 0.0);
      correction.adjustment_kwh = GetDoubleAttribute(attributes, "adjustment_kwh", 0.0);
      correction.source = GetAttribute(attributes, "source", "field_calibration");
      ledger.field_corrections.push_back(std::move(correction));
    } else if (command == "period-grid") {
      ledger.period_days = static_cast<int>(GetDoubleAttribute(attributes, "days", ledger.period_days));
      ledger.slots_per_day =
          static_cast<int>(GetDoubleAttribute(attributes, "slots", ledger.slots_per_day));
    } else {
      ledger.warnings.push_back("line " + std::to_string(line_number) +
                                 ": unknown directive @" + command);
    }
  }

  if (ledger.levels.empty()) ledger.levels = {0.005, 0.010, 0.020, 0.040, 0.060, 0.080};
  std::sort(ledger.levels.begin(), ledger.levels.end());
  ledger.levels.erase(std::unique(ledger.levels.begin(), ledger.levels.end()), ledger.levels.end());
  return ledger;
}

}  // namespace

Ledger ParseLedgerText(const std::string& text, const std::string& source_path) {
  return ParseText(text, source_path);
}

Ledger ParseLedgerFile(const std::string& path) {
  std::ifstream input(path);
  if (!input) throw std::runtime_error("cannot open ledger: " + path);
  std::ostringstream buffer;
  buffer << input.rdbuf();
  return ParseText(buffer.str(), path);
}

}  // namespace energyledger
