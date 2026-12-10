#include "wxarchive/metar.hpp"

#include <algorithm>
#include <cctype>
#include <cstdint>
#include <limits>
#include <string>

namespace wxarchive {
namespace {

bool is_space(char ch) {
  return ch == ' ' || ch == '\t' || ch == '\r' || ch == '\n';
}

bool is_digit(char ch) { return ch >= '0' && ch <= '9'; }

bool all_digits(std::string_view text) {
  if (text.empty()) {
    return false;
  }
  return std::all_of(text.begin(), text.end(), is_digit);
}

char ascii_upper(char ch) {
  if (ch >= 'a' && ch <= 'z') {
    return static_cast<char>(ch - 'a' + 'A');
  }
  return ch;
}

bool equals_ci(std::string_view left, std::string_view right) {
  if (left.size() != right.size()) {
    return false;
  }
  for (std::size_t i = 0; i < left.size(); ++i) {
    if (ascii_upper(left[i]) != ascii_upper(right[i])) {
      return false;
    }
  }
  return true;
}

bool starts_with_ci(std::string_view text, std::string_view prefix) {
  return text.size() >= prefix.size() &&
         equals_ci(text.substr(0, prefix.size()), prefix);
}

bool ends_with_ci(std::string_view text, std::string_view suffix) {
  return text.size() >= suffix.size() &&
         equals_ci(text.substr(text.size() - suffix.size()), suffix);
}

std::string_view trim_report_terminator(std::string_view token) {
  while (!token.empty() &&
         (token.back() == '=' || token.back() == '\r' || token.back() == '\n')) {
    token.remove_suffix(1);
  }
  return token;
}

std::string_view next_token(std::string_view& body) {
  while (!body.empty() && is_space(body.front())) {
    body.remove_prefix(1);
  }
  if (body.empty()) {
    return {};
  }
  const std::size_t length = [&] {
    std::size_t index = 0;
    while (index < body.size() && !is_space(body[index])) {
      ++index;
    }
    return index;
  }();
  std::string_view token = body.substr(0, length);
  body.remove_prefix(length);
  return trim_report_terminator(token);
}

bool parse_digits(std::string_view text, std::int64_t& value) {
  if (!all_digits(text)) {
    return false;
  }
  std::int64_t result = 0;
  for (char ch : text) {
    const int digit = ch - '0';
    if (result > (std::numeric_limits<std::int64_t>::max() - digit) / 10) {
      return false;
    }
    result = result * 10 + digit;
  }
  value = result;
  return true;
}

std::string normalized_unit(std::string_view unit) {
  std::string result;
  result.reserve(unit.size());
  for (char ch : unit) {
    if (ch == '_' || ch == '-' || ch == ' ') {
      continue;
    }
    result.push_back(ascii_upper(ch));
  }
  return result;
}

bool unit_is_knots(std::string_view hint) {
  const std::string unit = normalized_unit(hint);
  return unit.empty() || unit == "KT" || unit == "KTS" || unit == "KNOT" ||
         unit == "KNOTS";
}

bool unit_is_mps(std::string_view hint) {
  const std::string unit = normalized_unit(hint);
  return unit == "MPS" || unit == "M/S" || unit == "MS";
}

bool unit_is_meters(std::string_view hint) {
  const std::string unit = normalized_unit(hint);
  return unit.empty() || unit == "M" || unit == "METER" || unit == "METERS" ||
         unit == "METRE" || unit == "METRES";
}

bool unit_is_statute_miles(std::string_view hint) {
  const std::string unit = normalized_unit(hint);
  return unit == "SM" || unit == "STATUTEMILE" ||
         unit == "STATUTEMILES" || unit == "MI";
}

bool unit_is_kilometers(std::string_view hint) {
  const std::string unit = normalized_unit(hint);
  return unit == "KM" || unit == "KILOMETER" || unit == "KILOMETERS" ||
         unit == "KILOMETRE" || unit == "KILOMETRES";
}

bool unit_is_hpa(std::string_view hint) {
  const std::string unit = normalized_unit(hint);
  return unit.empty() || unit == "HPA" || unit == "HECTOPASCAL" ||
         unit == "HECTOPASCALS";
}

bool unit_is_inhg(std::string_view hint) {
  const std::string unit = normalized_unit(hint);
  return unit == "INHG" || unit == "INCHHG" || unit == "INCHESHG";
}

Reason reason_for_field(std::size_t field_index, bool out_of_range,
                        bool duplicate) {
  if (duplicate) {
    static constexpr Reason kDuplicateReasons[] = {
        Reason::duplicate_time, Reason::duplicate_wind,
        Reason::duplicate_visibility, Reason::duplicate_qnh};
    return kDuplicateReasons[field_index];
  }
  if (out_of_range) {
    static constexpr Reason kRangeReasons[] = {
        Reason::time_out_of_range, Reason::wind_out_of_range,
        Reason::visibility_out_of_range, Reason::qnh_out_of_range};
    return kRangeReasons[field_index];
  }
  static constexpr Reason kFormatReasons[] = {
      Reason::nonstandard_time, Reason::nonstandard_wind,
      Reason::nonstandard_visibility, Reason::nonstandard_qnh};
  return kFormatReasons[field_index];
}

struct ParseState {
  ParseResult result;
  bool time_seen = false;
  bool wind_seen = false;
  bool visibility_seen = false;
  bool cavok_seen = false;
  bool qnh_seen = false;
  std::string_view time_render;
  std::string_view previous_token;

  void issue(std::string field, std::string_view raw, Reason reason,
             std::string detail) {
    if (!result.ok) {
      if (result.issues.empty()) {
        result.reason = reason;
      }
      result.issues.push_back(
          FieldIssue{std::move(field), std::string(raw), std::move(detail)});
      return;
    }
    result.ok = false;
    result.reason = reason;
    result.issues.push_back(
        FieldIssue{std::move(field), std::string(raw), std::move(detail)});
  }
};

void parse_time_token(std::string_view token, ParseState& state) {
  if (token.size() < 2 || ascii_upper(token.back()) != 'Z') {
    return;
  }
  const std::string_view digits = token.substr(0, token.size() - 1);
  if (!all_digits(digits)) {
    return;
  }
  if (state.time_seen) {
    state.issue("time", token,
                reason_for_field(0, false, true),
                "multiple time groups");
    return;
  }
  state.time_seen = true;
  state.time_render = token;
  if (digits.size() != 6) {
    state.issue("time", token, reason_for_field(0, false, false),
                "expected six digits followed by Z");
    return;
  }
  const int day = (digits[0] - '0') * 10 + (digits[1] - '0');
  const int hour = (digits[2] - '0') * 10 + (digits[3] - '0');
  const int minute = (digits[4] - '0') * 10 + (digits[5] - '0');
  if (day < 1 || day > 31 || hour > 23 || minute > 59) {
    state.issue("time", token, reason_for_field(0, true, false),
                "day/hour/minute outside 01..31 / 00..23 / 00..59");
    return;
  }
  state.result.fields.time_ddhhmm =
      day * 10000 + hour * 100 + minute;
}

struct WindParse {
  bool is_wind_shaped = false;
  bool ok = false;
  bool out_of_range = false;
  bool has_direction = false;
  std::int32_t direction = 0;
  std::int32_t speed_x10 = 0;
  std::int32_t gust_x10 = 0;
  bool has_gust = false;
  bool knots = true;
  std::string detail;
};

WindParse parse_wind_token(std::string_view token) {
  WindParse parsed;
  std::string_view unit;
  if (ends_with_ci(token, "KT")) {
    parsed.is_wind_shaped = true;
    parsed.knots = true;
    unit = token.substr(token.size() - 2);
  } else if (ends_with_ci(token, "MPS")) {
    parsed.is_wind_shaped = true;
    parsed.knots = false;
    unit = token.substr(token.size() - 3);
  } else if (ends_with_ci(token, "KTS") || ends_with_ci(token, "M/S") ||
             ends_with_ci(token, "KMH")) {
    parsed.is_wind_shaped = true;
    parsed.detail = "unsupported wind-speed unit or nonstandard suffix";
    return parsed;
  } else {
    return parsed;
  }
  (void)unit;

  std::string_view core = token.substr(0, token.size() - (parsed.knots ? 2 : 3));
  std::string_view gust_text;
  const std::size_t gust_pos = core.find_first_of("gG");
  if (gust_pos != std::string_view::npos) {
    gust_text = core.substr(gust_pos + 1);
    core = core.substr(0, gust_pos);
    if (gust_text.empty()) {
      parsed.detail = "empty gust group";
      return parsed;
    }
  }

  std::string_view direction_text;
  std::string_view speed_text;
  if (core.size() >= 5 && starts_with_ci(core, "VRB")) {
    parsed.has_direction = false;
    direction_text = core.substr(0, 3);
    speed_text = core.substr(3);
    (void)direction_text;
  } else if (core.size() >= 5) {
    parsed.has_direction = true;
    direction_text = core.substr(0, 3);
    speed_text = core.substr(3);
    if (!all_digits(direction_text)) {
      parsed.detail = "direction is not three digits or VRB";
      return parsed;
    }
    std::int64_t direction = 0;
    if (!parse_digits(direction_text, direction) || direction > 360) {
      parsed.out_of_range = true;
      parsed.detail = "wind direction outside 000..360";
      return parsed;
    }
    parsed.direction = static_cast<std::int32_t>(direction);
  } else {
    parsed.detail = "wind group is too short";
    return parsed;
  }

  std::int64_t speed = 0;
  if (!all_digits(speed_text) || speed_text.size() < 2 ||
      speed_text.size() > 3 || !parse_digits(speed_text, speed)) {
    parsed.detail = "speed is not two or three digits";
    return parsed;
  }
  const std::int64_t speed_limit = parsed.knots ? 250 : 75;
  if (speed > speed_limit) {
    parsed.out_of_range = true;
    parsed.detail = parsed.knots
                       ? "speed exceeds 250 KT"
                       : "speed exceeds 75 MPS";
    return parsed;
  }
  parsed.speed_x10 = static_cast<std::int32_t>(speed * 10);

  if (!gust_text.empty()) {
    std::int64_t gust = 0;
    if (!all_digits(gust_text) || gust_text.size() < 2 ||
        gust_text.size() > 3 || !parse_digits(gust_text, gust)) {
      parsed.detail = "gust is not two or three digits";
      return parsed;
    }
    const std::int64_t gust_limit = parsed.knots ? 300 : 100;
    if (gust > gust_limit) {
      parsed.out_of_range = true;
      parsed.detail = parsed.knots
                         ? "gust exceeds 300 KT"
                         : "gust exceeds 100 MPS";
      return parsed;
    }
    parsed.has_gust = true;
    parsed.gust_x10 = static_cast<std::int32_t>(gust * 10);
  }

  parsed.ok = true;
  return parsed;
}

void parse_wind(std::string_view token, ParseState& state) {
  const WindParse wind = parse_wind_token(token);
  if (!wind.is_wind_shaped) {
    return;
  }
  if (state.wind_seen) {
    state.issue("wind", token, reason_for_field(1, false, true),
                "multiple wind groups");
    return;
  }
  state.wind_seen = true;
  if (!wind.ok) {
    state.issue("wind", token,
                reason_for_field(1, wind.out_of_range, false),
                wind.detail.empty() ? "malformed wind group" : wind.detail);
    return;
  }
  if (wind.has_direction) {
    state.result.fields.wind_direction_deg = wind.direction;
  }
  state.result.fields.wind_speed_x10 = wind.speed_x10;
  if (wind.has_gust) {
    state.result.fields.wind_gust_x10 = wind.gust_x10;
  }
  if (!wind.knots) {
    state.result.fields.flags |= kFlagSpeedUnitMetersPerSecond;
  }
}

struct VisibilityParse {
  bool is_visibility_shaped = false;
  bool ok = false;
  bool out_of_range = false;
  bool has_value = true;
  std::int32_t value = 0;
  std::uint32_t unit = kFlagVisibilityUnitMeters;
  std::uint32_t qualifier = 0;
  std::string detail;
};

bool parse_small_uint(std::string_view text, std::int64_t& value) {
  return all_digits(text) && parse_digits(text, value);
}

VisibilityParse parse_visibility_token(std::string_view token,
                                       std::string_view previous_token) {
  VisibilityParse parsed;
  if (equals_ci(token, "CAVOK")) {
    parsed.is_visibility_shaped = true;
    parsed.ok = true;
    parsed.has_value = false;
    return parsed;
  }

  if (ends_with_ci(token, "NDV")) {
    token.remove_suffix(3);
  }

  if (all_digits(token) && token.size() >= 4) {
    parsed.is_visibility_shaped = true;
    if (token.size() != 4) {
      parsed.detail = "metric visibility must be exactly four digits";
      return parsed;
    }
    std::int64_t value = 0;
    if (!parse_small_uint(token, value)) {
      parsed.detail = "metric visibility is not numeric";
      return parsed;
    }
    parsed.ok = true;
    parsed.value = static_cast<std::int32_t>(value);
    parsed.unit = kFlagVisibilityUnitMeters;
    return parsed;
  }

  if (ends_with_ci(token, "SM")) {
    parsed.is_visibility_shaped = true;
    std::string_view core = token.substr(0, token.size() - 2);
    if (!core.empty() && (core.front() == 'P' || core.front() == 'p')) {
      parsed.qualifier = kFlagVisibilityGreaterThan;
      core.remove_prefix(1);
    } else if (!core.empty() &&
               (core.front() == 'M' || core.front() == 'm')) {
      parsed.qualifier = kFlagVisibilityLessThan;
      core.remove_prefix(1);
    }

    std::int64_t whole = 0;
    std::string_view fraction = core;
    const std::size_t slash = core.find('/');
    if (slash != std::string_view::npos) {
      if (all_digits(previous_token) && previous_token.size() <= 2) {
        if (!parse_small_uint(previous_token, whole)) {
          parsed.detail = "invalid whole-mile component";
          return parsed;
        }
      }
      fraction = core;
    }
    const std::size_t fraction_slash = fraction.find('/');
    if (fraction_slash != std::string_view::npos) {
      const std::string_view numerator_text = fraction.substr(0, fraction_slash);
      const std::string_view denominator_text =
          fraction.substr(fraction_slash + 1);
      std::int64_t numerator = 0;
      std::int64_t denominator = 0;
      if (!parse_small_uint(numerator_text, numerator) ||
          !parse_small_uint(denominator_text, denominator) ||
          denominator == 0 || numerator >= denominator) {
        parsed.detail = "invalid fractional statute-mile visibility";
        return parsed;
      }
      const std::int64_t centi = (whole * 100) +
                                 (numerator * 100) / denominator;
      if ((numerator * 100) % denominator != 0) {
        parsed.out_of_range = true;
        parsed.detail =
            "fraction is not exactly representable with 0.01 SM resolution";
        return parsed;
      }
      if (centi > 1000) {
        parsed.out_of_range = true;
        parsed.detail = "visibility exceeds 10.00 SM";
        return parsed;
      }
      parsed.ok = true;
      parsed.value = static_cast<std::int32_t>(centi);
      parsed.unit = kFlagVisibilityUnitStatuteMilesCenti;
      return parsed;
    }

    const std::size_t dot = core.find('.');
    if (dot != std::string_view::npos) {
      const std::string_view whole_text = core.substr(0, dot);
      const std::string_view fraction_text = core.substr(dot + 1);
      std::int64_t whole_value = 0;
      std::int64_t fraction_value = 0;
      if (!all_digits(whole_text) || fraction_text.size() != 2 ||
          !parse_small_uint(whole_text, whole_value) ||
          !parse_small_uint(fraction_text, fraction_value)) {
        parsed.detail = "statute-mile decimal must have exactly two digits";
        return parsed;
      }
      const std::int64_t centi = whole_value * 100 + fraction_value;
      if (centi > 1000) {
        parsed.out_of_range = true;
        parsed.detail = "visibility exceeds 10.00 SM";
        return parsed;
      }
      parsed.ok = true;
      parsed.value = static_cast<std::int32_t>(centi);
      parsed.unit = kFlagVisibilityUnitStatuteMilesCenti;
      return parsed;
    }

    std::int64_t miles = 0;
    if (!all_digits(core) || core.size() > 2 ||
        !parse_small_uint(core, miles)) {
      parsed.detail = "statute-mile visibility is not numeric";
      return parsed;
    }
    if (miles > 10) {
      parsed.out_of_range = true;
      parsed.detail = "visibility exceeds 10 SM";
      return parsed;
    }
    parsed.ok = true;
    parsed.value = static_cast<std::int32_t>(miles * 100);
    parsed.unit = kFlagVisibilityUnitStatuteMilesCenti;
    return parsed;
  }

  if (ends_with_ci(token, "KM")) {
    parsed.is_visibility_shaped = true;
    std::string_view core = token.substr(0, token.size() - 2);
    const std::size_t dot = core.find('.');
    std::int64_t tenths = 0;
    if (dot == std::string_view::npos) {
      std::int64_t whole = 0;
      if (!all_digits(core) || core.size() > 3 ||
          !parse_small_uint(core, whole)) {
        parsed.detail = "kilometre visibility is not numeric";
        return parsed;
      }
      tenths = whole * 10;
    } else {
      const std::string_view whole_text = core.substr(0, dot);
      const std::string_view fraction_text = core.substr(dot + 1);
      std::int64_t whole = 0;
      std::int64_t fraction = 0;
      if (!all_digits(whole_text) || fraction_text.size() != 1 ||
          !parse_small_uint(whole_text, whole) ||
          !parse_small_uint(fraction_text, fraction)) {
        parsed.detail = "kilometre decimal must have exactly one digit";
        return parsed;
      }
      tenths = whole * 10 + fraction;
    }
    if (tenths > 1000) {
      parsed.out_of_range = true;
      parsed.detail = "visibility exceeds 100.0 KM";
      return parsed;
    }
    parsed.ok = true;
    parsed.value = static_cast<std::int32_t>(tenths);
    parsed.unit = kFlagVisibilityUnitKilometersTenths;
    return parsed;
  }

  return parsed;
}

void parse_visibility(std::string_view token, std::string_view previous_token,
                      ParseState& state) {
  const VisibilityParse visibility =
      parse_visibility_token(token, previous_token);
  if (!visibility.is_visibility_shaped) {
    return;
  }
  if (equals_ci(token, "CAVOK")) {
    if (state.cavok_seen || state.visibility_seen) {
      state.issue("visibility", token, reason_for_field(2, false, true),
                  "multiple visibility groups");
      return;
    }
    state.cavok_seen = true;
    return;
  }
  if (state.visibility_seen || state.cavok_seen) {
    state.issue("visibility", token, reason_for_field(2, false, true),
                "multiple visibility groups");
    return;
  }
  state.visibility_seen = true;
  if (!visibility.ok) {
    state.issue("visibility", token,
                reason_for_field(2, visibility.out_of_range, false),
                visibility.detail.empty() ? "malformed visibility group"
                                          : visibility.detail);
    return;
  }
  if (visibility.has_value) {
    state.result.fields.visibility_scaled = visibility.value;
  }
  state.result.fields.flags |= visibility.unit | visibility.qualifier;
}

struct QnhParse {
  bool is_qnh_shaped = false;
  bool ok = false;
  bool out_of_range = false;
  std::int32_t value = 0;
  bool in_hg = false;
  std::string detail;
};

QnhParse parse_qnh_token(std::string_view token) {
  QnhParse parsed;
  if (token.size() < 2) {
    return parsed;
  }
  const char prefix = ascii_upper(token.front());
  if ((prefix != 'Q' && prefix != 'A') || !is_digit(token[1])) {
    return parsed;
  }
  parsed.is_qnh_shaped = true;
  if (prefix == 'A') {
    parsed.in_hg = true;
    const std::string_view digits = token.substr(1);
    if (digits.size() != 4 || !all_digits(digits)) {
      parsed.detail = "inHg QNH must be A followed by exactly four digits";
      return parsed;
    }
    std::int64_t value = 0;
    if (!parse_digits(digits, value)) {
      parsed.detail = "inHg QNH is not numeric";
      return parsed;
    }
    if (value < 2000 || value > 3500) {
      parsed.out_of_range = true;
      parsed.detail = "inHg QNH outside 20.00..35.00";
      return parsed;
    }
    parsed.ok = true;
    parsed.value = static_cast<std::int32_t>(value);
    return parsed;
  }

  std::string_view digits = token.substr(1);
  std::string_view fraction;
  const std::size_t dot = digits.find('.');
  if (dot != std::string_view::npos) {
    fraction = digits.substr(dot + 1);
    digits = digits.substr(0, dot);
  }
  if (digits.size() != 4 || !all_digits(digits) ||
      (!fraction.empty() && (fraction.size() != 1 ||
                             !all_digits(fraction)))) {
    parsed.detail = "hPa QNH must be Q followed by four digits and at most one decimal";
    return parsed;
  }
  std::int64_t whole = 0;
  if (!parse_digits(digits, whole)) {
    parsed.detail = "hPa QNH is not numeric";
    return parsed;
  }
  std::int64_t tenths = 0;
  if (!fraction.empty() && !parse_digits(fraction, tenths)) {
    parsed.detail = "hPa decimal QNH is not numeric";
    return parsed;
  }
  const std::int64_t scaled = whole * 10 + tenths;
  if (scaled < 8000 || scaled > 11000) {
    parsed.out_of_range = true;
    parsed.detail = "hPa QNH outside 800.0..1100.0";
    return parsed;
  }
  parsed.ok = true;
  parsed.value = static_cast<std::int32_t>(scaled);
  return parsed;
}

void parse_qnh(std::string_view token, ParseState& state) {
  const QnhParse qnh = parse_qnh_token(token);
  if (!qnh.is_qnh_shaped) {
    return;
  }
  if (state.qnh_seen) {
    state.issue("qnh", token, reason_for_field(3, false, true),
                "multiple QNH groups");
    return;
  }
  state.qnh_seen = true;
  if (!qnh.ok) {
    state.issue("qnh", token,
                reason_for_field(3, qnh.out_of_range, false),
                qnh.detail.empty() ? "malformed QNH group" : qnh.detail);
    return;
  }
  state.result.fields.qnh_scaled = qnh.value;
  if (qnh.in_hg) {
    state.result.fields.flags |= kFlagQnhUnitInHgHundredths;
  }
}

void check_units(std::string_view visibility_hint,
                 std::string_view wind_hint, std::string_view qnh_hint,
                 ParseState& state) {
  const auto& fields = state.result.fields;
  if (fields.visibility_scaled.has_value() && !visibility_hint.empty()) {
    const bool matches =
        ((fields.flags & kFlagVisibilityUnitMask) ==
             kFlagVisibilityUnitMeters &&
         unit_is_meters(visibility_hint)) ||
        ((fields.flags & kFlagVisibilityUnitMask) ==
             kFlagVisibilityUnitStatuteMilesCenti &&
         unit_is_statute_miles(visibility_hint)) ||
        ((fields.flags & kFlagVisibilityUnitMask) ==
             kFlagVisibilityUnitKilometersTenths &&
         unit_is_kilometers(visibility_hint));
    if (!matches) {
      state.issue("visibility", "", Reason::unit_mismatch,
                  "declared visibility unit does not match body token");
    }
  }
  if (fields.wind_speed_x10.has_value() && !wind_hint.empty()) {
    const bool mps = (fields.flags & kFlagSpeedUnitMask) ==
                     kFlagSpeedUnitMetersPerSecond;
    const bool matches = mps ? unit_is_mps(wind_hint)
                             : unit_is_knots(wind_hint);
    if (!matches) {
      state.issue("wind", "", Reason::unit_mismatch,
                  "declared wind-speed unit does not match body token");
    }
  }
  if (fields.qnh_scaled.has_value() && !qnh_hint.empty()) {
    const bool in_hg = (fields.flags & kFlagQnhUnitInHgHundredths) != 0;
    const bool matches = in_hg ? unit_is_inhg(qnh_hint)
                               : unit_is_hpa(qnh_hint);
    if (!matches) {
      state.issue("qnh", "", Reason::unit_mismatch,
                  "declared QNH unit does not match body token");
    }
  }
}

bool is_modifier(std::string_view token) {
  return equals_ci(token, "COR") || equals_ci(token, "AMD") ||
         equals_ci(token, "AUTO") || equals_ci(token, "NIL") ||
         equals_ci(token, "RTD");
}

std::string default_message_id(std::string_view type, std::string_view station,
                               std::string_view time_token) {
  std::string result(type);
  result.push_back(':');
  result.append(station);
  if (!time_token.empty()) {
    result.push_back(':');
    result.append(time_token.substr(0, time_token.size() - 1));
  }
  return result;
}

}  // namespace

ParseResult parse_metar(std::string_view body, std::string_view declared_type,
                        std::string_view declared_station,
                        const UnitHints& unit_hints) {
  ParseState state;
  state.result.ok = true;

  std::string_view remaining = body;
  std::string_view first = next_token(remaining);
  if (first.empty()) {
    state.result.ok = false;
    state.result.reason = Reason::empty_body;
    return state.result;
  }

  if (equals_ci(first, "METAR")) {
    state.result.message_type = MessageType::metar;
  } else if (equals_ci(first, "SPECI")) {
    state.result.message_type = MessageType::speci;
  } else {
    state.result.ok = false;
    state.result.reason = Reason::invalid_message_type;
    state.result.issues.push_back(
        FieldIssue{"message_type", std::string(first),
                   "first body token is not METAR or SPECI"});
    return state.result;
  }

  if (!declared_type.empty()) {
    const bool matches =
        (state.result.message_type == MessageType::metar &&
         equals_ci(declared_type, "METAR")) ||
        (state.result.message_type == MessageType::speci &&
         equals_ci(declared_type, "SPECI"));
    if (!matches) {
      state.issue("message_type", declared_type,
                  Reason::message_type_mismatch,
                  "declared type does not match first body token");
    }
  }

  std::string_view token = first;
  std::size_t token_index = 0;
  while (!token.empty()) {
    if (token_index > 0) {
      const std::string_view previous = state.previous_token;
      state.previous_token = token;
      const bool candidate_station =
          state.result.station.empty() && token_index <= 4 &&
          !is_modifier(token);
      if (candidate_station) {
        state.result.station = std::string(token);
      }
      parse_time_token(token, state);
      parse_wind(token, state);
      parse_visibility(token, previous, state);
      parse_qnh(token, state);
    } else {
      state.previous_token = token;
    }
    token = next_token(remaining);
    ++token_index;
  }

  if (!declared_station.empty() && !state.result.station.empty() &&
      !equals_ci(declared_station, state.result.station)) {
    state.issue("station", declared_station, Reason::station_mismatch,
                "declared station differs from body station");
  }

  check_units(unit_hints.visibility, unit_hints.wind_speed, unit_hints.qnh,
              state);

  if (!state.result.ok) {
    return state.result;
  }

  if (!state.time_seen) {
    // A missing time field is a legitimate partial report. The presence bitmap
    // records that fact; it is not an encoding error.
    state.result.fields.time_ddhhmm.reset();
  }
  state.result.message_id =
      default_message_id(to_string(state.result.message_type),
                         state.result.station, state.time_render);
  return state.result;
}

}  // namespace wxarchive
