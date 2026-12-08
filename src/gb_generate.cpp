#include "gb_core.hpp"

#include <algorithm>
#include <cctype>
#include <cerrno>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace {

constexpr char kReplacement[] = "\xEF\xBF\xBD";
constexpr std::uint64_t kDefaultSeed = 20261209;

struct Options {
  std::uint64_t seed = kDefaultSeed;
  std::uint64_t frames = 0;
  std::uint64_t target_bytes = 0;
  std::string output_dir = "generated";
  std::string profile = "mixed";
  bool write_reference = true;
  bool quiet = false;
  bool omit_final_newline = false;
};

struct GenField {
  gb::Encoding encoding = gb::Encoding::Utf8;
  std::string raw;
  std::string value;
  std::vector<gb::Failure> failures;
};

struct FrameSpec {
  std::vector<GenField> fields;
  bool omit_newline = false;
  bool synthetic_empty = false;
};

struct SinkFiles {
  std::FILE* frames = nullptr;
  std::FILE* values = nullptr;
  std::FILE* failures = nullptr;
  std::FILE* frame_rows = nullptr;
  std::FILE* batches = nullptr;
  std::FILE* origins = nullptr;
};

struct Writers {
  gb::BufferedWriter* frames = nullptr;
  gb::BufferedWriter* values = nullptr;
  gb::BufferedWriter* failures = nullptr;
  gb::BufferedWriter* frame_rows = nullptr;
  gb::BufferedWriter* batches = nullptr;
  gb::BufferedWriter* origins = nullptr;
};

class Rng {
 public:
  explicit Rng(std::uint64_t seed) : state_(seed ^ 0x9E3779B97F4A7C15ULL) {}

  std::uint64_t next() {
    std::uint64_t z = (state_ += 0x9E3779B97F4A7C15ULL);
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
    return z ^ (z >> 31);
  }

 private:
  std::uint64_t state_;
};

void printUsage(std::FILE* stream) {
  std::fprintf(
      stream,
      "Usage: gb_generate [--out DIR] [--seed N] [--frames N]\n"
      "                   [--bytes N|K|MB|GB] [--profile mixed|min|max|jump|\n"
      "                   single|partial|empty|edge] [--no-reference]\n"
      "                   [--quiet]\n"
      "\n"
      "The fixed-seed generator writes DIR/frames.gbf and, by default,\n"
      "DIR/reference/{values,failures,frames,batches,origins}.tsv.\n");
}

bool parseU64(std::string_view text, std::uint64_t& value) {
  if (text.empty()) {
    return false;
  }
  value = 0;
  for (const char ch : text) {
    if (ch < '0' || ch > '9') {
      return false;
    }
    const std::uint64_t digit = static_cast<std::uint64_t>(ch - '0');
    if (value > (UINT64_MAX - digit) / 10) {
      return false;
    }
    value = value * 10 + digit;
  }
  return true;
}

bool parseSize(std::string_view text, std::uint64_t& value) {
  std::size_t digits = 0;
  while (digits < text.size() && text[digits] >= '0' && text[digits] <= '9') {
    ++digits;
  }
  if (digits == 0 || !parseU64(text.substr(0, digits), value)) {
    return false;
  }
  std::string suffix(text.substr(digits));
  for (char& ch : suffix) {
    ch = static_cast<char>(std::toupper(static_cast<unsigned char>(ch)));
  }
  std::uint64_t multiplier = 1;
  if (suffix.empty() || suffix == "B") {
    multiplier = 1;
  } else if (suffix == "K" || suffix == "KB" || suffix == "KIB") {
    multiplier = 1024ULL;
  } else if (suffix == "M" || suffix == "MB" || suffix == "MIB") {
    multiplier = 1024ULL * 1024ULL;
  } else if (suffix == "G" || suffix == "GB" || suffix == "GIB") {
    multiplier = 1024ULL * 1024ULL * 1024ULL;
  } else {
    return false;
  }
  if (value > UINT64_MAX / multiplier) {
    return false;
  }
  value *= multiplier;
  return true;
}

bool parseOptions(int argc, char** argv, Options& options, std::string& error) {
  for (int i = 1; i < argc; ++i) {
    const std::string_view arg(argv[i]);
    if (arg == "--help" || arg == "-h") {
      printUsage(stdout);
      std::exit(0);
    }
    if (arg == "--quiet" || arg == "-q") {
      options.quiet = true;
      continue;
    }
    if (arg == "--no-reference") {
      options.write_reference = false;
      continue;
    }
    if (arg == "--omit-final-newline") {
      options.omit_final_newline = true;
      continue;
    }
    if (arg == "--out" || arg == "-o") {
      if (++i >= argc) {
        error = "missing value after --out";
        return false;
      }
      options.output_dir = argv[i];
      continue;
    }
    if (arg == "--seed") {
      if (++i >= argc || !parseU64(argv[i], options.seed)) {
        error = "invalid value after --seed";
        return false;
      }
      continue;
    }
    if (arg == "--frames") {
      if (++i >= argc || !parseU64(argv[i], options.frames)) {
        error = "invalid value after --frames";
        return false;
      }
      continue;
    }
    if (arg == "--bytes" || arg == "--size") {
      if (++i >= argc || !parseSize(argv[i], options.target_bytes)) {
        error = "invalid value after --bytes";
        return false;
      }
      continue;
    }
    if (arg == "--profile") {
      if (++i >= argc) {
        error = "missing value after --profile";
        return false;
      }
      options.profile = argv[i];
      continue;
    }
    if (!arg.empty() && arg.front() == '-') {
      error = "unknown option: " + std::string(arg);
      return false;
    }
    if (options.output_dir == "generated") {
      options.output_dir = arg;
      continue;
    }
    error = "unexpected positional argument: " + std::string(arg);
    return false;
  }
  return true;
}

std::string valueOrMarker(const std::string& value) {
  return value.empty() ? std::string("(empty)") : value;
}

bool encodeFor(gb::Encoding encoding, std::string_view value,
               std::string& raw) {
  switch (encoding) {
    case gb::Encoding::Utf8:
      raw.assign(value);
      return true;
    case gb::Encoding::Latin1:
      return gb::encodeUtf8ToLatin1(value, raw);
    case gb::Encoding::Utf16Le:
      return gb::encodeUtf8ToUtf16(value, false, raw);
    case gb::Encoding::Utf16Be:
      return gb::encodeUtf8ToUtf16(value, true, raw);
    case gb::Encoding::Gb18030:
      return gb::encodeUtf8ToGb18030(value, raw);
    case gb::Encoding::Ascii:
      raw.assign(value);
      for (const char ch : raw) {
        if (static_cast<unsigned char>(ch) > 0x7F) {
          return false;
        }
      }
      return true;
  }
  return false;
}

std::size_t sourceUnit(gb::Encoding encoding) {
  return (encoding == gb::Encoding::Utf16Le ||
          encoding == gb::Encoding::Utf16Be)
             ? 2
             : 1;
}

void appendAsciiByte(std::string& raw, gb::Encoding encoding, char ch) {
  if (encoding == gb::Encoding::Utf16Le) {
    raw.push_back(ch);
    raw.push_back('\0');
  } else if (encoding == gb::Encoding::Utf16Be) {
    raw.push_back('\0');
    raw.push_back(ch);
  } else {
    raw.push_back(ch);
  }
}

const char* multilingualPhrase(gb::Encoding encoding, std::uint64_t salt) {
  static const char* kUtf8Phrases[] = {
      "云南保山｜Catuai水洗",
      "埃塞俄比亚耶加雪菲｜日晒",
      "哥伦比亚慧兰｜蜜处理",
      "哥斯达黎加塔拉珠｜厌氧",
      "肯尼亚涅里｜SL28",
  };
  static const char* kLatin1Phrases[] = {
      "Cote d'Ivoire - Cafe Bourbon",
      "Brazil Cerrado - Natural",
      "Costa Rica Tarrazu - Honey",
  };
  static const char* kAsciiPhrases[] = {
      "Kenya Nyeri washed lot",
      "Colombia Huila honey",
      "Brazil Cerrado natural",
  };
  if (encoding == gb::Encoding::Latin1) {
    return kLatin1Phrases[salt % (sizeof(kLatin1Phrases) /
                                   sizeof(kLatin1Phrases[0]))];
  }
  if (encoding == gb::Encoding::Ascii) {
    return kAsciiPhrases[salt % (sizeof(kAsciiPhrases) /
                                  sizeof(kAsciiPhrases[0]))];
  }
  return kUtf8Phrases[salt % (sizeof(kUtf8Phrases) /
                                sizeof(kUtf8Phrases[0]))];
}

GenField makeSizedField(gb::Encoding encoding, std::size_t desired,
                        std::uint64_t salt, bool force_escaped_pipe) {
  GenField field;
  field.encoding = encoding;
  const std::size_t unit = sourceUnit(encoding);
  desired = std::max<std::size_t>(4, std::min<std::size_t>(4096, desired));
  if (unit == 2 && (desired & 1U) != 0) {
    --desired;
  }

  std::size_t pipe_reserve = 0;
  if (force_escaped_pipe && desired >= 8) {
    pipe_reserve = unit;
    desired -= pipe_reserve;
  }

  std::string base = unit == 2 ? "AB" : "Bean";
  std::string raw;
  if (!encodeFor(encoding, base, raw)) {
    throw std::runtime_error("base text cannot be represented");
  }
  field.value = base;

  std::string phrase(multilingualPhrase(encoding, salt));
  phrase += " #";
  phrase += std::to_string(salt % 10000);
  std::string phrase_raw;
  if (encodeFor(encoding, phrase, phrase_raw) &&
      raw.size() + phrase_raw.size() <= desired) {
    field.value += phrase;
    raw += phrase_raw;
  }

  static constexpr char kPad[] = "abcdefghijklmnopqrstuvwxyz0123456789";
  std::uint64_t pad_state = salt ^ 0xA5A5A5A55A5A5A5AULL;
  while (raw.size() < desired) {
    if (desired - raw.size() < unit) {
      break;
    }
    const char ch = kPad[pad_state % (sizeof(kPad) - 1)];
    pad_state = pad_state * 6364136223846793005ULL + 1;
    appendAsciiByte(raw, encoding, ch);
    field.value.push_back(ch);
  }

  if (pipe_reserve != 0) {
    field.value.push_back('|');
    appendAsciiByte(raw, encoding, '|');
  }
  field.raw = std::move(raw);
  return field;
}

GenField makeFixedField(gb::Encoding encoding, std::string value,
                        std::size_t desired) {
  GenField field;
  field.encoding = encoding;
  field.value = std::move(value);
  desired = std::max<std::size_t>(4, std::min<std::size_t>(4096, desired));
  if (!encodeFor(encoding, field.value, field.raw)) {
    throw std::runtime_error("fixed field text cannot be represented");
  }
  if (field.raw.size() > desired) {
    desired = std::min<std::size_t>(4096, field.raw.size());
  }
  static constexpr char kPad[] = "abcdefghijklmnopqrstuvwxyz0123456789";
  while (field.raw.size() < desired) {
    const std::size_t unit = sourceUnit(encoding);
    if (desired - field.raw.size() < unit) {
      break;
    }
    const char ch = kPad[(field.raw.size() + field.value.size()) %
                         (sizeof(kPad) - 1)];
    appendAsciiByte(field.raw, encoding, ch);
    field.value.push_back(ch);
  }
  return field;
}

struct OriginSpec {
  const char* utf8_name;
  const char* latin1_name;
  gb::Encoding encoding;
};

struct BatchChoice {
  std::size_t batch_index = 0;
  std::size_t origin_index = 0;
  std::string batch_id;
};

BatchChoice chooseBatch(std::uint64_t frame_index) {
  const std::size_t batch_index =
      static_cast<std::size_t>((frame_index / 8) % 32);
  BatchChoice choice;
  choice.batch_index = batch_index;
  choice.origin_index = batch_index / 4;
  char buffer[32];
  std::snprintf(buffer, sizeof(buffer), "B%05zu", batch_index);
  choice.batch_id = buffer;
  return choice;
}

const OriginSpec& chooseOrigin(std::size_t origin_index) {
  static constexpr OriginSpec kOrigins[] = {
      {"云南保山|origin", "Yunnan Baoshan|origin", gb::Encoding::Utf8},
      {"埃塞俄比亚·耶加雪菲|origin", "Ethiopia Yirgacheffe|origin",
       gb::Encoding::Gb18030},
      {"哥伦比亚·慧兰|origin", "Colombia Huila|origin",
       gb::Encoding::Utf16Le},
      {"Côte d'Ivoire|origin", "Côte d'Ivoire|origin",
       gb::Encoding::Latin1},
      {"哥斯达黎加·塔拉珠|origin", "Costa Rica Tarrazu|origin",
       gb::Encoding::Utf16Be},
      {"肯尼亚·涅里|origin", "Kenya Nyeri|origin", gb::Encoding::Utf8},
      {"巴西·喜拉多|origin", "Brazil Cerrado|origin",
       gb::Encoding::Gb18030},
      {"危地马拉·安提瓜|origin", "Guatemala Antigua|origin",
       gb::Encoding::Utf8},
  };
  return kOrigins[origin_index % (sizeof(kOrigins) / sizeof(kOrigins[0]))];
}

gb::Encoding chooseEncoding(std::size_t field_index, std::uint64_t salt) {
  static constexpr gb::Encoding kMixed[] = {
      gb::Encoding::Utf8,     gb::Encoding::Gb18030,
      gb::Encoding::Utf16Le,  gb::Encoding::Latin1,
      gb::Encoding::Utf16Be,  gb::Encoding::Ascii,
  };
  if (field_index == 0) {
    return gb::Encoding::Utf8;
  }
  if (field_index == 2 || field_index == 4) {
    return gb::Encoding::Ascii;
  }
  return kMixed[(salt + field_index * 7) %
                (sizeof(kMixed) / sizeof(kMixed[0]))];
}

std::size_t chooseTarget(std::size_t field_index, std::uint64_t salt,
                         bool want_max, bool want_min) {
  if (want_max) {
    return 4096;
  }
  if (want_min) {
    return 4;
  }
  if (field_index == 1) {
    return 32 + salt % 384;
  }
  if (field_index == 5) {
    return 512 + salt % 3585;
  }
  return 32 + salt % (4096 - 32 + 1);
}

GenField makeInvalidUtf8Field() {
  GenField field;
  field.encoding = gb::Encoding::Utf8;
  field.value = "origin=\xE4\xBA\x91\xE5\x8D\x97|bean=Catuai;";
  field.raw = field.value;
  const std::size_t prefix_size = field.raw.size();
  field.raw.push_back(static_cast<char>(0x80));
  field.raw.push_back(static_cast<char>(0xFF));
  field.raw.push_back(static_cast<char>(0x80));
  field.value.append(kReplacement);
  const std::string suffix = ";note=clean";
  field.raw += suffix;
  field.value += suffix;
  field.failures.push_back(
      {prefix_size, 3, gb::FailureCategory::InvalidByte});
  return field;
}

GenField makeUnconvertibleUtf16Field() {
  GenField field;
  field.encoding = gb::Encoding::Utf16Le;
  const std::string prefix = "bean=Catuai|process=Washed;";
  const std::string suffix = ";note=clean";
  std::string prefix_raw;
  std::string suffix_raw;
  if (!gb::encodeUtf8ToUtf16(prefix, false, prefix_raw) ||
      !gb::encodeUtf8ToUtf16(suffix, false, suffix_raw)) {
    throw std::runtime_error("cannot create UTF-16 failure sample");
  }
  field.raw = prefix_raw;
  const std::size_t prefix_size = field.raw.size();
  field.raw.push_back(static_cast<char>(0x00));
  field.raw.push_back(static_cast<char>(0xD8));
  field.raw += suffix_raw;
  field.value = prefix;
  field.value.append(kReplacement);
  field.value += suffix;
  field.failures.push_back(
      {prefix_size, 2, gb::FailureCategory::Unconvertible});
  return field;
}

GenField makeOverlongField() {
  GenField field;
  field.encoding = gb::Encoding::Utf8;
  std::string text = "overlong|batch=escape;";
  text.reserve(4200);
  while (text.size() < 4200) {
    text.push_back('x');
  }
  field.raw = text;
  field.value = text.substr(0, gb::kMaxFieldBytes);
  field.value.append(kReplacement);
  field.failures.push_back(
      {gb::kMaxFieldBytes, text.size() - gb::kMaxFieldBytes,
       gb::FailureCategory::FieldTooLong});
  return field;
}

FrameSpec makeNormalFrame(std::uint64_t frame_index, std::size_t field_count,
                          bool want_max, bool want_min, const std::string& profile) {
  FrameSpec frame;
  frame.fields.reserve(field_count);
  Rng frame_rng(0xC0FFEEULL + frame_index * 1315423911ULL);
  for (std::size_t i = 0; i < field_count; ++i) {
    const gb::Encoding encoding = chooseEncoding(i, frame_index + i);
    const std::size_t target =
        chooseTarget(i, frame_rng.next(), want_max, want_min);
    frame.fields.push_back(
        makeSizedField(encoding, target, frame_rng.next(), i == 1));
  }
  if (field_count >= 2) {
    const BatchChoice batch = chooseBatch(frame_index);
    if (want_min) {
      char batch_id[8];
      char origin_id[8];
      std::snprintf(batch_id, sizeof(batch_id), "B%03zu",
                    batch.batch_index);
      std::snprintf(origin_id, sizeof(origin_id), "O%03zu",
                    batch.origin_index);
      frame.fields[0] =
          makeFixedField(gb::Encoding::Utf8, batch_id, 4);
      frame.fields[1] =
          makeFixedField(gb::Encoding::Latin1, origin_id, 4);
    } else {
      const OriginSpec& origin = chooseOrigin(batch.origin_index);
      const std::size_t origin_target = want_max ? 4096 : 4;
      const char* origin_text =
          origin.encoding == gb::Encoding::Latin1 ? origin.latin1_name
                                                  : origin.utf8_name;
      frame.fields[0] = makeFixedField(
          gb::Encoding::Utf8, batch.batch_id, want_max ? 4096 : 4);
      frame.fields[1] =
          makeFixedField(origin.encoding, origin_text, origin_target);
    }
  }
  if (profile == "mixed") {
    if (field_count >= 2 && frame_index % 73 == 5) {
      const std::size_t victim = std::min<std::size_t>(4, field_count - 1);
      frame.fields[victim] = makeInvalidUtf8Field();
    } else if (field_count >= 3 && frame_index % 89 == 7) {
      frame.fields[2] = makeUnconvertibleUtf16Field();
    } else if (field_count >= 4 && frame_index % 107 == 11) {
      const std::size_t victim = std::min<std::size_t>(3, field_count - 1);
      frame.fields[victim] = makeOverlongField();
    }
  }
  return frame;
}

FrameSpec makeFrame(std::uint64_t frame_index, const Options& options) {
  const std::string& profile = options.profile;
  if (profile == "mixed") {
    const std::size_t fields = 2 + (frame_index % 63);
    return makeNormalFrame(frame_index, fields, false, false, profile);
  }
  if (profile == "min") {
    return makeNormalFrame(frame_index, 2, false, true, profile);
  }
  if (profile == "max") {
    return makeNormalFrame(frame_index, 64, true, false, profile);
  }
  if (profile == "jump") {
    static constexpr std::size_t kCounts[] = {2, 64, 2, 64, 63, 3, 64, 2};
    static constexpr bool kMin[] = {true, false, false, true,
                                    true, false, false, true};
    static constexpr bool kMax[] = {false, true, true, false,
                                    false, true, true, false};
    const std::size_t idx = static_cast<std::size_t>(frame_index) % 8;
    return makeNormalFrame(frame_index, kCounts[idx], kMax[idx], kMin[idx],
                           profile);
  }
  if (profile == "single") {
    return makeNormalFrame(frame_index, 2, false, true, profile);
  }
  if (profile == "partial") {
    static constexpr std::size_t kCounts[] = {2, 4, 8, 64, 3};
    return makeNormalFrame(frame_index, kCounts[frame_index % 5], false,
                           frame_index == 0, profile);
  }
  if (profile == "edge") {
    if (frame_index == 0) {
      FrameSpec empty;
      empty.synthetic_empty = true;
      return empty;
    }
    if (frame_index == 1) {
      FrameSpec single;
      single.fields.push_back(
          makeSizedField(gb::Encoding::Utf8, 4, 1, false));
      return single;
    }
    if (frame_index == 3) {
      return makeNormalFrame(frame_index, 64, true, false, "edge");
    }
    if (frame_index == 4) {
      return makeNormalFrame(frame_index, 2, false, true, "edge");
    }
    if (frame_index == 5) {
      FrameSpec failed = makeNormalFrame(frame_index, 6, false, false, "edge");
      failed.fields[4] = makeInvalidUtf8Field();
      return failed;
    }
    if (frame_index == 6) {
      FrameSpec overlong = makeNormalFrame(frame_index, 5, false, false, "edge");
      overlong.fields[3] = makeOverlongField();
      return overlong;
    }
    if (frame_index == 7) {
      return makeNormalFrame(frame_index, 64, false, true, "edge");
    }
    if (frame_index == 8) {
      return makeNormalFrame(frame_index, 65, false, true, "edge");
    }
    return makeNormalFrame(frame_index, 2 + frame_index % 63,
                           frame_index % 2 != 0, false, "edge");
  }
  throw std::runtime_error("unknown profile: " + profile);
}

void appendEscapedRaw(std::string& line, std::string_view raw) {
  for (const char ch : raw) {
    switch (ch) {
      case '\\':
        line.append("\\\\");
        break;
      case '|':
        line.append("\\|");
        break;
      case '\n':
        line.append("\\n");
        break;
      case '\r':
        line.append("\\r");
        break;
      case '\t':
        line.append("\\t");
        break;
      default:
        line.push_back(ch);
        break;
    }
  }
}

std::string buildFrameLine(const FrameSpec& frame) {
  std::string line;
  for (std::size_t i = 0; i < frame.fields.size(); ++i) {
    if (i != 0) {
      line.push_back('|');
    }
    const GenField& field = frame.fields[i];
    line.append(gb::encodingName(field.encoding));
    line.push_back(':');
    appendEscapedRaw(line, field.raw);
  }
  return line;
}

void appendCategoryCounts(std::string& row, const gb::CategoryCounts& counts) {
  row.push_back('\t');
  gb::appendUnsigned(row, counts.invalid_byte);
  row.push_back('\t');
  gb::appendUnsigned(row, counts.unconvertible);
  row.push_back('\t');
  gb::appendUnsigned(row, counts.truncated_sequence);
  row.push_back('\t');
  gb::appendUnsigned(row, counts.field_too_long);
  row.push_back('\t');
  gb::appendUnsigned(row, counts.field_too_short);
  row.push_back('\t');
  gb::appendUnsigned(row, counts.empty_frame);
  row.push_back('\t');
  gb::appendUnsigned(row, counts.too_few_fields);
  row.push_back('\t');
  gb::appendUnsigned(row, counts.too_many_fields);
  row.push_back('\t');
  gb::appendUnsigned(row, counts.unknown_encoding);
}

class ReferenceBook {
 public:
  explicit ReferenceBook(Writers& writers) : writers_(writers) {}

  void addFrame(std::uint64_t frame_index, const FrameSpec& frame,
                std::uint64_t& total_failures) {
    std::string row;
    std::uint64_t frame_failures = 0;
    std::uint64_t ok_fields = 0;
    std::uint64_t failed_fields = 0;
    gb::CategoryCounts frame_categories;
    std::string batch_value;
    std::string origin_value;

    for (std::size_t i = 0; i < frame.fields.size(); ++i) {
      const GenField& field = frame.fields[i];
      const std::string name = gb::fieldName(i);
      const bool ok = field.failures.empty();
      const char* status = ok ? "ok" : (field.value.empty() ? "failed" : "partial");
      if (i == 0) {
        batch_value = field.value;
      } else if (i == 1) {
        origin_value = field.value;
      }

      row.clear();
      gb::appendUnsigned(row, frame_index);
      row.push_back('\t');
      gb::appendUnsigned(row, i);
      row.push_back('\t');
      row.append(name);
      row.push_back('\t');
      row.append(gb::encodingName(field.encoding));
      row.push_back('\t');
      row.append(status);
      row.push_back('\t');
      gb::appendTsvEscaped(row, field.value);
      row.push_back('\n');
      writers_.values->append(row);

      if (ok) {
        ++ok_fields;
      } else {
        ++failed_fields;
        frame_failures += field.failures.size();
        total_failures += field.failures.size();
        for (const auto& failure : field.failures) {
          frame_categories.add(failure.category);
          row.clear();
          gb::appendUnsigned(row, frame_index);
          row.push_back('\t');
          gb::appendUnsigned(row, i);
          row.push_back('\t');
          row.append(name);
          row.push_back('\t');
          row.append(gb::encodingName(field.encoding));
          row.push_back('\t');
          gb::appendUnsigned(row, failure.offset);
          row.push_back('\t');
          gb::appendUnsigned(row, failure.length);
          row.push_back('\t');
          row.append(gb::categoryName(failure.category));
          row.push_back('\n');
          writers_.failures->append(row);
        }
      }
    }

    std::string frame_status;
    std::vector<gb::Failure> synthetic;
    if (frame.fields.empty()) {
      frame_status = "empty_frame";
      synthetic.push_back({0, 0, gb::FailureCategory::EmptyFrame});
    } else if (frame.fields.size() < gb::kMinFields) {
      frame_status = "too_few_fields";
      synthetic.push_back({0, 0, gb::FailureCategory::TooFewFields});
    } else if (frame.fields.size() > gb::kMaxFields) {
      frame_status = "too_many_fields";
      synthetic.push_back({0, 0, gb::FailureCategory::TooManyFields});
    } else {
      frame_status = frame_failures == 0 ? "ok" : "partial";
    }
    for (const auto& failure : synthetic) {
      frame_categories.add(failure.category);
      row.clear();
      gb::appendUnsigned(row, frame_index);
      row.append("\t-1\tframe\t-\t");
      gb::appendUnsigned(row, failure.offset);
      row.push_back('\t');
      gb::appendUnsigned(row, failure.length);
      row.push_back('\t');
      row.append(gb::categoryName(failure.category));
      row.push_back('\n');
      writers_.failures->append(row);
    }
    frame_failures += synthetic.size();
    total_failures += synthetic.size();

    row.clear();
    gb::appendUnsigned(row, frame_index);
    row.push_back('\t');
    gb::appendUnsigned(row, frame.fields.size());
    row.push_back('\t');
    gb::appendTsvEscaped(row, valueOrMarker(batch_value));
    row.push_back('\t');
    gb::appendTsvEscaped(row, valueOrMarker(origin_value));
    row.push_back('\t');
    row.append(frame_status);
    row.push_back('\t');
    gb::appendUnsigned(row, ok_fields);
    row.push_back('\t');
    gb::appendUnsigned(row, failed_fields);
    row.push_back('\t');
    gb::appendUnsigned(row, frame_failures);
    row.push_back('\n');
    writers_.frame_rows->append(row);

    const std::string batch = valueOrMarker(batch_value);
    const std::string origin = valueOrMarker(origin_value);
    auto& batch_entry = batches_[{origin, batch}];
    batch_entry.origin = origin;
    batch_entry.batch = batch;
    ++batch_entry.frames;
    batch_entry.fields_total += frame.fields.size();
    batch_entry.fields_ok += ok_fields;
    batch_entry.failed_fields += failed_fields;
    batch_entry.failures += frame_failures;
    batch_entry.categories.invalid_byte += frame_categories.invalid_byte;
    batch_entry.categories.unconvertible += frame_categories.unconvertible;
    batch_entry.categories.truncated_sequence +=
        frame_categories.truncated_sequence;
    batch_entry.categories.field_too_long += frame_categories.field_too_long;
    batch_entry.categories.field_too_short += frame_categories.field_too_short;
    batch_entry.categories.empty_frame += frame_categories.empty_frame;
    batch_entry.categories.too_few_fields += frame_categories.too_few_fields;
    batch_entry.categories.too_many_fields += frame_categories.too_many_fields;
    batch_entry.categories.unknown_encoding +=
        frame_categories.unknown_encoding;
    if (frame_status == "ok") {
      ++batch_entry.trusted_frames;
    }
  }

  void writeAggregates() {
    for (const auto& entry : batches_) {
      const auto& batch = entry.second;
      auto& origin = origins_[batch.origin];
      origin.origin = batch.origin;
      ++origin.batches;
      origin.frames += batch.frames;
      origin.trusted_frames += batch.trusted_frames;
      origin.fields_total += batch.fields_total;
      origin.fields_ok += batch.fields_ok;
      origin.failed_fields += batch.failed_fields;
      origin.failures += batch.failures;
      origin.categories.invalid_byte += batch.categories.invalid_byte;
      origin.categories.unconvertible += batch.categories.unconvertible;
      origin.categories.truncated_sequence +=
          batch.categories.truncated_sequence;
      origin.categories.field_too_long += batch.categories.field_too_long;
      origin.categories.field_too_short += batch.categories.field_too_short;
      origin.categories.empty_frame += batch.categories.empty_frame;
      origin.categories.too_few_fields += batch.categories.too_few_fields;
      origin.categories.too_many_fields += batch.categories.too_many_fields;
      origin.categories.unknown_encoding += batch.categories.unknown_encoding;
    }

    writers_.batches->append(gb::kBatchesHeader);
    std::string row;
    for (const auto& entry : batches_) {
      const auto& batch = entry.second;
      row.clear();
      gb::appendTsvEscaped(row, batch.origin);
      row.push_back('\t');
      gb::appendTsvEscaped(row, batch.batch);
      row.push_back('\t');
      gb::appendUnsigned(row, batch.frames);
      row.push_back('\t');
      gb::appendUnsigned(row, batch.trusted_frames);
      row.push_back('\t');
      gb::appendUnsigned(row, batch.fields_total);
      row.push_back('\t');
      gb::appendUnsigned(row, batch.fields_ok);
      row.push_back('\t');
      gb::appendUnsigned(row, batch.failed_fields);
      row.push_back('\t');
      gb::appendUnsigned(row, batch.failures);
      row.push_back('\t');
      gb::appendRate(row, batch.fields_ok, batch.fields_total);
      row.push_back('\t');
      gb::appendRate(row, batch.trusted_frames, batch.frames);
      row.push_back('\t');
      row.append(batch.trusted_frames == batch.frames ? "yes" : "no");
      appendCategoryCounts(row, batch.categories);
      row.push_back('\n');
      writers_.batches->append(row);
    }

    writers_.origins->append(gb::kOriginsHeader);
    for (const auto& entry : origins_) {
      const auto& origin = entry.second;
      row.clear();
      gb::appendTsvEscaped(row, origin.origin);
      row.push_back('\t');
      gb::appendUnsigned(row, origin.batches);
      row.push_back('\t');
      gb::appendUnsigned(row, origin.frames);
      row.push_back('\t');
      gb::appendUnsigned(row, origin.trusted_frames);
      row.push_back('\t');
      gb::appendUnsigned(row, origin.fields_total);
      row.push_back('\t');
      gb::appendUnsigned(row, origin.fields_ok);
      row.push_back('\t');
      gb::appendUnsigned(row, origin.failed_fields);
      row.push_back('\t');
      gb::appendUnsigned(row, origin.failures);
      row.push_back('\t');
      gb::appendRate(row, origin.fields_ok, origin.fields_total);
      row.push_back('\t');
      gb::appendRate(row, origin.trusted_frames, origin.frames);
      appendCategoryCounts(row, origin.categories);
      row.push_back('\n');
      writers_.origins->append(row);
    }
  }

 private:
  Writers& writers_;
  gb::BatchMap batches_;
  gb::OriginMap origins_;
};

}  // namespace

int main(int argc, char** argv) {
  Options options;
  std::string option_error;
  if (!parseOptions(argc, argv, options, option_error)) {
    std::fprintf(stderr, "gb_generate: %s\n", option_error.c_str());
    printUsage(stderr);
    return 2;
  }

  if (options.profile != "mixed" && options.profile != "min" &&
      options.profile != "max" && options.profile != "jump" &&
      options.profile != "single" && options.profile != "partial" &&
      options.profile != "empty" && options.profile != "edge") {
    std::fprintf(stderr, "gb_generate: unknown profile %s\n",
                 options.profile.c_str());
    return 2;
  }

  std::uint64_t planned_frames = options.frames;
  if (planned_frames == 0 && options.target_bytes == 0) {
    if (options.profile == "empty") {
      planned_frames = 0;
    } else if (options.profile == "single") {
      planned_frames = 1;
    } else if (options.profile == "jump") {
      planned_frames = 8;
    } else if (options.profile == "partial") {
      planned_frames = 5;
    } else if (options.profile == "edge") {
      planned_frames = 10;
    } else {
      planned_frames = options.profile == "max" ? 256 : 1024;
    }
  }
  if (options.profile == "empty") {
    planned_frames = 0;
  } else if (options.profile == "single" && planned_frames == 0) {
    planned_frames = 1;
  } else if (options.profile == "jump" && planned_frames == 0) {
    planned_frames = 8;
  } else if (options.profile == "partial" && planned_frames == 0) {
    planned_frames = 5;
  } else if (options.profile == "edge" && planned_frames == 0) {
    planned_frames = 10;
  }

  SinkFiles files;
  Writers writers;
  try {
    std::filesystem::create_directories(options.output_dir);
    const auto frames_path =
        std::filesystem::path(options.output_dir) / "frames.gbf";
    files.frames = std::fopen(frames_path.string().c_str(), "wb");
    if (files.frames == nullptr) {
      throw std::runtime_error("cannot create frames.gbf");
    }
    writers.frames = new gb::BufferedWriter(files.frames, 1U << 20);

    if (options.write_reference) {
      const auto reference_dir =
          std::filesystem::path(options.output_dir) / "reference";
      std::filesystem::create_directories(reference_dir);
      files.values = std::fopen(
          (reference_dir / "values.tsv").string().c_str(), "wb");
      files.failures = std::fopen(
          (reference_dir / "failures.tsv").string().c_str(), "wb");
      files.frame_rows = std::fopen(
          (reference_dir / "frames.tsv").string().c_str(), "wb");
      files.batches = std::fopen(
          (reference_dir / "batches.tsv").string().c_str(), "wb");
      files.origins = std::fopen(
          (reference_dir / "origins.tsv").string().c_str(), "wb");
      if (files.values == nullptr || files.failures == nullptr ||
          files.frame_rows == nullptr || files.batches == nullptr ||
          files.origins == nullptr) {
        throw std::runtime_error("cannot create reference files");
      }
      writers.values = new gb::BufferedWriter(files.values, 1U << 20);
      writers.failures = new gb::BufferedWriter(files.failures, 1U << 16);
      writers.frame_rows = new gb::BufferedWriter(files.frame_rows, 1U << 20);
      writers.batches = new gb::BufferedWriter(files.batches, 1U << 16);
      writers.origins = new gb::BufferedWriter(files.origins, 1U << 16);
      writers.values->append(gb::kValuesHeader);
      writers.failures->append(gb::kFailuresHeader);
      writers.frame_rows->append(gb::kFramesHeader);
    }

    ReferenceBook book(writers);
    std::uint64_t produced_bytes = 0;
    std::uint64_t produced_frames = 0;
    std::uint64_t produced_fields = 0;
    std::uint64_t produced_failures = 0;
    std::string line;
    while ((planned_frames != 0 && produced_frames < planned_frames) ||
           (planned_frames == 0 && options.target_bytes != 0 &&
            produced_bytes < options.target_bytes)) {
      FrameSpec frame = makeFrame(produced_frames, options);
      line = buildFrameLine(frame);
      bool omit_newline = options.omit_final_newline;
      if (options.profile == "partial" || options.profile == "edge") {
        const bool last = planned_frames != 0 &&
                          produced_frames + 1 == planned_frames;
        omit_newline = last;
      }
      writers.frames->append(line);
      if (!omit_newline) {
        writers.frames->append("\n", 1);
      }
      produced_bytes += line.size() + (omit_newline ? 0 : 1);
      produced_fields += frame.fields.size();
      if (options.write_reference) {
        book.addFrame(produced_frames, frame, produced_failures);
      } else {
        for (const auto& field : frame.fields) {
          produced_failures += field.failures.size();
        }
        if (frame.fields.empty() || frame.fields.size() < gb::kMinFields ||
            frame.fields.size() > gb::kMaxFields) {
          ++produced_failures;
        }
      }
      ++produced_frames;
    }

    writers.frames->flush();
    std::fclose(files.frames);
    files.frames = nullptr;
    if (options.write_reference) {
      for (auto* writer : {writers.values, writers.failures,
                           writers.frame_rows, writers.batches,
                           writers.origins}) {
        if (writer != nullptr) {
          writer->flush();
        }
      }
      book.writeAggregates();
      writers.batches->flush();
      writers.origins->flush();
      for (std::FILE* file :
           {files.values, files.failures, files.frame_rows, files.batches,
            files.origins}) {
        if (file != nullptr) {
          std::fclose(file);
        }
      }
      files.values = nullptr;
      files.failures = nullptr;
      files.frame_rows = nullptr;
      files.batches = nullptr;
      files.origins = nullptr;
    }

    const auto manifest_path =
        std::filesystem::path(options.output_dir) / "manifest.txt";
    std::ofstream manifest(manifest_path, std::ios::binary);
    manifest << "generator=gb_generate-v1\n";
    manifest << "seed=" << options.seed << "\n";
    manifest << "profile=" << options.profile << "\n";
    manifest << "frames=" << produced_frames << "\n";
    manifest << "fields=" << produced_fields << "\n";
    manifest << "bytes=" << produced_bytes << "\n";
    manifest << "failures=" << produced_failures << "\n";
    manifest << "reference=" << (options.write_reference ? 1 : 0) << "\n";
    manifest << "omit_final_newline="
             << (options.omit_final_newline || options.profile == "partial" ||
                         options.profile == "edge"
                     ? 1
                     : 0)
             << "\n";
    manifest.close();
    if (!manifest) {
      throw std::runtime_error("cannot write manifest.txt");
    }

    if (!options.quiet) {
      std::fprintf(
          stdout,
          "seed=%llu profile=%s frames=%llu fields=%llu failures=%llu "
          "bytes=%llu reference=%d\n",
          static_cast<unsigned long long>(options.seed),
          options.profile.c_str(),
          static_cast<unsigned long long>(produced_frames),
          static_cast<unsigned long long>(produced_fields),
          static_cast<unsigned long long>(produced_failures),
          static_cast<unsigned long long>(produced_bytes),
          options.write_reference ? 1 : 0);
    }
  } catch (const std::exception& exception) {
    if (files.frames != nullptr) {
      std::fclose(files.frames);
    }
    for (std::FILE* file :
         {files.values, files.failures, files.frame_rows, files.batches,
          files.origins}) {
      if (file != nullptr) {
        std::fclose(file);
      }
    }
    std::fprintf(stderr, "gb_generate: %s\n", exception.what());
    return 1;
  }
  return 0;
}
