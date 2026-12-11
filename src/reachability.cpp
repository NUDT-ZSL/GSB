#include "glacier/reachability.hpp"

#include <algorithm>
#include <array>
#include <charconv>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <fcntl.h>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <limits>
#include <map>
#include <optional>
#include <queue>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <sys/mman.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <unistd.h>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

namespace glacier {
namespace {

constexpr std::uint32_t kNoId = UINT32_MAX;

std::string_view Trim(std::string_view text) {
  if (text.size() >= 3 &&
      static_cast<unsigned char>(text[0]) == 0xEF &&
      static_cast<unsigned char>(text[1]) == 0xBB &&
      static_cast<unsigned char>(text[2]) == 0xBF) {
    text.remove_prefix(3);
  }
  while (!text.empty()) {
    const unsigned char ch = static_cast<unsigned char>(text.front());
    if (ch == ' ' || ch == '\t' || ch == '\r' || ch == '\n' || ch == '\f' ||
        ch == '\v') {
      text.remove_prefix(1);
    } else {
      break;
    }
  }
  while (!text.empty()) {
    const unsigned char ch = static_cast<unsigned char>(text.back());
    if (ch == ' ' || ch == '\t' || ch == '\r' || ch == '\n' || ch == '\f' ||
        ch == '\v') {
      text.remove_suffix(1);
    } else {
      break;
    }
  }
  return text;
}

bool EqualsAsciiIgnoreCase(std::string_view lhs, std::string_view rhs) {
  if (lhs.size() != rhs.size()) {
    return false;
  }
  for (std::size_t i = 0; i < lhs.size(); ++i) {
    char a = lhs[i];
    char b = rhs[i];
    if (a >= 'A' && a <= 'Z') {
      a = static_cast<char>(a - 'A' + 'a');
    }
    if (b >= 'A' && b <= 'Z') {
      b = static_cast<char>(b - 'A' + 'a');
    }
    if (a != b) {
      return false;
    }
  }
  return true;
}

std::string NormalizeHeader(std::string_view text) {
  std::string result;
  result.reserve(text.size());
  for (char raw : text) {
    const unsigned char ch = static_cast<unsigned char>(raw);
    if (ch == ' ' || ch == '\t' || ch == '_' || ch == '-' || ch == ':' ||
        ch == '.') {
      continue;
    }
    if (ch >= 'A' && ch <= 'Z') {
      result.push_back(static_cast<char>(ch - 'A' + 'a'));
    } else {
      result.push_back(static_cast<char>(ch));
    }
  }
  return result;
}

std::vector<std::string_view> SplitTabs(std::string_view line) {
  std::vector<std::string_view> fields;
  std::size_t begin = 0;
  while (true) {
    const std::size_t tab = line.find('\t', begin);
    if (tab == std::string_view::npos) {
      fields.push_back(line.substr(begin));
      break;
    }
    fields.push_back(line.substr(begin, tab - begin));
    begin = tab + 1;
  }
  return fields;
}

bool IsTruthyFlag(std::string_view raw) {
  const std::string_view value = Trim(raw);
  if (value.empty()) {
    return false;
  }
  if (EqualsAsciiIgnoreCase(value, "1") || EqualsAsciiIgnoreCase(value, "y") ||
      EqualsAsciiIgnoreCase(value, "yes") ||
      EqualsAsciiIgnoreCase(value, "true") ||
      EqualsAsciiIgnoreCase(value, "t") ||
      EqualsAsciiIgnoreCase(value, "missing") ||
      EqualsAsciiIgnoreCase(value, "missing_flag") ||
      EqualsAsciiIgnoreCase(value, "是") || value == "缺测" ||
      value == "有" || value == "真") {
    return true;
  }
  if (EqualsAsciiIgnoreCase(value, "0") || EqualsAsciiIgnoreCase(value, "n") ||
      EqualsAsciiIgnoreCase(value, "no") ||
      EqualsAsciiIgnoreCase(value, "false") ||
      EqualsAsciiIgnoreCase(value, "f") || value == "否" ||
      value == "完整" || value == "无" || value == "0.0") {
    return false;
  }
  char* end = nullptr;
  std::string copy(value);
  const double number = std::strtod(copy.c_str(), &end);
  return end != copy.c_str() && *end == '\0' && number != 0.0;
}

bool ParseWeightPositive(std::string_view raw) {
  const std::string_view value = Trim(raw);
  if (value.empty()) {
    return true;
  }
  std::string copy(value);
  char* end = nullptr;
  const double number = std::strtod(copy.c_str(), &end);
  if (end == copy.c_str() || *end != '\0') {
    return false;
  }
  return number > 0.0;
}

std::uint32_t ParseLineNumber(std::string_view raw, bool* ok) {
  std::string_view value = Trim(raw);
  std::uint32_t result = 0;
  const auto parsed =
      std::from_chars(value.data(), value.data() + value.size(), result);
  *ok = parsed.ec == std::errc{} && parsed.ptr == value.data() + value.size() &&
        result > 0;
  return *ok ? result : 0;
}

std::size_t FindColumn(const std::vector<std::string>& normalized,
                       std::initializer_list<std::string_view> aliases) {
  for (std::size_t i = 0; i < normalized.size(); ++i) {
    for (std::string_view alias : aliases) {
      if (normalized[i] == alias) {
        return i;
      }
    }
  }
  return std::string::npos;
}

struct SegmentColumns {
  std::size_t id = 0;
  std::size_t start = 1;
  std::size_t end = 2;
  std::size_t upstream = 3;
  std::size_t downstream = 4;
  std::size_t weight = 5;
  std::size_t missing = 6;
  bool has_header = false;
};

SegmentColumns DetectSegmentColumns(std::string_view line) {
  SegmentColumns columns;
  const auto fields = SplitTabs(line);
  std::vector<std::string> normalized;
  normalized.reserve(fields.size());
  for (std::string_view field : fields) {
    normalized.push_back(NormalizeHeader(Trim(field)));
  }
  const std::size_t id =
      FindColumn(normalized, {"segmentid", "segment", "segid", "id",
                               "segmentcode", "区段编号", "区段id", "段编号",
                               "区段码"});
  const std::size_t upstream =
      FindColumn(normalized, {"upstreamrefs", "upstream", "upstreamsegments",
                              "upstreamids", "上游区段引用", "上游引用",
                              "上游区段", "上游编号"});
  const std::size_t downstream =
      FindColumn(normalized, {"downstreamrefs", "downstream",
                              "downstreamsegments", "downstreamids",
                              "下游区段引用", "下游引用", "下游区段",
                              "下游编号"});
  if (id != std::string::npos && upstream != std::string::npos &&
      downstream != std::string::npos) {
    columns.id = id;
    columns.upstream = upstream;
    columns.downstream = downstream;
    columns.has_header = true;
    const std::size_t start =
        FindColumn(normalized, {"observationstart", "starttime", "start",
                                "begintime", "观测起始时刻", "观测开始时刻",
                                "开始时刻", "起始时刻"});
    const std::size_t end =
        FindColumn(normalized, {"observationend", "endtime", "end",
                                "finishtime", "观测结束时刻", "观测终止时刻",
                                "结束时刻", "终止时刻"});
    const std::size_t weight =
        FindColumn(normalized, {"validsampleweight", "validweight",
                                "effectivesampleweight", "sampleweight",
                                "weight", "有效样本权重", "样本权重", "权重"});
    const std::size_t missing =
        FindColumn(normalized, {"missingflag", "ismissing", "missing",
                                "missingmark", "缺测标记", "缺测"});
    if (start != std::string::npos) {
      columns.start = start;
    }
    if (end != std::string::npos) {
      columns.end = end;
    }
    if (weight != std::string::npos) {
      columns.weight = weight;
    } else {
      columns.weight = std::string::npos;
    }
    if (missing != std::string::npos) {
      columns.missing = missing;
    } else {
      columns.missing = std::string::npos;
    }
    return columns;
  }

  columns.has_header = false;
  columns.id = 0;
  if (fields.size() >= 7) {
    columns.start = 1;
    columns.end = 2;
    columns.upstream = 3;
    columns.downstream = 4;
    columns.weight = 5;
    columns.missing = 6;
  } else if (fields.size() == 6) {
    columns.start = 1;
    columns.end = 2;
    columns.upstream = 3;
    columns.downstream = 4;
    columns.weight = 5;
    columns.missing = std::string::npos;
  } else if (fields.size() == 5) {
    columns.start = std::string::npos;
    columns.end = std::string::npos;
    columns.upstream = 1;
    columns.downstream = 2;
    columns.weight = 3;
    columns.missing = 4;
  } else if (fields.size() == 4) {
    columns.start = std::string::npos;
    columns.end = std::string::npos;
    columns.upstream = 1;
    columns.downstream = 2;
    columns.weight = 3;
    columns.missing = std::string::npos;
  } else {
    columns.start = std::string::npos;
    columns.end = std::string::npos;
    columns.upstream = 1;
    columns.downstream = 2;
    columns.weight = std::string::npos;
    columns.missing = std::string::npos;
  }
  return columns;
}

struct DisplacementColumns {
  std::size_t id = 0;
  std::size_t time = 1;
  std::size_t displacement = 2;
  std::size_t mask = 3;
  bool has_header = false;
};

DisplacementColumns DetectDisplacementColumns(std::string_view line) {
  DisplacementColumns columns;
  const auto fields = SplitTabs(line);
  std::vector<std::string> normalized;
  normalized.reserve(fields.size());
  for (std::string_view field : fields) {
    normalized.push_back(NormalizeHeader(Trim(field)));
  }
  const std::size_t id =
      FindColumn(normalized, {"segmentid", "segment", "segid", "id",
                               "segmentcode", "区段编号", "区段id", "段编号"});
  const std::size_t mask =
      FindColumn(normalized, {"validsamplemask", "validmask", "samplemask",
                              "mask", "valid", "有效采样掩码", "采样掩码",
                              "有效掩码"});
  if (id != std::string::npos && mask != std::string::npos) {
    columns.has_header = true;
    columns.id = id;
    columns.mask = mask;
    const std::size_t time =
        FindColumn(normalized, {"sampletime", "time", "timestamp",
                                "采样时刻", "采样时间", "时刻"});
    const std::size_t displacement =
        FindColumn(normalized, {"displacement", "scaleddisplacement",
                                "delta", "位移量", "缩比位移量",
                                "整数缩比位移量"});
    if (time != std::string::npos) {
      columns.time = time;
    }
    columns.displacement = displacement;
    return columns;
  }
  columns.has_header = false;
  columns.id = 0;
  columns.time = 1;
  columns.displacement = 2;
  columns.mask = fields.size() > 3 ? 3 : std::string::npos;
  return columns;
}

bool IsQueryHeader(std::string_view line) {
  const auto fields = SplitTabs(line);
  if (fields.size() < 2) {
    return false;
  }
  std::string first = NormalizeHeader(Trim(fields[0]));
  std::string second = NormalizeHeader(Trim(fields[1]));
  const bool first_ok =
      first == "source" || first == "start" || first == "from" ||
      first == "sourcesegment" || first == "起点" || first == "起始区段" ||
      first == "源区段" || first == "上游区段" || first == "起点区段";
  const bool second_ok =
      second == "target" || second == "end" || second == "to" ||
      second == "targetsegment" || second == "终点" || second == "结束区段" ||
      second == "目标区段" || second == "下游区段" || second == "终点区段";
  return first_ok && second_ok;
}

template <typename Callback>
void ForEachLine(std::string_view text, Callback&& callback) {
  std::size_t begin = 0;
  std::uint32_t line_number = 0;
  while (begin < text.size()) {
    const std::size_t newline = text.find('\n', begin);
    const std::size_t end =
        newline == std::string_view::npos ? text.size() : newline;
    std::string_view line = text.substr(begin, end - begin);
    if (!line.empty() && line.back() == '\r') {
      line.remove_suffix(1);
    }
    ++line_number;
    callback(line_number, line);
    if (newline == std::string_view::npos) {
      break;
    }
    begin = newline + 1;
  }
}

class MappedFile {
 public:
  MappedFile() = default;
  ~MappedFile() { Close(); }
  MappedFile(const MappedFile&) = delete;
  MappedFile& operator=(const MappedFile&) = delete;
  MappedFile(MappedFile&& other) noexcept
      : data_(other.data_), size_(other.size_), fd_(other.fd_) {
    other.data_ = nullptr;
    other.size_ = 0;
    other.fd_ = -1;
  }
  MappedFile& operator=(MappedFile&& other) noexcept {
    if (this != &other) {
      Close();
      data_ = other.data_;
      size_ = other.size_;
      fd_ = other.fd_;
      other.data_ = nullptr;
      other.size_ = 0;
      other.fd_ = -1;
    }
    return *this;
  }

  bool Open(const std::filesystem::path& path, std::string* error) {
    Close();
    fd_ = ::open(path.c_str(), O_RDONLY | O_CLOEXEC);
    if (fd_ < 0) {
      if (error != nullptr) {
        *error = "无法打开文件: " + path.string() + ": " + std::strerror(errno);
      }
      return false;
    }
    struct stat status {};
    if (::fstat(fd_, &status) != 0) {
      if (error != nullptr) {
        *error = "无法读取文件状态: " + path.string() + ": " +
                 std::strerror(errno);
      }
      Close();
      return false;
    }
    if (status.st_size < 0) {
      if (error != nullptr) {
        *error = "文件长度无效: " + path.string();
      }
      Close();
      return false;
    }
    size_ = static_cast<std::size_t>(status.st_size);
    if (size_ == 0) {
      data_ = "";
      return true;
    }
    void* mapped = ::mmap(nullptr, size_, PROT_READ, MAP_PRIVATE, fd_, 0);
    if (mapped == MAP_FAILED) {
      if (error != nullptr) {
        *error = "内存映射失败: " + path.string() + ": " +
                 std::strerror(errno);
      }
      data_ = nullptr;
      size_ = 0;
      Close();
      return false;
    }
    data_ = static_cast<const char*>(mapped);
    return true;
  }

  std::string_view view() const {
    return data_ == nullptr ? std::string_view{} : std::string_view(data_, size_);
  }
  std::size_t size() const { return size_; }

 private:
  void Close() {
    if (data_ != nullptr && size_ != 0) {
      ::munmap(const_cast<char*>(data_), size_);
    }
    data_ = nullptr;
    size_ = 0;
    if (fd_ >= 0) {
      ::close(fd_);
      fd_ = -1;
    }
  }

  const char* data_ = nullptr;
  std::size_t size_ = 0;
  int fd_ = -1;
};

class StringPool {
 public:
  static constexpr std::uint32_t kEmptyHash = 0x811c9dc5U;

  explicit StringPool(std::size_t expected) {
    arena_.reserve(expected * 12 + 64);
    offsets_.reserve(expected + 1);
    offsets_.push_back(0);
    std::size_t capacity = 16;
    while (capacity < expected + expected / 2 + 16) {
      capacity <<= 1;
    }
    table_.assign(capacity, Entry{});
    mask_ = capacity - 1;
  }

  static std::uint32_t Hash(std::string_view text) {
    std::uint32_t hash = kEmptyHash;
    for (char ch : text) {
      hash ^= static_cast<unsigned char>(ch);
      hash *= 16777619U;
    }
    return hash == 0 ? 1 : hash;
  }

  std::uint32_t Find(std::string_view text) const {
    const std::uint32_t hash = Hash(text);
    std::size_t slot = hash & mask_;
    while (true) {
      const Entry& entry = table_[slot];
      if (entry.index_plus_one == 0) {
        return kNoId;
      }
      if (entry.hash == hash && View(entry.index_plus_one - 1) == text) {
        return entry.index_plus_one - 1;
      }
      slot = (slot + 1) & mask_;
    }
  }

  std::uint32_t Intern(std::string_view text) {
    if (text.empty()) {
      return kNoId;
    }
    const std::uint32_t hash = Hash(text);
    std::size_t slot = hash & mask_;
    while (true) {
      Entry& entry = table_[slot];
      if (entry.index_plus_one == 0) {
        if ((count_ + 1) * 10 > (mask_ + 1) * 7) {
          Grow();
          slot = hash & mask_;
          continue;
        }
        if (arena_.size() + text.size() >
            static_cast<std::size_t>(UINT32_MAX)) {
          throw std::runtime_error("segment id arena exceeds 4 GiB");
        }
        const std::uint32_t index = static_cast<std::uint32_t>(offsets_.size() - 1);
        arena_.append(text);
        offsets_.push_back(static_cast<std::uint32_t>(arena_.size()));
        entry.hash = hash;
        entry.index_plus_one = index + 1;
        ++count_;
        return index;
      }
      if (entry.hash == hash && View(entry.index_plus_one - 1) == text) {
        return entry.index_plus_one - 1;
      }
      slot = (slot + 1) & mask_;
    }
  }

  std::string_view View(std::uint32_t id) const {
    if (id == kNoId || id + 1 >= offsets_.size()) {
      return {};
    }
    const std::uint32_t begin = offsets_[id];
    const std::uint32_t end = offsets_[id + 1];
    return std::string_view(arena_.data() + begin, end - begin);
  }

  std::size_t size() const { return offsets_.size() - 1; }
  std::size_t arena_bytes() const { return arena_.size(); }

 private:
  struct Entry {
    std::uint32_t hash = 0;
    std::uint32_t index_plus_one = 0;
  };

  void Grow() {
    std::vector<Entry> old;
    old.swap(table_);
    std::size_t capacity = (mask_ + 1) * 2;
    table_.assign(capacity, Entry{});
    mask_ = capacity - 1;
    for (const Entry& entry : old) {
      if (entry.index_plus_one == 0) {
        continue;
      }
      std::size_t slot = entry.hash & mask_;
      while (table_[slot].index_plus_one != 0) {
        slot = (slot + 1) & mask_;
      }
      table_[slot] = entry;
    }
  }

  std::string arena_;
  std::vector<std::uint32_t> offsets_;
  std::vector<Entry> table_;
  std::size_t mask_ = 0;
  std::size_t count_ = 0;
};

void ForEachReference(std::string_view raw, auto&& callback) {
  std::string_view text = Trim(raw);
  if (text.empty()) {
    return;
  }
  std::size_t begin = 0;
  while (begin < text.size()) {
    while (begin < text.size()) {
      const unsigned char ch = static_cast<unsigned char>(text[begin]);
      if (ch == ',' || ch == ';' || ch == '|' || ch == ' ' || ch == '\t' ||
          ch == '[' || ch == ']' || ch == '{' || ch == '}' || ch == '"' ||
          ch == '\'' || ch == 0xE3 || ch == 0xEF) {
        if (ch == 0xE3 && begin + 2 < text.size() &&
            static_cast<unsigned char>(text[begin + 1]) == 0x80 &&
            static_cast<unsigned char>(text[begin + 2]) == 0x81) {
          begin += 3;
          continue;
        }
        if (ch == 0xEF && begin + 2 < text.size() &&
            static_cast<unsigned char>(text[begin + 1]) == 0xBC &&
            static_cast<unsigned char>(text[begin + 2]) == 0x8C) {
          begin += 3;
          continue;
        }
        ++begin;
      } else {
        break;
      }
    }
    if (begin >= text.size()) {
      break;
    }
    std::size_t end = begin;
    while (end < text.size()) {
      const unsigned char ch = static_cast<unsigned char>(text[end]);
      if (ch == ',' || ch == ';' || ch == '|' || ch == ' ' || ch == '\t' ||
          ch == '[' || ch == ']' || ch == '{' || ch == '}' || ch == '"' ||
          ch == '\'') {
        break;
      }
      if (ch == 0xE3 && end + 2 < text.size() &&
          static_cast<unsigned char>(text[end + 1]) == 0x80 &&
          static_cast<unsigned char>(text[end + 2]) == 0x81) {
        break;
      }
      if (ch == 0xEF && end + 2 < text.size() &&
          static_cast<unsigned char>(text[end + 1]) == 0xBC &&
          static_cast<unsigned char>(text[end + 2]) == 0x8C) {
        break;
      }
      ++end;
    }
    std::string_view token = Trim(text.substr(begin, end - begin));
    if (!token.empty() && token != "-" && token != "none" &&
        token != "null" && token != "NULL" && token != "无") {
      callback(token);
    }
    begin = end;
  }
}

std::vector<std::string> SplitCycleSequence(std::string_view raw) {
  std::vector<std::string> result;
  std::size_t begin = 0;
  while (begin < raw.size()) {
    while (begin < raw.size()) {
      const char ch = raw[begin];
      if (ch == ' ' || ch == '\t' || ch == ',' || ch == ';' || ch == '|' ||
          ch == '[' || ch == ']' || ch == '{' || ch == '}' || ch == '"' ||
          ch == '\'') {
        ++begin;
      } else if (ch == '-' && begin + 1 < raw.size() && raw[begin + 1] == '>') {
        begin += 2;
      } else if (ch == '>') {
        ++begin;
      } else if (static_cast<unsigned char>(ch) == 0xE2 && begin + 2 < raw.size() &&
                 static_cast<unsigned char>(raw[begin + 1]) == 0x86 &&
                 static_cast<unsigned char>(raw[begin + 2]) == 0x92) {
        begin += 3;
      } else if (static_cast<unsigned char>(ch) == 0xE3 && begin + 2 < raw.size() &&
                 static_cast<unsigned char>(raw[begin + 1]) == 0x80 &&
                 static_cast<unsigned char>(raw[begin + 2]) == 0x81) {
        begin += 3;
      } else {
        break;
      }
    }
    if (begin >= raw.size()) {
      break;
    }
    std::size_t end = begin;
    while (end < raw.size()) {
      const char ch = raw[end];
      if (ch == ' ' || ch == '\t' || ch == ',' || ch == ';' || ch == '|' ||
          ch == '[' || ch == ']' || ch == '{' || ch == '}' || ch == '"' ||
          ch == '\'' || ch == '>') {
        break;
      }
      if (ch == '-' && end + 1 < raw.size() && raw[end + 1] == '>') {
        break;
      }
      if (static_cast<unsigned char>(ch) == 0xE2 && end + 2 < raw.size() &&
          static_cast<unsigned char>(raw[end + 1]) == 0x86 &&
          static_cast<unsigned char>(raw[end + 2]) == 0x92) {
        break;
      }
      if (static_cast<unsigned char>(ch) == 0xE3 && end + 2 < raw.size() &&
          static_cast<unsigned char>(raw[end + 1]) == 0x80 &&
          static_cast<unsigned char>(raw[end + 2]) == 0x81) {
        break;
      }
      ++end;
    }
    if (end > begin) {
      result.emplace_back(Trim(raw.substr(begin, end - begin)));
    }
    begin = end;
  }
  return result;
}

std::string CanonicalCode(std::string_view raw) {
  const std::string_view trimmed = Trim(raw);
  std::string code(trimmed);
  std::transform(code.begin(), code.end(), code.begin(), [](char ch) {
    if (ch >= 'a' && ch <= 'z') {
      return static_cast<char>(ch - 'a' + 'A');
    }
    return ch;
  });
  return code;
}

struct BenchQuery {
  std::uint32_t source = kNoId;
  std::uint32_t target = kNoId;
  bool malformed = false;
};

}  // namespace

struct Kernel::Impl {
  struct LabelRange {
    std::uint32_t offset = 0;
    std::uint32_t length = 0;
  };

  struct QueryCache {
    std::vector<std::uint64_t> keys;
    std::vector<std::uint8_t> values;
    std::size_t mask = 0;
    std::size_t count = 0;

    void Configure(std::uint64_t bytes) {
      std::size_t capacity = 16;
      const std::uint64_t requested = bytes / (sizeof(std::uint64_t) + 1);
      while (capacity < requested && capacity < (1ULL << 24)) {
        capacity <<= 1;
      }
      keys.assign(capacity, UINT64_MAX);
      values.assign(capacity, 0);
      mask = capacity - 1;
      count = 0;
    }

    static std::uint64_t Key(std::uint32_t source, std::uint32_t target) {
      return (static_cast<std::uint64_t>(source) << 32) | target;
    }

    std::optional<std::uint8_t> Find(std::uint64_t key) const {
      std::size_t slot = (key * 11400714819323198485ULL) & mask;
      while (true) {
        const std::uint64_t current = keys[slot];
        if (current == UINT64_MAX) {
          return std::nullopt;
        }
        if (current == key) {
          return values[slot];
        }
        slot = (slot + 1) & mask;
      }
    }

    void Insert(std::uint64_t key, std::uint8_t value) {
      if ((count + 1) * 10 > (mask + 1) * 7) {
        Grow();
      }
      std::size_t slot = (key * 11400714819323198485ULL) & mask;
      while (keys[slot] != UINT64_MAX && keys[slot] != key) {
        slot = (slot + 1) & mask;
      }
      if (keys[slot] == UINT64_MAX) {
        keys[slot] = key;
        ++count;
      }
      values[slot] = value;
    }

    void Grow() {
      std::vector<std::uint64_t> old_keys;
      std::vector<std::uint8_t> old_values;
      old_keys.swap(keys);
      old_values.swap(values);
      const std::size_t capacity = (mask + 1) * 2;
      keys.assign(capacity, UINT64_MAX);
      values.assign(capacity, 0);
      mask = capacity - 1;
      count = 0;
      for (std::size_t i = 0; i < old_keys.size(); ++i) {
        if (old_keys[i] != UINT64_MAX) {
          Insert(old_keys[i], old_values[i]);
        }
      }
    }
  };

  StringPool strings{16};
  std::vector<std::uint32_t> segment_line;
  std::vector<std::uint8_t> declared;
  std::vector<std::uint8_t> blocked;
  std::vector<std::uint8_t> zero_weight;
  std::vector<std::uint8_t> missing;
  std::vector<std::uint8_t> cyclic;
  std::vector<std::uint8_t> active;
  std::vector<std::uint8_t> has_valid_sample_mask;
  std::vector<std::uint32_t> scc_of;
  std::vector<std::uint32_t> out_off;
  std::vector<std::uint32_t> out_to;
  std::vector<std::uint32_t> topo;
  std::vector<std::uint32_t> chain_of;
  std::vector<std::uint32_t> chain_pos;
  std::vector<std::uint32_t> chain_len;
  std::vector<LabelRange> labels;
  std::vector<std::uint64_t> label_pool;
  std::vector<std::uint32_t> walk_end;
  std::unordered_map<std::uint32_t, std::vector<std::uint32_t>>
      cyclic_component_members;
  std::vector<CycleRecord> cycles;
  BuildStats stats;
  BuildOptions options;
  mutable QueryCache cache;
  mutable std::vector<std::uint32_t> visit_stamp;
  mutable std::vector<std::uint32_t> dfs_stack;
  mutable std::uint32_t stamp = 0;

  explicit Impl(const BuildOptions& build_options) : options(build_options) {
    cache.Configure(build_options.query_cache_bytes);
  }

  void EnsureSize() {
    const std::size_t n = strings.size();
    segment_line.resize(n, 0);
    declared.resize(n, 0);
    blocked.resize(n, 0);
    zero_weight.resize(n, 0);
    missing.resize(n, 0);
    cyclic.resize(n, 0);
    active.resize(n, 0);
    has_valid_sample_mask.resize(n, 0);
  }

  bool IsReferenced(std::uint32_t id) const {
    return id != kNoId && id < declared.size();
  }

  void ParseSegments(const std::filesystem::path& path, std::string* error) {
    MappedFile file;
    if (!file.Open(path, error)) {
      throw std::runtime_error(error == nullptr ? "segment file open failed"
                                                : *error);
    }
    const std::string_view text = file.view();
    bool first = true;
    SegmentColumns columns;
    ForEachLine(text, [&](std::uint32_t, std::string_view line) {
      if (first) {
        first = false;
        columns = DetectSegmentColumns(line);
        if (columns.has_header) {
          return;
        }
      }
      const auto fields = SplitTabs(line);
      if (columns.id >= fields.size()) {
        return;
      }
      const std::string_view id = Trim(fields[columns.id]);
      if (!id.empty()) {
        strings.Intern(id);
      }
    });
    EnsureSize();

    std::vector<std::pair<std::uint32_t, std::uint32_t>> raw_edges;
    raw_edges.reserve(strings.size() + strings.size() / 2 + 1024);
    first = true;
    ForEachLine(text, [&](std::uint32_t line_number, std::string_view line) {
      if (first) {
        first = false;
        if (columns.has_header) {
          return;
        }
      }
      ++stats.segments.data_lines;
      const auto fields = SplitTabs(line);
      if (columns.id >= fields.size()) {
        return;
      }
      const std::string_view id = Trim(fields[columns.id]);
      if (id.empty()) {
        return;
      }
      std::uint32_t node = strings.Find(id);
      if (node == kNoId) {
        node = strings.Intern(id);
        EnsureSize();
      }
      if (!declared[node]) {
        declared[node] = 1;
        segment_line[node] = line_number;
        ++stats.segments.declared_segments;
      } else {
        ++stats.segments.duplicate_declarations;
        if (segment_line[node] == 0) {
          segment_line[node] = line_number;
        }
      }

      bool row_zero = false;
      if (columns.weight < fields.size() &&
          !ParseWeightPositive(fields[columns.weight])) {
        row_zero = true;
      }
      bool row_missing = false;
      if (columns.missing < fields.size() &&
          IsTruthyFlag(fields[columns.missing])) {
        row_missing = true;
      }
      if (row_zero && !zero_weight[node]) {
        zero_weight[node] = 1;
        ++stats.segments.zero_weight_segments;
      }
      if (row_missing && !missing[node]) {
        missing[node] = 1;
        ++stats.segments.missing_segments;
      }
      if ((row_zero || row_missing) && !blocked[node]) {
        blocked[node] = 1;
        ++stats.segments.blocked_segments;
      }

      auto add_reference = [&](std::string_view reference,
                               bool upstream_edge) {
        std::uint32_t other = strings.Find(reference);
        if (other == kNoId) {
          other = strings.Intern(reference);
          ++stats.segments.dangling_references;
          EnsureSize();
        }
        if (upstream_edge) {
          raw_edges.emplace_back(other, node);
        } else {
          raw_edges.emplace_back(node, other);
        }
        ++stats.segments.edge_declarations;
      };

      if (columns.upstream < fields.size()) {
        ForEachReference(fields[columns.upstream],
                         [&](std::string_view reference) {
                           add_reference(reference, true);
                         });
      }
      if (columns.downstream < fields.size()) {
        ForEachReference(fields[columns.downstream],
                         [&](std::string_view reference) {
                           add_reference(reference, false);
                         });
      }
    });

    EnsureSize();
    std::sort(raw_edges.begin(), raw_edges.end());
    raw_edges.erase(std::unique(raw_edges.begin(), raw_edges.end()),
                    raw_edges.end());
    stats.segments.unique_edges = raw_edges.size();
    stats.segments.graph_nodes = strings.size();

    out_off.assign(strings.size() + 1, 0);
    for (const auto& edge : raw_edges) {
      ++out_off[edge.first + 1];
    }
    for (std::size_t i = 1; i < out_off.size(); ++i) {
      out_off[i] += out_off[i - 1];
    }
    out_to.resize(raw_edges.size());
    std::vector<std::uint32_t> cursor(out_off.begin(), out_off.end() - 1);
    for (const auto& edge : raw_edges) {
      out_to[cursor[edge.first]++] = edge.second;
    }
    raw_edges.clear();
    raw_edges.shrink_to_fit();
  }

  void ParseDisplacements(const std::filesystem::path& path,
                          std::string* error) {
    if (path.empty() || !options.parse_displacements) {
      return;
    }
    MappedFile file;
    if (!file.Open(path, error)) {
      throw std::runtime_error(error == nullptr ? "displacement file open failed"
                                                : *error);
    }
    const std::string_view text = file.view();
    bool first = true;
    DisplacementColumns columns;
    ForEachLine(text, [&](std::uint32_t, std::string_view line) {
      if (first) {
        first = false;
        columns = DetectDisplacementColumns(line);
        if (columns.has_header) {
          return;
        }
      }
      ++stats.displacement.data_lines;
      const auto fields = SplitTabs(line);
      if (columns.id >= fields.size()) {
        return;
      }
      const std::string_view id = Trim(fields[columns.id]);
      const std::uint32_t node = strings.Find(id);
      if (node == kNoId) {
        ++stats.displacement.unknown_segments;
        return;
      }
      bool valid = true;
      if (columns.mask < fields.size()) {
        valid = IsTruthyFlag(fields[columns.mask]);
      }
      if (valid) {
        ++stats.displacement.valid_samples;
        has_valid_sample_mask[node] = 1;
      } else {
        ++stats.displacement.invalid_samples;
      }
    });
    for (std::uint8_t flag : has_valid_sample_mask) {
      stats.displacement.segments_with_valid_mask += flag != 0 ? 1 : 0;
    }
  }

  void ComputeStrongComponents() {
    const std::size_t n = strings.size();
    scc_of.assign(n, kNoId);
    std::vector<std::uint8_t> self_loop(n, 0);
    for (std::uint32_t u = 0; u < n; ++u) {
      for (std::uint32_t ei = out_off[u]; ei < out_off[u + 1]; ++ei) {
        if (out_to[ei] == u) {
          self_loop[u] = 1;
          ++stats.segments.self_loops;
        }
      }
    }

    std::vector<std::uint32_t> reverse_off(n + 1, 0);
    for (std::uint32_t u = 0; u < n; ++u) {
      for (std::uint32_t ei = out_off[u]; ei < out_off[u + 1]; ++ei) {
        ++reverse_off[out_to[ei] + 1];
      }
    }
    for (std::size_t i = 1; i < reverse_off.size(); ++i) {
      reverse_off[i] += reverse_off[i - 1];
    }
    std::vector<std::uint32_t> reverse_to(out_to.size());
    {
      std::vector<std::uint32_t> cursor(reverse_off.begin(),
                                        reverse_off.end() - 1);
      for (std::uint32_t u = 0; u < n; ++u) {
        for (std::uint32_t ei = out_off[u]; ei < out_off[u + 1]; ++ei) {
          const std::uint32_t v = out_to[ei];
          reverse_to[cursor[v]++] = u;
        }
      }
    }

    std::vector<std::uint8_t> visited(n, 0);
    std::vector<std::uint32_t> finish_order;
    finish_order.reserve(n);
    std::vector<std::uint32_t> node_stack;
    std::vector<std::uint32_t> edge_stack;
    node_stack.reserve(n);
    edge_stack.reserve(n);
    for (std::uint32_t root = 0; root < n; ++root) {
      if (visited[root]) {
        continue;
      }
      visited[root] = 1;
      node_stack.push_back(root);
      edge_stack.push_back(out_off[root]);
      while (!node_stack.empty()) {
        const std::uint32_t u = node_stack.back();
        std::uint32_t& cursor = edge_stack.back();
        if (cursor < out_off[u + 1]) {
          const std::uint32_t v = out_to[cursor++];
          if (!visited[v]) {
            visited[v] = 1;
            node_stack.push_back(v);
            edge_stack.push_back(out_off[v]);
          }
        } else {
          finish_order.push_back(u);
          node_stack.pop_back();
          edge_stack.pop_back();
        }
      }
    }

    std::vector<std::uint32_t> component_stack;
    component_stack.reserve(n);
    std::uint32_t component_count = 0;
    for (auto it = finish_order.rbegin(); it != finish_order.rend(); ++it) {
      const std::uint32_t root = *it;
      if (scc_of[root] != kNoId) {
        continue;
      }
      std::vector<std::uint32_t> members;
      component_stack.clear();
      component_stack.push_back(root);
      scc_of[root] = component_count;
      while (!component_stack.empty()) {
        const std::uint32_t u = component_stack.back();
        component_stack.pop_back();
        members.push_back(u);
        for (std::uint32_t ei = reverse_off[u]; ei < reverse_off[u + 1]; ++ei) {
          const std::uint32_t v = reverse_to[ei];
          if (scc_of[v] == kNoId) {
            scc_of[v] = component_count;
            component_stack.push_back(v);
          }
        }
      }
      const bool is_cycle =
          members.size() > 1 ||
          (members.size() == 1 && self_loop[members.front()] != 0);
      if (is_cycle) {
        std::sort(members.begin(), members.end());
        cyclic_component_members.emplace(component_count, members);
        for (std::uint32_t member : members) {
          cyclic[member] = 1;
          ++stats.segments.cyclic_segments;
        }
        ++stats.segments.cycle_components;
      }
      ++component_count;
    }
  }

  std::vector<std::uint32_t> CanonicalCycle(
      std::uint32_t component,
      const std::vector<std::uint32_t>& members) const {
    const std::uint32_t start = *std::min_element(members.begin(), members.end());
    if (members.size() == 1) {
      return {start};
    }
    const std::size_t n = strings.size();
    std::unordered_map<std::uint32_t, std::uint32_t> parent;
    parent.reserve(members.size() * 2);
    std::deque<std::uint32_t> queue;
    queue.push_back(start);
    parent[start] = start;
    std::uint32_t closing = kNoId;
    while (!queue.empty() && closing == kNoId) {
      const std::uint32_t u = queue.front();
      queue.pop_front();
      for (std::uint32_t ei = out_off[u]; ei < out_off[u + 1]; ++ei) {
        const std::uint32_t v = out_to[ei];
        if (v == start && u != start) {
          closing = u;
          break;
        }
        if (scc_of[v] != component || parent.find(v) != parent.end()) {
          continue;
        }
        parent[v] = u;
        queue.push_back(v);
      }
    }
    if (closing == kNoId) {
      return {start};
    }
    std::vector<std::uint32_t> reverse;
    std::uint32_t current = closing;
    while (current != start) {
      reverse.push_back(current);
      current = parent[current];
      if (reverse.size() > n) {
        break;
      }
    }
    reverse.push_back(start);
    std::reverse(reverse.begin(), reverse.end());
    (void)n;
    return reverse;
  }

  void BuildDetectedCycles() {
    for (const auto& [component, members] : cyclic_component_members) {
      CycleRecord record;
      record.component = component;
      const auto sequence = CanonicalCycle(component, members);
      record.sequence.reserve(sequence.size());
      record.segment_lines.reserve(sequence.size());
      for (std::uint32_t id : sequence) {
        record.sequence.emplace_back(strings.View(id));
        record.segment_lines.push_back(segment_line[id]);
      }
      record.component_segments.reserve(members.size());
      for (std::uint32_t id : members) {
        record.component_segments.emplace_back(strings.View(id));
      }
      record.registered = false;
      record.edges_valid = true;
      record.set_matches_detected_component = true;
      cycles.push_back(std::move(record));
    }
    std::sort(cycles.begin(), cycles.end(), [](const CycleRecord& lhs,
                                                const CycleRecord& rhs) {
      if (lhs.sequence.empty() || rhs.sequence.empty()) {
        return lhs.sequence.size() < rhs.sequence.size();
      }
      return lhs.sequence.front() < rhs.sequence.front();
    });
  }

  bool EdgeExists(std::uint32_t from, std::uint32_t to) const {
    if (from == kNoId || to == kNoId || from >= out_off.size() - 1) {
      return false;
    }
    const auto begin = out_to.begin() + out_off[from];
    const auto end = out_to.begin() + out_off[from + 1];
    return std::binary_search(begin, end, to);
  }

  void ParseCycleRegistry(const std::filesystem::path& path,
                          std::string* error) {
    if (path.empty()) {
      return;
    }
    MappedFile file;
    if (!file.Open(path, error)) {
      throw std::runtime_error(error == nullptr ? "cycle registry open failed"
                                                : *error);
    }
    const std::string_view text = file.view();
    bool first = true;
    ForEachLine(text, [&](std::uint32_t, std::string_view raw_line) {
      std::string_view line = Trim(raw_line);
      if (line.empty() || line.front() == '#') {
        return;
      }
      if (first) {
        first = false;
        const std::string normalized = NormalizeHeader(line);
        if (normalized.find("cycleid") != std::string::npos ||
            normalized.find("segmentsequence") != std::string::npos ||
            normalized.find("环编号") != std::string::npos ||
            normalized.find("环上区段") != std::string::npos) {
          return;
        }
      }
      const auto fields = SplitTabs(line);
      std::string registry_id;
      std::vector<std::string> sequence;
      if (fields.size() >= 2) {
        registry_id = std::string(Trim(fields[0]));
        sequence = SplitCycleSequence(fields[1]);
        if (sequence.size() < 2 && fields.size() > 2) {
          sequence.clear();
          registry_id.clear();
          for (std::string_view field : fields) {
            const std::string token(Trim(field));
            if (!token.empty()) {
              sequence.push_back(token);
            }
          }
        }
      } else {
        sequence = SplitCycleSequence(fields[0]);
      }
      if (sequence.size() > 1 && sequence.front() == sequence.back()) {
        sequence.pop_back();
      }
      if (sequence.empty()) {
        return;
      }
      CycleRecord record;
      record.registry_id = std::move(registry_id);
      record.registered = true;
      record.sequence = sequence;
      std::vector<std::uint32_t> ids;
      ids.reserve(sequence.size());
      record.segment_lines.reserve(sequence.size());
      for (const std::string& id : sequence) {
        const std::uint32_t internal = strings.Find(id);
        ids.push_back(internal);
        record.segment_lines.push_back(internal == kNoId ? 0 : segment_line[internal]);
      }
      record.component = ids.front() == kNoId ? kNoId : scc_of[ids.front()];
      for (std::size_t i = 0; i < ids.size(); ++i) {
        const std::uint32_t from = ids[i];
        const std::uint32_t to = ids[(i + 1) % ids.size()];
        if (from == kNoId || to == kNoId || !EdgeExists(from, to)) {
          record.edges_valid = false;
          break;
        }
      }
      const auto component_it =
          cyclic_component_members.find(record.component);
      if (component_it == cyclic_component_members.end()) {
        record.set_matches_detected_component = false;
      } else {
        std::vector<std::uint32_t> expected = ids;
        std::sort(expected.begin(), expected.end());
        expected.erase(std::unique(expected.begin(), expected.end()),
                       expected.end());
        record.set_matches_detected_component = std::all_of(
            expected.begin(), expected.end(), [&](std::uint32_t id) {
              return std::binary_search(component_it->second.begin(),
                                        component_it->second.end(), id);
            });
      }
      cycles.push_back(std::move(record));
    });
  }

  void ComputeActiveAndTopology() {
    const std::size_t n = strings.size();
    active.assign(n, 0);
    for (std::size_t i = 0; i < n; ++i) {
      active[i] = declared[i] != 0 && blocked[i] == 0 && cyclic[i] == 0;
      stats.segments.active_nodes += active[i] != 0 ? 1 : 0;
    }
    std::vector<std::uint32_t> indegree(n, 0);
    for (std::uint32_t u = 0; u < n; ++u) {
      if (!active[u]) {
        continue;
      }
      for (std::uint32_t ei = out_off[u]; ei < out_off[u + 1]; ++ei) {
        if (active[out_to[ei]]) {
          ++indegree[out_to[ei]];
        }
      }
    }
    std::vector<std::uint32_t> queue;
    queue.reserve(stats.segments.active_nodes);
    for (std::uint32_t i = 0; i < n; ++i) {
      if (active[i] && indegree[i] == 0) {
        queue.push_back(i);
      }
    }
    topo.clear();
    topo.reserve(stats.segments.active_nodes);
    for (std::size_t head = 0; head < queue.size(); ++head) {
      const std::uint32_t u = queue[head];
      topo.push_back(u);
      for (std::uint32_t ei = out_off[u]; ei < out_off[u + 1]; ++ei) {
        const std::uint32_t v = out_to[ei];
        if (!active[v]) {
          continue;
        }
        if (--indegree[v] == 0) {
          queue.push_back(v);
        }
      }
    }
    if (topo.size() != stats.segments.active_nodes) {
      throw std::runtime_error(
          "internal error: active graph is not acyclic after SCC removal");
    }
  }

  void BuildPathCoverLabels() {
    if (!options.build_chain_labels || topo.empty()) {
      stats.chain_labels_ready = true;
      stats.chain_count = 0;
      return;
    }
    const std::size_t n = strings.size();
    chain_of.assign(n, kNoId);
    chain_pos.assign(n, 0);
    std::vector<std::uint32_t> matched_successor(n, kNoId);
    std::vector<std::uint32_t> matched_predecessor(n, kNoId);
    // Greedy maximum-cardinality matching between "outgoing side" and
    // "incoming side".  Every matched edge joins one chain predecessor to
    // one successor, so the result is a vertex-disjoint path cover.
    for (std::uint32_t u : topo) {
      for (std::uint32_t ei = out_off[u]; ei < out_off[u + 1]; ++ei) {
        const std::uint32_t successor = out_to[ei];
        if (active[successor] && matched_predecessor[successor] == kNoId) {
          matched_predecessor[successor] = u;
          matched_successor[u] = successor;
          break;
        }
      }
    }
    chain_len.clear();
    for (std::uint32_t start : topo) {
      if (matched_predecessor[start] != kNoId) {
        continue;
      }
      const std::uint32_t chain =
          static_cast<std::uint32_t>(chain_len.size());
      chain_len.push_back(0);
      std::uint32_t current = start;
      while (current != kNoId) {
        chain_of[current] = chain;
        chain_pos[current] = chain_len[chain]++;
        current = matched_successor[current];
      }
    }
    stats.chain_count = chain_len.size();
    if (stats.chain_count == 0) {
      stats.chain_labels_ready = true;
      return;
    }

    labels.assign(n, LabelRange{});
    std::vector<std::uint64_t> merged;
    std::uint64_t budget_entries = options.label_budget_bytes / sizeof(std::uint64_t);
    label_pool.clear();
    label_pool.reserve(
        std::min<std::uint64_t>(budget_entries, topo.size() * 2));
    for (auto it = topo.rbegin(); it != topo.rend(); ++it) {
      const std::uint32_t u = *it;
      merged.clear();
      merged.push_back((static_cast<std::uint64_t>(chain_of[u]) << 32) |
                       chain_pos[u]);
      for (std::uint32_t ei = out_off[u]; ei < out_off[u + 1]; ++ei) {
        const std::uint32_t v = out_to[ei];
        if (!active[v]) {
          continue;
        }
        const LabelRange range = labels[v];
        merged.insert(merged.end(),
                      label_pool.begin() + range.offset,
                      label_pool.begin() + range.offset + range.length);
      }
      std::sort(merged.begin(), merged.end());
      const std::size_t unique_end =
          std::unique(merged.begin(), merged.end()) - merged.begin();
      if (label_pool.size() + unique_end > budget_entries) {
        stats.labels_fell_back = true;
        stats.chain_labels_ready = false;
        label_pool.clear();
        label_pool.shrink_to_fit();
        labels.clear();
        return;
      }
      const std::uint32_t offset =
          static_cast<std::uint32_t>(label_pool.size());
      labels[u].offset = offset;
      labels[u].length = static_cast<std::uint32_t>(unique_end);
      for (std::size_t i = 0; i < unique_end; ++i) {
        if (i == 0 || (merged[i] >> 32) != (merged[i - 1] >> 32)) {
          label_pool.push_back(merged[i]);
        } else {
          --labels[u].length;
        }
      }
    }
    label_pool.shrink_to_fit();
    stats.label_entries = label_pool.size();
    stats.label_bytes = label_pool.size() * sizeof(std::uint64_t);
    stats.chain_labels_ready = true;
  }

  std::uint32_t FindChainEntry(std::uint32_t source,
                               std::uint32_t chain) const {
    const LabelRange range = labels[source];
    const std::uint64_t key = static_cast<std::uint64_t>(chain) << 32;
    std::uint32_t low = 0;
    std::uint32_t high = range.length;
    while (low < high) {
      const std::uint32_t mid = low + (high - low) / 2;
      const std::uint64_t value = label_pool[range.offset + mid];
      if (value < key) {
        low = mid + 1;
      } else {
        high = mid;
      }
    }
    if (low >= range.length) {
      return kNoId;
    }
    const std::uint64_t value = label_pool[range.offset + low];
    if ((value >> 32) != chain) {
      return kNoId;
    }
    return static_cast<std::uint32_t>(value & 0xffffffffULL);
  }

  void ComputeWalkEnd() {
    const std::size_t n = strings.size();
    walk_end.assign(n, kNoId);
    for (auto it = topo.rbegin(); it != topo.rend(); ++it) {
      const std::uint32_t u = *it;
      std::uint32_t interruption = kNoId;
      std::uint32_t next_active = kNoId;
      for (std::uint32_t ei = out_off[u]; ei < out_off[u + 1]; ++ei) {
        const std::uint32_t v = out_to[ei];
        if (!active[v]) {
          if (interruption == kNoId || v < interruption) {
            interruption = v;
          }
        } else if (next_active == kNoId || v < next_active) {
          next_active = v;
        }
      }
      if (interruption != kNoId) {
        walk_end[u] = interruption;
      } else if (next_active != kNoId) {
        walk_end[u] = walk_end[next_active];
      } else {
        walk_end[u] = u;
      }
    }
  }

  bool ReachableByDfs(std::uint32_t source, std::uint32_t target) const {
    if (source == target) {
      return true;
    }
    if (visit_stamp.size() != strings.size()) {
      visit_stamp.assign(strings.size(), 0);
      stamp = 0;
    }
    ++stamp;
    if (stamp == 0) {
      std::fill(visit_stamp.begin(), visit_stamp.end(), 0);
      stamp = 1;
    }
    dfs_stack.clear();
    dfs_stack.push_back(source);
    visit_stamp[source] = stamp;
    while (!dfs_stack.empty()) {
      const std::uint32_t u = dfs_stack.back();
      dfs_stack.pop_back();
      for (std::uint32_t ei = out_off[u]; ei < out_off[u + 1]; ++ei) {
        const std::uint32_t v = out_to[ei];
        if (!active[v] || visit_stamp[v] == stamp) {
          continue;
        }
        if (v == target) {
          return true;
        }
        visit_stamp[v] = stamp;
        dfs_stack.push_back(v);
      }
    }
    return false;
  }

  QueryAnswer QueryInternal(std::uint32_t source, std::uint32_t target) const {
    QueryAnswer answer;
    answer.source = source;
    answer.target = target;
    if (source == kNoId || !IsReferenced(source) || !declared[source]) {
      answer.verdict = Verdict::kInvalid;
      answer.reason = Reason::kUnknownSource;
      return answer;
    }
    if (target == kNoId || !IsReferenced(target) || !declared[target]) {
      answer.verdict = Verdict::kInvalid;
      answer.reason = Reason::kUnknownTarget;
      return answer;
    }
    if (cyclic[source]) {
      answer.verdict = Verdict::kInvalid;
      answer.reason = Reason::kSourceOnCycle;
      answer.cycle_component = scc_of[source];
      answer.first_break = source;
      return answer;
    }
    if (cyclic[target]) {
      answer.verdict = Verdict::kInvalid;
      answer.reason = Reason::kTargetOnCycle;
      answer.cycle_component = scc_of[target];
      answer.first_break = target;
      return answer;
    }
    if (source == target) {
      if (active[source]) {
        answer.verdict = Verdict::kReachable;
        answer.reason = Reason::kSameUsableSegment;
      } else {
        answer.verdict = Verdict::kUnreachable;
        answer.reason = Reason::kSourceBlocked;
        answer.first_break = source;
      }
      return answer;
    }
    if (!active[source]) {
      answer.verdict = Verdict::kUnreachable;
      answer.reason = Reason::kSourceBlocked;
      answer.first_break = source;
      return answer;
    }
    if (!active[target]) {
      answer.verdict = Verdict::kUnreachable;
      answer.reason = Reason::kTargetBlocked;
      answer.first_break = target;
      return answer;
    }
    const std::uint64_t key = QueryCache::Key(source, target);
    if (const auto cached = cache.Find(key); cached.has_value()) {
      answer.verdict = static_cast<Verdict>(*cached);
      if (answer.verdict == Verdict::kReachable) {
        answer.reason = Reason::kActivePath;
      } else {
        answer.reason = Reason::kNoActivePath;
        answer.first_break = walk_end[source];
      }
      return answer;
    }

    bool reachable = false;
    if (stats.chain_labels_ready) {
      const std::uint32_t chain = chain_of[target];
      const std::uint32_t first = FindChainEntry(source, chain);
      reachable = first != kNoId && first <= chain_pos[target];
    } else {
      reachable = ReachableByDfs(source, target);
    }
    if (reachable) {
      answer.verdict = Verdict::kReachable;
      answer.reason = Reason::kActivePath;
      cache.Insert(key, static_cast<std::uint8_t>(Verdict::kReachable));
    } else {
      answer.verdict = Verdict::kUnreachable;
      answer.reason = Reason::kNoActivePath;
      answer.first_break = walk_end[source];
      cache.Insert(key, static_cast<std::uint8_t>(Verdict::kUnreachable));
    }
    return answer;
  }

  PairRecord ToPairRecord(const QueryRecord& query) const {
    PairRecord pair;
    pair.source_id = query.source_id;
    pair.target_id = query.target_id;
    pair.verdict = query.answer.verdict;
    pair.reason = query.answer.reason;
    pair.query_line = query.line;
    if (query.answer.source != kNoId && query.answer.source < segment_line.size()) {
      pair.source_line = segment_line[query.answer.source];
    }
    if (query.answer.target != kNoId && query.answer.target < segment_line.size()) {
      pair.target_line = segment_line[query.answer.target];
    }
    if (query.answer.first_break != kNoId &&
        query.answer.first_break < strings.size()) {
      pair.first_break_id = std::string(strings.View(query.answer.first_break));
      pair.first_break_line = segment_line[query.answer.first_break];
    }
    pair.cycle_component = query.answer.cycle_component;
    return pair;
  }

  BatchResult ProcessBatchText(std::string_view text, std::string_view label,
                               std::string_view source_path) const {
    BatchResult result;
    result.label = std::string(label);
    result.source_path = std::string(source_path);
    bool first = true;
    std::map<std::pair<std::string, std::string>, PairRecord> unique_pairs;
    std::unordered_set<std::string> seen_queries;
    ForEachLine(text, [&](std::uint32_t line_number, std::string_view raw_line) {
      if (first) {
        first = false;
        if (IsQueryHeader(raw_line)) {
          result.query_header_line = line_number;
          return;
        }
      }
      ++result.counters.queries;
      const auto fields = SplitTabs(raw_line);
      std::string source;
      std::string target;
      bool malformed = false;
      if (fields.size() != 2) {
        malformed = true;
        if (!fields.empty()) {
          source = std::string(Trim(fields[0]));
        }
        if (fields.size() > 1) {
          target = std::string(Trim(fields[1]));
        }
      } else {
        source = std::string(Trim(fields[0]));
        target = std::string(Trim(fields[1]));
        malformed = source.empty() || target.empty();
      }
      QueryRecord record;
      record.line = line_number;
      record.source_id = source;
      record.target_id = target;
      if (malformed) {
        record.answer.verdict = Verdict::kInvalid;
        record.answer.reason = Reason::kMalformedQuery;
        ++result.counters.invalid;
        result.parse_errors.emplace_back(line_number, "malformed query row");
      } else {
        record.answer = QueryInternal(strings.Find(source), strings.Find(target));
        if (record.answer.verdict == Verdict::kReachable) {
          ++result.counters.reachable;
        } else if (record.answer.verdict == Verdict::kUnreachable) {
          ++result.counters.unreachable;
        } else {
          ++result.counters.invalid;
        }
        std::string query_key;
        query_key.reserve(source.size() + target.size() + 1);
        query_key.append(source);
        query_key.push_back('\0');
        query_key.append(target);
        if (!seen_queries.insert(std::move(query_key)).second) {
          ++result.counters.duplicate_queries;
        }
      }
      const PairRecord pair = ToPairRecord(record);
      record.source_segment_line = pair.source_line;
      record.target_segment_line = pair.target_line;
      record.first_break_id = pair.first_break_id;
      record.first_break_segment_line = pair.first_break_line;
      const auto key = std::make_pair(source, target);
      const auto found = unique_pairs.find(key);
      if (found == unique_pairs.end() || found->second.query_line > line_number) {
        unique_pairs[key] = pair;
      }
      result.records.push_back(std::move(record));
    });
    for (auto& entry : unique_pairs) {
      PairRecord& pair = entry.second;
      if (pair.verdict == Verdict::kReachable) {
        result.settlement.push_back(std::move(pair));
      } else if (pair.verdict == Verdict::kUnreachable) {
        result.resample.push_back(std::move(pair));
      } else {
        result.invalid.push_back(std::move(pair));
      }
    }
    auto by_pair = [](const PairRecord& lhs, const PairRecord& rhs) {
      if (lhs.source_id != rhs.source_id) {
        return lhs.source_id < rhs.source_id;
      }
      return lhs.target_id < rhs.target_id;
    };
    std::sort(result.settlement.begin(), result.settlement.end(), by_pair);
    std::sort(result.resample.begin(), result.resample.end(), by_pair);
    std::sort(result.invalid.begin(), result.invalid.end(), by_pair);
    return result;
  }

  bool LoadPairForBench(std::string_view raw_line, BenchQuery* query) const {
    const auto fields = SplitTabs(raw_line);
    if (fields.size() != 2) {
      query->malformed = true;
      return true;
    }
    const std::string_view source = Trim(fields[0]);
    const std::string_view target = Trim(fields[1]);
    if (source.empty() || target.empty()) {
      query->malformed = true;
      return true;
    }
    query->source = strings.Find(source);
    query->target = strings.Find(target);
    return true;
  }

  QueryAnswer QueryIdsInternal(std::uint32_t source,
                               std::uint32_t target) const {
    return QueryInternal(source, target);
  }
};

Kernel::Kernel() : impl_(std::make_unique<Impl>(BuildOptions{})) {}
Kernel::~Kernel() = default;
Kernel::Kernel(Kernel&&) noexcept = default;
Kernel& Kernel::operator=(Kernel&&) noexcept = default;

std::unique_ptr<Kernel> Kernel::LoadFromFiles(
    const std::filesystem::path& segment_path,
    const std::filesystem::path& displacement_path,
    const std::filesystem::path& cycle_registry_path,
    const BuildOptions& options, std::string* error) {
  try {
    auto kernel = std::make_unique<Kernel>();
    kernel->impl_ = std::make_unique<Impl>(options);
    const auto started = std::chrono::steady_clock::now();
    kernel->impl_->ParseSegments(segment_path, error);
    kernel->impl_->ParseDisplacements(displacement_path, error);
    kernel->impl_->ComputeStrongComponents();
    kernel->impl_->ComputeActiveAndTopology();
    kernel->impl_->BuildPathCoverLabels();
    kernel->impl_->ComputeWalkEnd();
    kernel->impl_->BuildDetectedCycles();
    kernel->impl_->ParseCycleRegistry(cycle_registry_path, error);
    std::sort(kernel->impl_->cycles.begin(), kernel->impl_->cycles.end(),
              [](const CycleRecord& lhs, const CycleRecord& rhs) {
                if (lhs.component != rhs.component) {
                  return lhs.component < rhs.component;
                }
                if (lhs.registered != rhs.registered) {
                  return lhs.registered < rhs.registered;
                }
                return lhs.sequence < rhs.sequence;
              });
    const auto finished = std::chrono::steady_clock::now();
    kernel->impl_->stats.build_milliseconds =
        std::chrono::duration<double, std::milli>(finished - started).count();
    kernel->impl_->stats.peak_rss_mib = CurrentPeakRssMiB();
    return kernel;
  } catch (const std::exception& exception) {
    if (error != nullptr) {
      *error = exception.what();
    }
    return nullptr;
  }
}

QueryAnswer Kernel::Query(std::string_view source, std::string_view target) const {
  const std::uint32_t source_id = impl_->strings.Find(source);
  const std::uint32_t target_id = impl_->strings.Find(target);
  return impl_->QueryInternal(source_id, target_id);
}

QueryAnswer Kernel::QueryIds(std::uint32_t source, std::uint32_t target) const {
  return impl_->QueryInternal(source, target);
}

BatchResult Kernel::ProcessBatch(const std::filesystem::path& path,
                                 std::string_view label) const {
  MappedFile file;
  std::string error;
  if (!file.Open(path, &error)) {
    throw std::runtime_error(error);
  }
  return impl_->ProcessBatchText(file.view(), label, path.string());
}

BatchResult Kernel::ProcessBatchLines(std::string_view text,
                                      std::string_view label,
                                      std::string_view source_path) const {
  return impl_->ProcessBatchText(text, label, source_path);
}

BatchResult Kernel::ProcessParsedBatch(
    const std::vector<std::pair<std::string, std::string>>& pairs,
    std::string_view label, std::string_view source_path) const {
  std::string text;
  text.reserve(pairs.size() * 32);
  for (const auto& pair : pairs) {
    text.append(pair.first);
    text.push_back('\t');
    text.append(pair.second);
    text.push_back('\n');
  }
  return impl_->ProcessBatchText(text, label, source_path);
}

const BuildStats& Kernel::stats() const { return impl_->stats; }
const std::vector<CycleRecord>& Kernel::cycles() const { return impl_->cycles; }

SegmentEvidence Kernel::Evidence(std::string_view id) const {
  return EvidenceById(impl_->strings.Find(id));
}

SegmentEvidence Kernel::EvidenceById(std::uint32_t id) const {
  SegmentEvidence evidence;
  if (id == kNoId || id >= impl_->strings.size()) {
    return evidence;
  }
  evidence.id = impl_->strings.View(id);
  evidence.line = impl_->segment_line[id];
  evidence.declared = impl_->declared[id] != 0;
  evidence.blocked = impl_->blocked[id] != 0;
  evidence.missing = impl_->missing[id] != 0;
  evidence.histogram_zero_weight = impl_->zero_weight[id] != 0;
  evidence.cyclic = impl_->cyclic[id] != 0;
  evidence.has_valid_sample_mask = impl_->has_valid_sample_mask[id] != 0;
  return evidence;
}

std::string Kernel::IdOf(std::uint32_t id) const {
  return std::string(impl_->strings.View(id));
}

bool Kernel::HasSegment(std::string_view id) const {
  return impl_->strings.Find(id) != kNoId;
}

std::uint32_t Kernel::ActiveNodeCount() const {
  return static_cast<std::uint32_t>(impl_->stats.segments.active_nodes);
}

std::uint32_t Kernel::GraphNodeCount() const {
  return static_cast<std::uint32_t>(impl_->stats.segments.graph_nodes);
}

BenchReport Kernel::RunBenchmark(
    const std::vector<std::filesystem::path>& batch_paths,
    const TruthTable& truth,
    const BenchOptions& options) const {
  struct LoadedBatch {
    std::string label;
    std::string path;
    std::vector<BenchQuery> queries;
    std::vector<std::uint32_t> lines;
    const TruthBatch* truth = nullptr;
  };
  std::vector<LoadedBatch> batches;
  batches.reserve(batch_paths.size());
  std::uint64_t total = 0;
  for (const auto& path : batch_paths) {
    LoadedBatch batch;
    batch.path = path.string();
    batch.label = path.filename().string();
    MappedFile file;
    std::string error;
    if (!file.Open(path, &error)) {
      throw std::runtime_error(error);
    }
    bool first = true;
    ForEachLine(file.view(), [&](std::uint32_t line, std::string_view raw) {
      if (first) {
        first = false;
        if (IsQueryHeader(raw)) {
          return;
        }
      }
      BenchQuery query;
      impl_->LoadPairForBench(raw, &query);
      batch.queries.push_back(query);
      batch.lines.push_back(line);
      ++total;
    });
    batches.push_back(std::move(batch));
  }

  impl_->cache.Configure(impl_->options.query_cache_bytes);

  for (LoadedBatch& batch : batches) {
    const auto found = std::lower_bound(
        truth.batches.begin(), truth.batches.end(), batch.path,
        [](const TruthBatch& table, const std::string& path) {
          return table.path < path;
        });
    if (found != truth.batches.end() && found->path == batch.path) {
      batch.truth = &*found;
    }
  }

  auto execute_pass = [&](bool measure, std::size_t pass_index,
                          std::vector<BatchMeasurement>* measurements,
                          BenchReport* accumulate) {
    for (std::size_t batch_index = 0; batch_index < batches.size();
         ++batch_index) {
      const LoadedBatch& batch = batches[batch_index];
      BatchMeasurement measurement;
      measurement.label = batch.label;
      measurement.queries = batch.queries.size();
      const auto start = std::chrono::steady_clock::now();
      std::unordered_set<std::uint64_t> settlement_keys;
      std::unordered_set<std::uint64_t> resample_keys;
      std::unordered_set<std::uint64_t> invalid_keys;
      std::size_t truth_cursor = 0;
      for (std::size_t query_index = 0; query_index < batch.queries.size();
           ++query_index) {
        const BenchQuery& query = batch.queries[query_index];
        QueryAnswer answer;
        if (query.malformed) {
          answer.verdict = Verdict::kInvalid;
        } else {
          answer = impl_->QueryInternal(query.source, query.target);
        }
        if (answer.verdict == Verdict::kReachable) {
          ++measurement.reachable;
          settlement_keys.insert(
              (static_cast<std::uint64_t>(query.source) << 32) | query.target);
        } else if (answer.verdict == Verdict::kUnreachable) {
          ++measurement.unreachable;
          resample_keys.insert(
              (static_cast<std::uint64_t>(query.source) << 32) | query.target);
        } else {
          ++measurement.invalid;
          invalid_keys.insert(
              (static_cast<std::uint64_t>(query.source) << 32) | query.target);
        }
        if (accumulate != nullptr && pass_index == 0) {
          if (batch.truth != nullptr) {
            while (truth_cursor < batch.truth->rows.size() &&
                   batch.truth->rows[truth_cursor].line <
                       batch.lines[query_index]) {
              ++truth_cursor;
            }
          }
          if (batch.truth != nullptr &&
              truth_cursor < batch.truth->rows.size() &&
              batch.truth->rows[truth_cursor].line ==
                  batch.lines[query_index]) {
            const CompactTruthRecord& expected =
                batch.truth->rows[truth_cursor];
            ++accumulate->truth_records;
            if (expected.expected != answer.verdict) {
              ++accumulate->mismatches;
              if (answer.verdict == Verdict::kReachable &&
                  expected.blocked_or_cycle) {
                ++accumulate->blocked_transit_false_reachable;
              }
              if (expected.expected == Verdict::kReachable &&
                  answer.verdict == Verdict::kUnreachable) {
                ++accumulate->reachable_false_unreachable;
              }
            }
          }
        }
      }
      const auto end = std::chrono::steady_clock::now();
      measurement.milliseconds =
          std::chrono::duration<double, std::milli>(end - start).count();
      if (measure) {
        measurements->push_back(measurement);
      }
      if (accumulate != nullptr && pass_index == 0) {
        accumulate->settlement_items += settlement_keys.size();
        accumulate->resample_items += resample_keys.size();
        accumulate->invalid_items += invalid_keys.size();
      }
    }
  };

  for (std::uint32_t i = 0; i < options.warmup_passes; ++i) {
    execute_pass(false, 0, nullptr, nullptr);
  }
  BenchReport report;
  report.total_queries = total;
  report.measured_queries = total * options.measured_passes;
  std::vector<BatchMeasurement> measurements;
  measurements.reserve(batches.size() * options.measured_passes);
  double measured_ms = 0.0;
  for (std::uint32_t pass = 0; pass < options.measured_passes; ++pass) {
    const auto start = std::chrono::steady_clock::now();
    execute_pass(true, pass, &measurements, pass == 0 ? &report : nullptr);
    const auto end = std::chrono::steady_clock::now();
    measured_ms += std::chrono::duration<double, std::milli>(end - start).count();
  }
  if (measured_ms > 0.0) {
    report.throughput_queries_per_second =
        static_cast<double>(report.measured_queries) * 1000.0 / measured_ms;
  }
  report.batches = std::move(measurements);
  if (!report.batches.empty()) {
    std::vector<double> durations;
    durations.reserve(report.batches.size());
    for (const auto& batch : report.batches) {
      durations.push_back(batch.milliseconds);
      report.max_batch_milliseconds =
          std::max(report.max_batch_milliseconds, batch.milliseconds);
    }
    std::sort(durations.begin(), durations.end());
    const std::size_t index = static_cast<std::size_t>(
                                  std::ceil(0.95 *
                                            static_cast<double>(durations.size()))) -
                              1;
    report.p95_batch_milliseconds = durations[std::min(index, durations.size() - 1)];
  }
  report.peak_rss_mib = CurrentPeakRssMiB();
  return report;
}

const char* VerdictName(Verdict verdict) {
  switch (verdict) {
    case Verdict::kReachable:
      return "reachable";
    case Verdict::kUnreachable:
      return "unreachable";
    case Verdict::kInvalid:
      return "invalid";
  }
  return "invalid";
}

const char* ReasonName(Reason reason) {
  switch (reason) {
    case Reason::kNone:
      return "none";
    case Reason::kSameUsableSegment:
      return "same_usable_segment";
    case Reason::kActivePath:
      return "active_path";
    case Reason::kUnknownSource:
      return "unknown_source";
    case Reason::kUnknownTarget:
      return "unknown_target";
    case Reason::kMalformedQuery:
      return "malformed_query";
    case Reason::kSourceOnCycle:
      return "source_on_cycle";
    case Reason::kTargetOnCycle:
      return "target_on_cycle";
    case Reason::kSourceBlocked:
      return "source_blocked";
    case Reason::kTargetBlocked:
      return "target_blocked";
    case Reason::kNoActivePath:
      return "no_active_path";
    case Reason::kFirstReachableInterruption:
      return "first_reachable_interruption";
  }
  return "malformed_query";
}

std::string JsonEscape(std::string_view text) {
  std::string result;
  result.reserve(text.size() + 8);
  for (unsigned char ch : text) {
    switch (ch) {
      case '"':
        result.append("\\\"");
        break;
      case '\\':
        result.append("\\\\");
        break;
      case '\b':
        result.append("\\b");
        break;
      case '\f':
        result.append("\\f");
        break;
      case '\n':
        result.append("\\n");
        break;
      case '\r':
        result.append("\\r");
        break;
      case '\t':
        result.append("\\t");
        break;
      default:
        if (ch < 0x20) {
          static constexpr char kHex[] = "0123456789abcdef";
          result.append("\\u00");
          result.push_back(kHex[ch >> 4]);
          result.push_back(kHex[ch & 0x0f]);
        } else {
          result.push_back(static_cast<char>(ch));
        }
        break;
    }
  }
  return result;
}

double CurrentPeakRssMiB() {
  std::ifstream status("/proc/self/status");
  std::string line;
  while (std::getline(status, line)) {
    if (line.rfind("VmHWM:", 0) == 0) {
      std::istringstream stream(line.substr(6));
      double kib = 0.0;
      std::string unit;
      stream >> kib >> unit;
      return kib / 1024.0;
    }
  }
  struct rusage usage {};
  if (::getrusage(RUSAGE_SELF, &usage) == 0) {
    return static_cast<double>(usage.ru_maxrss) / 1024.0;
  }
  return 0.0;
}

void WriteBatchSummaryJson(const BatchResult& result, std::ostream& out) {
  out << "{\"label\":\"" << JsonEscape(result.label)
      << "\",\"source\":\"" << JsonEscape(result.source_path)
      << "\",\"header_line\":" << result.query_header_line
      << ",\"queries\":" << result.counters.queries
      << ",\"reachable\":" << result.counters.reachable
      << ",\"unreachable\":" << result.counters.unreachable
      << ",\"invalid\":" << result.counters.invalid
      << ",\"duplicate_queries\":" << result.counters.duplicate_queries
      << ",\"counts_consistent\":"
      << ((result.counters.reachable + result.counters.unreachable +
           result.counters.invalid == result.counters.queries)
              ? "true"
              : "false")
      << ",\"settlement_items\":" << result.settlement.size()
      << ",\"resample_items\":" << result.resample.size()
      << ",\"invalid_items\":" << result.invalid.size()
      << ",\"parse_errors\":" << result.parse_errors.size() << "}\n";
}

void WriteBatchLedgerTsv(const BatchResult& result, std::ostream& out) {
  out << "batch\tquery_line\tsource\ttarget\tverdict\treason\t"
         "source_segment_line\ttarget_segment_line\tfirst_break_segment\t"
         "first_break_segment_line\tcycle_component\n";
  for (const QueryRecord& query : result.records) {
    const std::string_view batch =
        result.source_path.empty() ? std::string_view(result.label)
                                   : std::string_view(result.source_path);
    out << batch << '\t' << query.line << '\t' << query.source_id << '\t'
        << query.target_id << '\t' << VerdictName(query.answer.verdict) << '\t'
        << ReasonName(query.answer.reason) << '\t'
        << query.source_segment_line << '\t' << query.target_segment_line << '\t'
        << query.first_break_id << '\t' << query.first_break_segment_line << '\t';
    if (query.answer.cycle_component != kNoId) {
      out << query.answer.cycle_component;
    }
    out << '\n';
  }
}

void WritePairsTsv(const std::vector<PairRecord>& pairs, std::ostream& out) {
  out << "source\ttarget\tverdict\treason\tquery_line\tsource_segment_line\t"
         "target_segment_line\tfirst_break_segment\tfirst_break_segment_line\t"
         "cycle_component\n";
  for (const PairRecord& pair : pairs) {
    out << pair.source_id << '\t' << pair.target_id << '\t'
        << VerdictName(pair.verdict) << '\t' << ReasonName(pair.reason) << '\t'
        << pair.query_line << '\t' << pair.source_line << '\t'
        << pair.target_line << '\t' << pair.first_break_id << '\t'
        << pair.first_break_line << '\t';
    if (pair.cycle_component != kNoId) {
      out << pair.cycle_component;
    }
    out << '\n';
  }
}

void WriteCyclesJson(const Kernel& kernel, std::ostream& out) {
  out << "{\"cycle_components\":" << kernel.stats().segments.cycle_components
      << ",\"cyclic_segments\":" << kernel.stats().segments.cyclic_segments
      << ",\"records\":[";
  bool first = true;
  for (const CycleRecord& cycle : kernel.cycles()) {
    if (!first) {
      out << ',';
    }
    first = false;
    out << "{\"component\":";
    if (cycle.component == kNoId) {
      out << "null";
    } else {
      out << cycle.component;
    }
    out << ",\"registry_id\":\"" << JsonEscape(cycle.registry_id)
        << "\",\"registered\":" << (cycle.registered ? "true" : "false")
        << ",\"edges_valid\":" << (cycle.edges_valid ? "true" : "false")
        << ",\"set_matches_detected_component\":"
        << (cycle.set_matches_detected_component ? "true" : "false")
        << ",\"sequence\":[";
    for (std::size_t i = 0; i < cycle.sequence.size(); ++i) {
      if (i != 0) {
        out << ',';
      }
      out << '"' << JsonEscape(cycle.sequence[i]) << '"';
    }
    out << "],\"component_segments\":[";
    for (std::size_t i = 0; i < cycle.component_segments.size(); ++i) {
      if (i != 0) {
        out << ',';
      }
      out << '"' << JsonEscape(cycle.component_segments[i]) << '"';
    }
    out << "],\"segment_lines\":[";
    for (std::size_t i = 0; i < cycle.segment_lines.size(); ++i) {
      if (i != 0) {
        out << ',';
      }
      out << cycle.segment_lines[i];
    }
    out << "]}";
  }
  out << "]}\n";
}

void WriteBuildStatsJson(const Kernel& kernel, std::ostream& out) {
  const BuildStats& stats = kernel.stats();
  out << std::fixed << std::setprecision(3)
      << "{\"segments\":{\"data_lines\":" << stats.segments.data_lines
      << ",\"declared\":" << stats.segments.declared_segments
      << ",\"duplicates\":" << stats.segments.duplicate_declarations
      << ",\"dangling_references\":" << stats.segments.dangling_references
      << ",\"zero_weight\":" << stats.segments.zero_weight_segments
      << ",\"missing\":" << stats.segments.missing_segments
      << ",\"blocked\":" << stats.segments.blocked_segments
      << ",\"edge_declarations\":" << stats.segments.edge_declarations
      << ",\"unique_edges\":" << stats.segments.unique_edges
      << ",\"graph_nodes\":" << stats.segments.graph_nodes
      << ",\"active_nodes\":" << stats.segments.active_nodes
      << ",\"cycle_components\":" << stats.segments.cycle_components
      << ",\"cyclic_segments\":" << stats.segments.cyclic_segments
      << ",\"self_loops\":" << stats.segments.self_loops
      << "},\"displacement\":{\"data_lines\":" << stats.displacement.data_lines
      << ",\"valid_samples\":" << stats.displacement.valid_samples
      << ",\"invalid_samples\":" << stats.displacement.invalid_samples
      << ",\"unknown_segments\":" << stats.displacement.unknown_segments
      << ",\"segments_with_valid_mask\":"
      << stats.displacement.segments_with_valid_mask
      << "},\"index\":{\"chains\":" << stats.chain_count
      << ",\"label_entries\":" << stats.label_entries
      << ",\"label_bytes\":" << stats.label_bytes
      << ",\"chain_labels_ready\":"
      << (stats.chain_labels_ready ? "true" : "false")
      << ",\"labels_fell_back\":" << (stats.labels_fell_back ? "true" : "false")
      << "},\"build_milliseconds\":" << stats.build_milliseconds
      << ",\"peak_rss_mib\":" << stats.peak_rss_mib << "}\n";
}

void WriteBenchReportJson(const BenchReport& report, std::ostream& out) {
  out << std::fixed << std::setprecision(3)
      << "{\"total_queries\":" << report.total_queries
      << ",\"measured_queries\":" << report.measured_queries
      << ",\"truth_records\":" << report.truth_records
      << ",\"mismatches\":" << report.mismatches
      << ",\"blocked_transit_false_reachable\":"
      << report.blocked_transit_false_reachable
      << ",\"reachable_false_unreachable\":"
      << report.reachable_false_unreachable
      << ",\"throughput_queries_per_second\":"
      << report.throughput_queries_per_second
      << ",\"p95_batch_milliseconds\":" << report.p95_batch_milliseconds
      << ",\"max_batch_milliseconds\":" << report.max_batch_milliseconds
      << ",\"peak_rss_mib\":" << report.peak_rss_mib
      << ",\"settlement_items\":" << report.settlement_items
      << ",\"resample_items\":" << report.resample_items
      << ",\"invalid_items\":" << report.invalid_items
      << ",\"batches\":[";
  for (std::size_t i = 0; i < report.batches.size(); ++i) {
    if (i != 0) {
      out << ',';
    }
    const BatchMeasurement& batch = report.batches[i];
    out << "{\"label\":\"" << JsonEscape(batch.label) << "\",\"queries\":"
        << batch.queries << ",\"reachable\":" << batch.reachable
        << ",\"unreachable\":" << batch.unreachable
        << ",\"invalid\":" << batch.invalid
        << ",\"milliseconds\":" << batch.milliseconds << '}';
  }
  out << "]}\n";
}

std::vector<std::filesystem::path> ExpandBatchPaths(
    const std::vector<std::filesystem::path>& inputs, std::string* error) {
  std::vector<std::filesystem::path> result;
  for (const auto& input : inputs) {
    std::error_code ec;
    if (std::filesystem::is_directory(input, ec)) {
      std::vector<std::filesystem::path> children;
      for (const auto& entry : std::filesystem::directory_iterator(input, ec)) {
        if (entry.is_regular_file()) {
          children.push_back(entry.path());
        }
      }
      std::sort(children.begin(), children.end());
      result.insert(result.end(), children.begin(), children.end());
    } else if (std::filesystem::is_regular_file(input, ec)) {
      result.push_back(input);
    } else {
      if (error != nullptr) {
        *error = "查询批次路径不存在或不是普通文件/目录: " + input.string();
      }
      return {};
    }
  }
  return result;
}

std::vector<TruthRecord> ReadTruthFile(const std::filesystem::path& path,
                                       std::string* error) {
  std::ifstream input(path);
  if (!input) {
    if (error != nullptr) {
      *error = "无法打开真值文件: " + path.string();
    }
    return {};
  }
  std::vector<TruthRecord> result;
  std::string line;
  std::uint32_t line_number = 0;
  while (std::getline(input, line)) {
    ++line_number;
    if (!line.empty() && line.back() == '\r') {
      line.pop_back();
    }
    if (line.empty() || line.front() == '#') {
      continue;
    }
    std::vector<std::string> fields;
    std::string_view view(line);
    std::size_t begin = 0;
    while (true) {
      const std::size_t tab = view.find('\t', begin);
      if (tab == std::string_view::npos) {
        fields.emplace_back(Trim(view.substr(begin)));
        break;
      }
      fields.emplace_back(Trim(view.substr(begin, tab - begin)));
      begin = tab + 1;
    }
    if (fields.size() < 3) {
      if (error != nullptr) {
        *error = "真值文件第 " + std::to_string(line_number) +
                 " 行少于三列，应为 batch_path, line, code";
      }
      return {};
    }
    bool ok = false;
    TruthRecord record;
    record.batch_path = fields[0];
    record.line = ParseLineNumber(fields[1], &ok);
    if (!ok) {
      if (error != nullptr) {
        *error = "真值文件第 " + std::to_string(line_number) +
                 " 行的查询行号无效";
      }
      return {};
    }
    record.expected_code = CanonicalCode(fields[2]);
    const std::string& code = record.expected_code;
    if (code == "R" || code == "REACHABLE" || code.rfind("R_", 0) == 0) {
      record.expected = Verdict::kReachable;
    } else if (code == "I" || code == "INVALID" || code.rfind("I_", 0) == 0) {
      record.expected = Verdict::kInvalid;
    } else {
      record.expected = Verdict::kUnreachable;
    }
    result.push_back(std::move(record));
  }
  return result;
}

TruthTable ReadTruthTable(const std::filesystem::path& path, std::string* error) {
  std::ifstream input(path);
  if (!input) {
    if (error != nullptr) {
      *error = "无法打开真值文件: " + path.string();
    }
    return {};
  }
  TruthTable table;
  std::unordered_map<std::string, std::size_t> path_index;
  std::string line;
  std::uint32_t line_number = 0;
  while (std::getline(input, line)) {
    ++line_number;
    if (!line.empty() && line.back() == '\r') {
      line.pop_back();
    }
    if (line.empty() || line.front() == '#') {
      continue;
    }
    std::vector<std::string_view> fields;
    std::string_view view(line);
    std::size_t begin = 0;
    while (true) {
      const std::size_t tab = view.find('\t', begin);
      if (tab == std::string_view::npos) {
        fields.push_back(Trim(view.substr(begin)));
        break;
      }
      fields.push_back(Trim(view.substr(begin, tab - begin)));
      begin = tab + 1;
    }
    if (fields.size() < 3) {
      if (error != nullptr) {
        *error = "真值文件第 " + std::to_string(line_number) +
                 " 行少于三列，应为 batch_path, line, code";
      }
      return {};
    }
    bool ok = false;
    CompactTruthRecord record;
    record.line = ParseLineNumber(fields[1], &ok);
    if (!ok) {
      if (error != nullptr) {
        *error = "真值文件第 " + std::to_string(line_number) +
                 " 行的查询行号无效";
      }
      return {};
    }
    const std::string code = CanonicalCode(fields[2]);
    if (code == "R" || code == "REACHABLE" || code.rfind("R_", 0) == 0) {
      record.expected = Verdict::kReachable;
    } else if (code == "I" || code == "INVALID" ||
               code.rfind("I_", 0) == 0) {
      record.expected = Verdict::kInvalid;
    } else {
      record.expected = Verdict::kUnreachable;
    }
    record.blocked_or_cycle =
        code.find("BLOCK") != std::string::npos ||
        code.find("CYCLE") != std::string::npos;
    const std::string path_text(fields[0]);
    auto found = path_index.find(path_text);
    if (found == path_index.end()) {
      const std::size_t index = table.batches.size();
      table.batches.push_back(TruthBatch{path_text, {}});
      found = path_index.emplace(table.batches.back().path, index).first;
    }
    table.batches[found->second].rows.push_back(record);
    ++table.records;
  }
  std::sort(table.batches.begin(), table.batches.end(),
            [](const TruthBatch& lhs, const TruthBatch& rhs) {
              return lhs.path < rhs.path;
            });
  for (TruthBatch& batch : table.batches) {
    std::sort(batch.rows.begin(), batch.rows.end(),
              [](const CompactTruthRecord& lhs,
                 const CompactTruthRecord& rhs) {
                return lhs.line < rhs.line;
              });
  }
  return table;
}

}  // namespace glacier
