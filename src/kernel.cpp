#include "gsb/kernel.h"

#include "audit.h"
#include "gsb/charset.h"
#include "json.h"

#include <algorithm>
#include <cctype>
#include <cerrno>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <limits>
#include <map>
#include <memory>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>
#include <unordered_map>
#include <vector>

namespace gsb {
namespace {

enum class Kind {
  Container,
  Section,
  Station,
  Interval,
  Cancel,
  Correction,
  Field,
  Unknown,
};

enum class FieldKey {
  None,
  Id,
  Station,
  Interval,
  Start,
  End,
  Status,
  Budget,
  Length,
};

struct Attr {
  std::string name;
  std::string norm;
  std::string value;
  std::uint64_t value_abs = 0;
  bool has_value = false;
};

struct Draft {
  std::string id;
  std::string station;
  std::string interval;
  std::string start;
  std::string end;
  std::string status;
  double budget = 0.0;
  bool has_id = false;
  bool has_station = false;
  bool has_interval = false;
  bool has_start = false;
  bool has_end = false;
  bool has_status = false;
  bool has_budget = false;
  DecodeFailure decode_failure = DecodeFailure::None;
  std::uint64_t decode_fault_abs = 0;
  std::string decode_detail;
};

struct StoredSection {
  std::uint32_t id_offset = 0;
  std::uint32_t id_length = 0;
  std::uint32_t start_offset = 0;
  std::uint32_t start_length = 0;
  std::uint32_t end_offset = 0;
  std::uint32_t end_length = 0;
  std::uint32_t station_id = 0;
  std::uint32_t interval_id = 0;
  std::uint32_t status_id = 0;
  double budget = 0.0;
  std::uint64_t document = 0;
  std::uint64_t event_seq = 0;
  const char* basis = "section_reported";
  bool active = false;
  bool canceled = false;
};

class SectionTable {
 public:
  SectionTable() {
    pool_.emplace_back();
    pool_index_.emplace(std::string_view(pool_.back()), 0);
    rehash(1024);
  }

  int find(std::string_view id) const {
    if (buckets_.empty()) {
      return -1;
    }
    const std::size_t mask = buckets_.size() - 1;
    std::size_t slot = static_cast<std::size_t>(hashId(id)) & mask;
    for (std::size_t probes = 0; probes <= mask; ++probes) {
      const std::uint32_t bucket = buckets_[slot];
      if (bucket == 0) {
        return -1;
      }
      const std::size_t index = bucket - 1;
      if (idOf(items_[index]) == id) {
        return static_cast<int>(index);
      }
      slot = (slot + 1) & mask;
    }
    return -1;
  }

  std::size_t insert(std::string_view id) {
    if ((items_.size() + 1) * 10 >= buckets_.size() * 7) {
      rehash(buckets_.size() * 2);
    }
    StoredSection section;
    const auto [offset, length] = appendArena(id);
    section.id_offset = offset;
    section.id_length = length;
    section.status_id = intern("active");
    const std::size_t index = items_.size();
    items_.push_back(section);
    place(buckets_, index);
    return index;
  }

  std::size_t size() const noexcept { return items_.size(); }
  StoredSection& at(std::size_t index) { return items_[index]; }
  const StoredSection& at(std::size_t index) const { return items_[index]; }
  std::deque<StoredSection>& items() noexcept { return items_; }
  const std::deque<StoredSection>& items() const noexcept { return items_; }

  std::string_view idOf(const StoredSection& section) const {
    return std::string_view(arena_.data() + section.id_offset,
                            section.id_length);
  }
  std::string_view startOf(const StoredSection& section) const {
    return section.start_length == 0
               ? std::string_view()
               : std::string_view(arena_.data() + section.start_offset,
                                  section.start_length);
  }
  std::string_view endOf(const StoredSection& section) const {
    return section.end_length == 0
               ? std::string_view()
               : std::string_view(arena_.data() + section.end_offset,
                                  section.end_length);
  }
  const std::string& poolString(std::uint32_t id) const {
    static const std::string empty;
    return id < pool_.size() ? pool_[id] : empty;
  }
  std::string_view stationOf(const StoredSection& section) const {
    return poolString(section.station_id);
  }
  std::string_view intervalOf(const StoredSection& section) const {
    return poolString(section.interval_id);
  }
  std::string_view statusOf(const StoredSection& section) const {
    return poolString(section.status_id);
  }

  void mergeDraft(StoredSection& section, const Draft& draft) {
    if (draft.has_station) {
      section.station_id = intern(draft.station);
    }
    if (draft.has_interval) {
      section.interval_id = intern(draft.interval);
    }
    if (draft.has_start) {
      const auto [offset, length] = appendArena(draft.start);
      section.start_offset = offset;
      section.start_length = length;
    }
    if (draft.has_end) {
      const auto [offset, length] = appendArena(draft.end);
      section.end_offset = offset;
      section.end_length = length;
    }
    if (draft.has_status) {
      section.status_id = intern(draft.status);
    }
    if (draft.has_budget) {
      section.budget = draft.budget;
    }
  }

  EffectiveSection materialize(const StoredSection& section) const {
    EffectiveSection out;
    out.id = std::string(idOf(section));
    out.station = poolString(section.station_id);
    out.interval = poolString(section.interval_id);
    out.start = std::string(startOf(section));
    out.end = std::string(endOf(section));
    out.status = poolString(section.status_id);
    out.budget = section.budget;
    out.document = section.document;
    out.event_seq = section.event_seq;
    out.basis = section.basis;
    return out;
  }

  void clearPayload(StoredSection& section) {
    section.start_offset = 0;
    section.start_length = 0;
    section.end_offset = 0;
    section.end_length = 0;
    section.station_id = 0;
    section.interval_id = 0;
    section.status_id = 0;
    section.budget = 0.0;
  }

 private:
  static std::uint64_t hashId(std::string_view value) {
    std::uint64_t hash = 14695981039346656037ull;
    for (unsigned char c : value) {
      hash ^= c;
      hash *= 1099511628211ull;
    }
    return hash;
  }

  std::pair<std::uint32_t, std::uint32_t> appendArena(
      std::string_view value) {
    const std::size_t offset = arena_.size();
    arena_.append(value);
    return {static_cast<std::uint32_t>(offset),
            static_cast<std::uint32_t>(value.size())};
  }

  std::uint32_t intern(std::string_view value) {
    auto it = pool_index_.find(value);
    if (it != pool_index_.end()) {
      return it->second;
    }
    pool_.emplace_back(value);
    const std::uint32_t id = static_cast<std::uint32_t>(pool_.size() - 1);
    pool_index_.emplace(pool_.back(), id);
    return id;
  }

  void place(std::vector<std::uint32_t>& buckets, std::size_t index) {
    const std::size_t mask = buckets.size() - 1;
    std::size_t slot =
        static_cast<std::size_t>(hashId(idOf(items_[index]))) & mask;
    while (buckets[slot] != 0) {
      slot = (slot + 1) & mask;
    }
    buckets[slot] = static_cast<std::uint32_t>(index) + 1;
  }

  void rehash(std::size_t capacity) {
    std::size_t target = 16;
    while (target < capacity) {
      target <<= 1;
    }
    std::vector<std::uint32_t> buckets(target, 0);
    for (std::size_t i = 0; i < items_.size(); ++i) {
      const std::size_t mask = buckets.size() - 1;
      std::size_t slot =
          static_cast<std::size_t>(hashId(idOf(items_[i]))) & mask;
      while (buckets[slot] != 0) {
        slot = (slot + 1) & mask;
      }
      buckets[slot] = static_cast<std::uint32_t>(i) + 1;
    }
    buckets_.swap(buckets);
  }

  std::string arena_;
  std::deque<StoredSection> items_;
  std::vector<std::uint32_t> buckets_;
  std::deque<std::string> pool_;
  std::unordered_map<std::string_view, std::uint32_t> pool_index_;
};

struct Frame {
  std::string name;
  std::string norm;
  Kind kind = Kind::Unknown;
  FieldKey field = FieldKey::None;
  std::vector<Attr> attrs;
  std::uint64_t start_abs = 0;
  std::uint64_t content_start_abs = 0;
  std::string text;
  std::uint64_t text_start_abs = 0;
  bool text_overflow = false;

  int enclosing_section = -1;
  int enclosing_record = -1;
  int ancestor_station = -1;
  int ancestor_interval = -1;

  Draft draft;
  bool has_length = false;
  bool length_uses_total = false;
  std::uint64_t expected_length = 0;
  std::uint64_t length_attr_abs = 0;
  bool length_bad = false;

  std::string target;
  bool has_target = false;
  DecodeFailure decode_failure = DecodeFailure::None;
  std::uint64_t decode_fault_abs = 0;
  std::string decode_detail;
};

struct IntervalState {
  std::string station;
  std::string interval;
  double occupied = 0.0;
  std::uint64_t sections = 0;
};

std::string asciiLower(std::string_view value) {
  std::string out(value);
  for (char& c : out) {
    const unsigned char u = static_cast<unsigned char>(c);
    if (u < 0x80) {
      c = static_cast<char>(std::tolower(u));
    }
  }
  return out;
}

std::string canonical(std::string_view raw) {
  std::string_view value = raw;
  const std::size_t colon = value.rfind(':');
  if (colon != std::string_view::npos) {
    value.remove_prefix(colon + 1);
  }
  std::string out;
  out.reserve(value.size());
  for (unsigned char c : value) {
    if (c >= 0x80) {
      out.push_back(static_cast<char>(c));
      continue;
    }
    if (std::isalnum(c)) {
      out.push_back(static_cast<char>(std::tolower(c)));
    }
  }
  return out;
}

bool oneOf(const std::string& value,
           std::initializer_list<std::string_view> choices) {
  for (std::string_view choice : choices) {
    if (value == choice) {
      return true;
    }
  }
  return false;
}

FieldKey fieldForKey(std::string_view norm) {
  if (oneOf(std::string(norm), {"id", "uid", "workid", "worksectionid",
                                "sectionid", "jobid", "taskid", "segmentid",
                                "code", "编号", "作业段标识", "标识",
                                "worksegmentid", "recordid", "ref", "refid",
                                "target", "targetid", "origin", "originid",
                                "identifier", "key", "workno", "sectionno",
                                "jobno", "段号", "作业编号"})) {
    return FieldKey::Id;
  }
  if (oneOf(std::string(norm), {"station", "stationname", "stationtitle",
                                "stname", "stationtext", "车站", "站名",
                                "所辖车站", "车站名", "变电所名"})) {
    return FieldKey::Station;
  }
  if (oneOf(std::string(norm), {"interval", "intervalid", "stationinterval",
                                "stationintervalid", "sectioninterval",
                                "powerarm", "arm", "区间", "车站区间",
                                "供电臂", "区间标识", "intervalno",
                                "armno"})) {
    return FieldKey::Interval;
  }
  if (oneOf(std::string(norm), {"start", "starttime", "begintime", "begin",
                                "from", "fromtime", "beginat", "startat",
                                "plannedstart", "startdatetime", "开始",
                                "起始", "开始时间", "起始时间"})) {
    return FieldKey::Start;
  }
  if (oneOf(std::string(norm), {"end", "endtime", "finishtime", "finish",
                                "to", "totime", "endat", "plannedend",
                                "enddatetime", "结束", "终止", "结束时间",
                                "终止时间"})) {
    return FieldKey::End;
  }
  if (oneOf(std::string(norm), {"status", "state", "phase", "状态"})) {
    return FieldKey::Status;
  }
  if (oneOf(std::string(norm), {"budget", "budgetvalue", "cost", "load",
                                "occupancy", "occupied", "weight",
                                "budgetoccupied", "occupiedbudget", "usage",
                                "plannedbudget", "预算", "占用", "预算占用",
                                "区间预算", "区间作业预算"})) {
    return FieldKey::Budget;
  }
  if (oneOf(std::string(norm), {"length", "len", "bytes", "bytelength",
                                "contentlength", "payloadlength", "size",
                                "totallength", "fulllength", "framelength",
                                "区段长度", "长度", "内容长度", "字节数"})) {
    return FieldKey::Length;
  }
  return FieldKey::None;
}

Kind kindFor(std::string_view tag_norm, std::string_view type_norm) {
  const std::string type(type_norm);
  if (!type.empty()) {
    if (oneOf(type, {"section", "worksection", "worksegment", "jobsection",
                     "segment", "作业段"})) {
      return Kind::Section;
    }
    if (oneOf(type, {"cancel", "revoke", "revocation", "delete",
                     "撤销"})) {
      return Kind::Cancel;
    }
    if (oneOf(type, {"correction", "correct", "amend", "revision", "update",
                     "更正"})) {
      return Kind::Correction;
    }
    if (oneOf(type, {"station", "车站"})) {
      return Kind::Station;
    }
    if (oneOf(type, {"interval", "stationinterval", "sectioninterval",
                     "区间"})) {
      return Kind::Interval;
    }
  }

  const std::string tag(tag_norm);
  if (oneOf(tag, {"worksection", "worksectionnode", "worksegment", "section",
                  "jobsection", "tasksegment", "segment", "作业段",
                  "施工段"})) {
    return Kind::Section;
  }
  if (oneOf(tag, {"cancel", "cancelrecord", "revoke", "revocation", "remove",
                  "delete", "撤销", "撤销记录"})) {
    return Kind::Cancel;
  }
  if (oneOf(tag, {"correction", "correct", "amend", "revision", "update",
                  "更正", "更正记录"})) {
    return Kind::Correction;
  }
  if (oneOf(tag, {"station", "stationnode", "车站", "变电所", "站"})) {
    return Kind::Station;
  }
  if (oneOf(tag, {"interval", "stationinterval", "sectioninterval", "powerarm",
                  "arm", "区间", "车站区间", "供电臂"})) {
    return Kind::Interval;
  }
  if (fieldForKey(tag) != FieldKey::None) {
    return Kind::Field;
  }
  if (oneOf(tag, {"progress", "workprogress", "document", "message", "batch",
                  "data", "root", "records", "recordset", "progressdocument",
                  "检修进度", "报文"})) {
    return Kind::Container;
  }
  return Kind::Unknown;
}

bool parseUint64(std::string_view raw, std::uint64_t* value) {
  std::string text = trimAscii(raw);
  if (text.empty()) {
    return false;
  }
  std::uint64_t result = 0;
  for (unsigned char c : text) {
    if (c < '0' || c > '9') {
      return false;
    }
    const std::uint64_t digit = static_cast<std::uint64_t>(c - '0');
    if (result > (std::numeric_limits<std::uint64_t>::max() - digit) / 10) {
      return false;
    }
    result = result * 10 + digit;
  }
  *value = result;
  return true;
}

bool parseBudget(std::string_view raw, double* value) {
  std::string text = trimAscii(raw);
  if (text.empty()) {
    *value = 0.0;
    return true;
  }
  char* end = nullptr;
  errno = 0;
  const double result = std::strtod(text.c_str(), &end);
  if (errno != 0 || end == text.c_str() || *end != '\0' ||
      !std::isfinite(result)) {
    return false;
  }
  *value = result;
  return true;
}

bool isLengthKey(const std::string& key, bool* total) {
  if (oneOf(key, {"totallength", "fulllength", "framelength",
                  "完整长度"})) {
    *total = true;
    return true;
  }
  if (oneOf(key, {"length", "len", "bytes", "bytelength", "contentlength",
                  "payloadlength", "size", "区段长度", "长度",
                  "内容长度", "字节数"})) {
    *total = false;
    return true;
  }
  return false;
}

bool targetKey(std::string_view norm) {
  const std::string key(norm);
  return oneOf(key, {"id", "uid", "sectionid", "worksectionid", "workid",
                     "ref", "refid", "target", "targetid", "origin",
                     "originid", "jobid", "segmentid", "作业段标识",
                     "指向", "目标"});
}

bool canceledStatus(std::string_view status) {
  const std::string key = canonical(status);
  return oneOf(key, {"canceled", "cancelled", "revoked", "deleted", "void",
                     "撤销", "已撤销", "取消", "已取消", "作废"});
}

std::string intervalKey(const std::string& station,
                        const std::string& interval) {
  std::string key;
  key.reserve(station.size() + interval.size() + 1);
  key.append(station);
  key.push_back('\x1f');
  key.append(interval);
  return key;
}

std::size_t findTagEnd(std::string_view buffer, std::size_t start) {
  char quote = 0;
  for (std::size_t i = start + 1; i < buffer.size(); ++i) {
    const char c = buffer[i];
    if (quote != 0) {
      if (c == quote) {
        quote = 0;
      }
      continue;
    }
    if (c == '\'' || c == '"') {
      quote = c;
    } else if (c == '>') {
      return i;
    }
  }
  return std::string_view::npos;
}

std::size_t findDoctypeEnd(std::string_view buffer, std::size_t start) {
  int bracket_depth = 0;
  char quote = 0;
  for (std::size_t i = start + 2; i < buffer.size(); ++i) {
    const char c = buffer[i];
    if (quote != 0) {
      if (c == quote) {
        quote = 0;
      }
      continue;
    }
    if (c == '\'' || c == '"') {
      quote = c;
    } else if (c == '[') {
      ++bracket_depth;
    } else if (c == ']' && bracket_depth > 0) {
      --bracket_depth;
    } else if (c == '>' && bracket_depth == 0) {
      return i;
    }
  }
  return std::string_view::npos;
}

std::vector<Attr> parseAttrs(std::string_view body, std::uint64_t body_abs) {
  std::vector<Attr> attrs;
  std::size_t i = 0;
  const std::size_t n = body.size();
  while (i < n) {
    while (i < n && std::isspace(static_cast<unsigned char>(body[i]))) {
      ++i;
    }
    if (i >= n || body[i] == '/' || body[i] == '>') {
      break;
    }
    const std::size_t name_start = i;
    while (i < n && !std::isspace(static_cast<unsigned char>(body[i])) &&
           body[i] != '=' && body[i] != '/' && body[i] != '>') {
      ++i;
    }
    if (i == name_start) {
      ++i;
      continue;
    }
    Attr attr;
    attr.name.assign(body.substr(name_start, i - name_start));
    attr.norm = canonical(attr.name);
    while (i < n && std::isspace(static_cast<unsigned char>(body[i]))) {
      ++i;
    }
    if (i < n && body[i] == '=') {
      ++i;
      while (i < n && std::isspace(static_cast<unsigned char>(body[i]))) {
        ++i;
      }
      if (i < n && (body[i] == '\'' || body[i] == '"')) {
        const char quote = body[i++];
        const std::size_t value_start = i;
        while (i < n && body[i] != quote) {
          ++i;
        }
        attr.value.assign(body.substr(value_start, i - value_start));
        attr.value_abs = body_abs + value_start;
        attr.has_value = true;
        if (i < n) {
          ++i;
        }
      } else {
        const std::size_t value_start = i;
        while (i < n && !std::isspace(static_cast<unsigned char>(body[i])) &&
               body[i] != '/' && body[i] != '>') {
          ++i;
        }
        attr.value.assign(body.substr(value_start, i - value_start));
        attr.value_abs = body_abs + value_start;
        attr.has_value = true;
      }
    }
    attrs.push_back(std::move(attr));
  }
  return attrs;
}

const Attr* findAttr(const Frame& frame, std::string_view norm) {
  for (const Attr& attr : frame.attrs) {
    if (attr.norm == norm) {
      return &attr;
    }
  }
  return nullptr;
}

}  // namespace

class Kernel::Impl {
 public:
  explicit Impl(KernelOptions options) : options_(std::move(options)) {
    if (options_.audit.enabled) {
      audit_ = std::make_unique<detail::AuditLog>(
          options_.audit.directory, options_.audit.max_bytes,
          options_.audit.segment_bytes);
    }
    buffer_.reserve(256 * 1024);
  }

  void feed(const void* data, std::size_t size) {
    if (finished_) {
      throw std::logic_error("Kernel::feed called after finish");
    }
    stats_.input_bytes += size;
    const char* bytes = static_cast<const char*>(data);
    buffer_.append(bytes, size);
    process();
  }

  void finish() {
    if (finished_) {
      return;
    }
    process();
    if (in_document_) {
      emitOpenStructureRejects();
      finalizeDocument();
    } else if (preamble_) {
      addReject(RejectCategory::StructureUnclosed, doc_start_abs_,
                doc_start_abs_, "xml", "document has no root element");
      finalizeDocument();
    } else if (cursor_ < buffer_.size() && buffer_[cursor_] == '<') {
      startDocument(absAt(cursor_));
      addReject(RejectCategory::StructureUnclosed, absAt(cursor_),
                absAt(cursor_), "fragment",
                "incomplete document start at end of stream");
      finalizeDocument();
    }
    if (cursor_ != 0) {
      compact();
    }
    finished_ = true;
    if (audit_) {
      audit_->writeFinalSnapshot([this](std::ostream& out) {
        writeSnapshotJson(out, false);
      });
    }
  }

  Snapshot snapshot() const {
    Snapshot snapshot;
    snapshot.stats = stats_;
    for (const StoredSection& section : sections_.items()) {
      if (section.active) {
        snapshot.active_sections.push_back(sections_.materialize(section));
      }
    }
    for (const auto& [key, interval] : intervals_) {
      (void)key;
      if (interval.sections == 0) {
        continue;
      }
      snapshot.interval_budgets.push_back(
          IntervalBudget{interval.station, interval.interval,
                         interval.occupied, interval.sections});
    }
    snapshot.rejects = rejects_;
    return snapshot;
  }

  void writeSnapshotJson(std::ostream& out, bool pretty,
                         std::string_view extra_members = {}) const {
    std::string scratch;
    scratch.reserve(256);
    auto indent = [&](int depth) {
      if (pretty) {
        out.put('\n');
        for (int i = 0; i < depth * 2; ++i) {
          out.put(' ');
        }
      }
    };
    auto comma = [&]() { out.put(','); };
    auto str = [&](std::string_view value) {
      scratch.clear();
      detail::appendJsonString(scratch, value);
      out.write(scratch.data(), static_cast<std::streamsize>(scratch.size()));
    };

    out.put('{');
    indent(1);
    out << "\"documents\":" << stats_.documents;
    comma();
    indent(1);
    out << "\"active_sections\":[";
    bool first = true;
    for (const StoredSection& section : sections_.items()) {
      if (!section.active) {
        continue;
      }
      if (!first) {
        comma();
      }
      first = false;
      indent(2);
      out.put('{');
      indent(3);
      out << "\"id\":";
      str(sections_.idOf(section));
      comma();
      indent(3);
      out << "\"station\":";
      str(sections_.stationOf(section));
      comma();
      indent(3);
      out << "\"interval\":";
      str(sections_.intervalOf(section));
      comma();
      indent(3);
      out << "\"start\":";
      str(sections_.startOf(section));
      comma();
      indent(3);
      out << "\"end\":";
      str(sections_.endOf(section));
      comma();
      indent(3);
      out << "\"status\":";
      str(sections_.statusOf(section));
      comma();
      indent(3);
      out << "\"budget\":" << detail::jsonNumber(section.budget);
      comma();
      indent(3);
      out << "\"document\":" << section.document;
      comma();
      indent(3);
      out << "\"basis\":";
      str(section.basis);
      indent(2);
      out.put('}');
    }
    if (!first) {
      indent(1);
    }
    out.put(']');
    comma();
    indent(1);
    out << "\"interval_budgets\":[";
    first = true;
    for (const auto& [key, interval] : intervals_) {
      (void)key;
      if (interval.sections == 0) {
        continue;
      }
      if (!first) {
        comma();
      }
      first = false;
      indent(2);
      out.put('{');
      indent(3);
      out << "\"station\":";
      str(interval.station);
      comma();
      indent(3);
      out << "\"interval\":";
      str(interval.interval);
      comma();
      indent(3);
      out << "\"occupied\":" << detail::jsonNumber(interval.occupied);
      comma();
      indent(3);
      out << "\"sections\":" << interval.sections;
      indent(2);
      out.put('}');
    }
    if (!first) {
      indent(1);
    }
    out.put(']');
    comma();
    indent(1);
    out << "\"rejects\":[";
    for (std::size_t i = 0; i < rejects_.size(); ++i) {
      const Reject& reject = rejects_[i];
      if (i != 0) {
        comma();
      }
      indent(2);
      out.put('{');
      indent(3);
      out << "\"category\":";
      str(rejectCategoryToken(reject.category));
      comma();
      indent(3);
      out << "\"category_zh\":";
      str(rejectCategoryText(reject.category));
      comma();
      indent(3);
      out << "\"document\":" << reject.document;
      comma();
      indent(3);
      out << "\"document_id\":";
      str(reject.document_id);
      comma();
      indent(3);
      out << "\"offset\":" << reject.offset;
      comma();
      indent(3);
      out << "\"relative_offset\":" << reject.offset;
      comma();
      indent(3);
      out << "\"fault_offset\":" << reject.fault_offset;
      comma();
      indent(3);
      out << "\"tag\":";
      str(reject.tag);
      comma();
      indent(3);
      out << "\"detail\":";
      str(reject.detail);
      indent(2);
      out.put('}');
    }
    if (!rejects_.empty()) {
      indent(1);
    }
    out.put(']');
    comma();
    indent(1);
    out << "\"stats\":{";
    indent(2);
    out << "\"input_bytes\":" << stats_.input_bytes;
    comma();
    indent(2);
    out << "\"documents\":" << stats_.documents;
    comma();
    indent(2);
    out << "\"events\":" << stats_.events;
    comma();
    indent(2);
    out << "\"accepted_sections\":" << stats_.accepted_sections;
    comma();
    indent(2);
    out << "\"corrected_sections\":" << stats_.corrected_sections;
    comma();
    indent(2);
    out << "\"canceled_sections\":" << stats_.canceled_sections;
    comma();
    indent(2);
    out << "\"rejected_fragments\":" << stats_.rejected_fragments;
    comma();
    indent(2);
    out << "\"recovered_charset_values\":"
        << stats_.recovered_charset_values;
    indent(1);
    out.put('}');
    if (!extra_members.empty()) {
      comma();
      indent(1);
      out.write(extra_members.data(),
                static_cast<std::streamsize>(extra_members.size()));
    }
    indent(0);
    out.put('}');
    out.put('\n');
  }

 private:
  void process() {
    while (!finished_ && cursor_ < buffer_.size()) {
      if (!in_document_) {
        const std::size_t lt = buffer_.find('<', cursor_);
        if (lt == std::string::npos) {
          scanOutsideBom(cursor_, buffer_.size());
          cursor_ = buffer_.size();
          break;
        }
        if (lt > cursor_) {
          scanOutsideBom(cursor_, lt);
        }
        cursor_ = lt;
      } else {
        const std::size_t lt = buffer_.find('<', cursor_);
        if (lt == std::string::npos) {
          appendText(buffer_.data() + cursor_, buffer_.size() - cursor_);
          cursor_ = buffer_.size();
          break;
        }
        if (lt > cursor_) {
          appendText(buffer_.data() + cursor_, lt - cursor_);
          cursor_ = lt;
        }
      }
      if (!parseMarkup()) {
        break;
      }
    }
    if (cursor_ != 0 && (cursor_ > 512 * 1024 || cursor_ == buffer_.size())) {
      compact();
    }
  }

  bool parseMarkup() {
    const std::size_t start = cursor_;
    const std::string_view view(buffer_.data() + start,
                                buffer_.size() - start);
    if (view.size() < 2) {
      return false;
    }

    if (view.substr(0, 4) == "<!--") {
      const std::size_t end = view.find("-->", 4);
      if (end == std::string_view::npos) {
        return false;
      }
      cursor_ += end + 3;
      return true;
    }
    if (view.substr(0, 9) == "<![CDATA[") {
      const std::size_t end = view.find("]]>", 9);
      if (end == std::string_view::npos) {
        return false;
      }
      if (in_document_ && !frames_.empty()) {
        appendText(view.data() + 9, end - 9);
      }
      cursor_ += end + 3;
      return true;
    }
    if (view.substr(0, 2) == "<?") {
      const std::size_t end = view.find("?>", 2);
      if (end == std::string_view::npos) {
        return false;
      }
      handleProcessingInstruction(
          view.substr(2, end - 2),
          absAt(start), view.substr(0, end + 2));
      cursor_ += end + 2;
      return true;
    }
    if (view.substr(0, 2) == "<!") {
      const std::size_t end = findDoctypeEnd(view, 0);
      if (end == std::string_view::npos) {
        return false;
      }
      cursor_ += end + 1;
      return true;
    }
    if (view.substr(0, 2) == "</") {
      const std::size_t end = findTagEnd(view, 0);
      if (end == std::string_view::npos) {
        return false;
      }
      std::string_view inside = view.substr(2, end - 2);
      while (!inside.empty() &&
             std::isspace(static_cast<unsigned char>(inside.back()))) {
        inside.remove_suffix(1);
      }
      handleEndTag(inside, absAt(start), absAt(start + end + 1));
      cursor_ += end + 1;
      return true;
    }

    const unsigned char first =
        view.size() > 1 ? static_cast<unsigned char>(view[1]) : 0;
    if (!(std::isalpha(first) || first == '_' || first == ':')) {
      appendText("<", 1);
      ++cursor_;
      return true;
    }

    const std::size_t end = findTagEnd(view, 0);
    if (end == std::string_view::npos) {
      return false;
    }
    handleStartTag(view.substr(0, end + 1), absAt(start),
                   absAt(start + end + 1));
    cursor_ += end + 1;
    return true;
  }

  void handleProcessingInstruction(std::string_view content,
                                   std::uint64_t start_abs,
                                   std::string_view complete) {
    std::string trimmed = trimAscii(content);
    if (trimmed.size() < 3 ||
        asciiLower(trimmed.substr(0, 3)) != "xml" ||
        (trimmed.size() > 3 &&
         !std::isspace(static_cast<unsigned char>(trimmed[3])))) {
      return;
    }
    if (in_document_) {
      emitOpenStructureRejects();
      frames_.clear();
      finalizeDocument();
    }
    if (preamble_) {
      addReject(RejectCategory::StructureUnclosed, doc_start_abs_,
                doc_start_abs_, "xml", "document has no root element");
      frames_.clear();
      finalizeDocument();
    }
    startDocument(start_abs);
    preamble_ = true;
    declared_charset_ = "GB18030";

    const std::string decl = asciiLower(complete);
    const std::size_t enc = decl.find("encoding");
    if (enc != std::string_view::npos) {
      std::size_t eq = decl.find('=', enc);
      if (eq != std::string_view::npos) {
        std::size_t q = eq + 1;
        while (q < decl.size() &&
               std::isspace(static_cast<unsigned char>(decl[q]))) {
          ++q;
        }
        if (q < decl.size() && (decl[q] == '\'' || decl[q] == '"')) {
          const char quote = decl[q++];
          const std::size_t value_start = q;
          while (q < decl.size() && decl[q] != quote) {
            ++q;
          }
          const std::string_view original = complete;
          declared_charset_ =
              std::string(original.substr(value_start, q - value_start));
        }
      }
    }
  }

  void handleStartTag(std::string_view token, std::uint64_t start_abs,
                      std::uint64_t end_abs) {
    if (token.size() < 3) {
      return;
    }
    std::size_t body_end = token.size() - 1;
    bool self_closing = false;
    while (body_end > 1 &&
           std::isspace(static_cast<unsigned char>(token[body_end - 1]))) {
      --body_end;
    }
    if (body_end > 1 && token[body_end - 1] == '/') {
      self_closing = true;
      --body_end;
      while (body_end > 1 &&
             std::isspace(static_cast<unsigned char>(token[body_end - 1]))) {
        --body_end;
      }
    }
    const std::string_view body = token.substr(1, body_end - 1);
    std::size_t name_end = 0;
    while (name_end < body.size() &&
           !std::isspace(static_cast<unsigned char>(body[name_end])) &&
           body[name_end] != '/') {
      ++name_end;
    }
    if (name_end == 0) {
      return;
    }

    const bool root = !in_document_;
    if (root) {
      if (!preamble_) {
        startDocument(start_abs);
      }
      in_document_ = true;
    }

    Frame frame;
    frame.name.assign(body.substr(0, name_end));
    frame.norm = canonical(frame.name);
    frame.start_abs = start_abs;
    frame.content_start_abs = end_abs;
    frame.attrs = parseAttrs(body.substr(name_end),
                             start_abs + 1 + name_end);
    frame.kind = Kind::Unknown;
    std::string type_norm;
    for (const Attr& attr : frame.attrs) {
      if (attr.norm == "type" || attr.norm == "kind" ||
          attr.norm == "action" || attr.norm == "event") {
        type_norm = canonical(attr.value);
        break;
      }
    }
    frame.kind = kindFor(frame.norm, type_norm);

    const int parent = frames_.empty()
                           ? -1
                           : static_cast<int>(frames_.size()) - 1;
    if (parent >= 0) {
      frame.enclosing_section = frames_[parent].enclosing_section;
      frame.enclosing_record = frames_[parent].enclosing_record;
      frame.ancestor_station = frames_[parent].kind == Kind::Station
                                   ? parent
                                   : frames_[parent].ancestor_station;
      frame.ancestor_interval = frames_[parent].kind == Kind::Interval
                                    ? parent
                                    : frames_[parent].ancestor_interval;
    }
    if (frame.kind == Kind::Field) {
      frame.field = fieldForKey(frame.norm);
      if (frame.field == FieldKey::None) {
        if (const Attr* name = findAttr(frame, "name")) {
          frame.field = fieldForKey(canonical(name->value));
        } else if (const Attr* key = findAttr(frame, "key")) {
          frame.field = fieldForKey(canonical(key->value));
        } else if (const Attr* field = findAttr(frame, "field")) {
          frame.field = fieldForKey(canonical(field->value));
        }
      }
    }

    const int self_index = static_cast<int>(frames_.size());
    if (frame.kind == Kind::Section) {
      frame.enclosing_section = self_index;
    }
    if (frame.kind == Kind::Cancel || frame.kind == Kind::Correction) {
      frame.enclosing_record = self_index;
    }

    if (root) {
      if (const Attr* encoding = findAttr(frame, "encoding")) {
        declared_charset_ = trimAscii(encoding->value);
      }
      if (const Attr* id = findAttr(frame, "docid")) {
        Draft ignored;
        decodeInto(frame, *id, &ignored, "document id");
        if (ignored.has_id) {
          current_doc_id_ = ignored.id;
        }
      } else if (const Attr* id = findAttr(frame, "documentid")) {
        Draft ignored;
        decodeInto(frame, *id, &ignored, "document id");
        if (ignored.has_id) {
          current_doc_id_ = ignored.id;
        }
      } else if (const Attr* id = findAttr(frame, "id")) {
        Draft ignored;
        decodeInto(frame, *id, &ignored, "document id");
        if (ignored.has_id) {
          current_doc_id_ = ignored.id;
        }
      }
    }

    inspectLength(frame);
    populateFromAttrs(frame);
    frames_.push_back(std::move(frame));
    if (self_closing) {
      closeBack(end_abs, end_abs, true, false);
    }
  }

  void handleEndTag(std::string_view raw_name, std::uint64_t start_abs,
                    std::uint64_t end_abs) {
    if (!in_document_) {
      return;
    }
    const std::string name = trimAscii(raw_name);
    int match = -1;
    for (int i = static_cast<int>(frames_.size()) - 1; i >= 0; --i) {
      if (frames_[static_cast<std::size_t>(i)].name == name) {
        match = i;
        break;
      }
    }
    if (match < 0) {
      return;
    }
    while (static_cast<int>(frames_.size()) - 1 > match) {
      closeBack(start_abs, start_abs, false, true);
    }
    closeBack(start_abs, end_abs, false, false);
  }

  void closeBack(std::uint64_t end_start_abs, std::uint64_t end_abs,
                 bool self_closing, bool implicit) {
    if (frames_.empty()) {
      return;
    }
    Frame frame = std::move(frames_.back());
    frames_.pop_back();
    if (frame.has_length) {
      const std::uint64_t content_length =
          self_closing ? 0 : (end_start_abs >= frame.content_start_abs
                                  ? end_start_abs - frame.content_start_abs
                                  : 0);
      const std::uint64_t total_length =
          end_abs >= frame.start_abs ? end_abs - frame.start_abs : 0;
      const std::uint64_t expected = frame.length_uses_total ? total_length
                                                              : content_length;
      const bool alt_ok = frame.expected_length ==
                          (frame.length_uses_total ? content_length
                                                   : total_length);
      frame.length_bad = frame.expected_length != expected && !alt_ok;
    }

    if (implicit) {
      addReject(RejectCategory::StructureUnclosed, frame.start_abs,
                frame.start_abs, frame.name,
                "element implicitly closed by a non-matching end tag");
    } else {
      finishFrame(frame, end_start_abs, end_abs);
    }

    if (frames_.empty()) {
      finalizeDocument();
    }
  }

  void finishFrame(Frame& frame, std::uint64_t end_start_abs,
                   std::uint64_t end_abs) {
    (void)end_abs;
    if (frame.kind == Kind::Container || frame.kind == Kind::Unknown) {
      if (frame.length_bad) {
        addReject(RejectCategory::LengthMismatch, frame.start_abs,
                  frame.length_attr_abs, frame.name,
                  "declared length does not match the fragment bytes");
      }
      return;
    }

    switch (frame.kind) {
      case Kind::Section:
        finishSection(frame, end_start_abs);
        break;
      case Kind::Cancel:
        finishCancel(frame, end_start_abs);
        break;
      case Kind::Correction:
        finishCorrection(frame, end_start_abs);
        break;
      case Kind::Station:
        finishStation(frame);
        break;
      case Kind::Interval:
        finishInterval(frame);
        break;
      case Kind::Field:
        finishField(frame);
        break;
      case Kind::Container:
      case Kind::Unknown:
        break;
    }
  }

  void finishSection(Frame& frame, std::uint64_t /*end_start_abs*/) {
    if (frame.length_bad) {
      addReject(RejectCategory::LengthMismatch, frame.start_abs,
                frame.length_attr_abs, frame.name,
                "declared length does not match the fragment bytes");
      return;
    }
    if (frame.draft.decode_failure != DecodeFailure::None) {
      rejectDecode(frame, frame.draft.decode_failure,
                   frame.draft.decode_fault_abs);
      return;
    }
    if (!frame.draft.has_station && frame.ancestor_station >= 0 &&
        frame.ancestor_station < static_cast<int>(frames_.size())) {
      std::string name;
      if (resolveName(frames_[static_cast<std::size_t>(frame.ancestor_station)],
                      &name, &frame.draft)) {
        frame.draft.station = std::move(name);
        frame.draft.has_station = true;
      }
    }
    if (!frame.draft.has_interval && frame.ancestor_interval >= 0 &&
        frame.ancestor_interval < static_cast<int>(frames_.size())) {
      std::string name;
      if (resolveName(frames_[static_cast<std::size_t>(frame.ancestor_interval)],
                      &name, &frame.draft)) {
        frame.draft.interval = std::move(name);
        frame.draft.has_interval = true;
      }
    }
    if (frame.draft.decode_failure != DecodeFailure::None) {
      rejectDecode(frame, frame.draft.decode_failure,
                   frame.draft.decode_fault_abs);
      return;
    }
    if (!frame.draft.has_id || frame.draft.id.empty()) {
      addReject(RejectCategory::StructureUnclosed, frame.start_abs,
                frame.start_abs, frame.name, "work section has no identifier");
      return;
    }
    if (frame.draft.has_status && canceledStatus(frame.draft.status)) {
      applySection(frame.draft, frame.start_abs);
      applyCancel(frame.draft.id, frame.start_abs, frame.start_abs,
                  "section status is canceled");
      return;
    }
    applySection(frame.draft, frame.start_abs);
  }

  void finishCancel(Frame& frame, std::uint64_t end_start_abs) {
    if (frame.length_bad) {
      addReject(RejectCategory::LengthMismatch, frame.start_abs,
                frame.length_attr_abs, frame.name,
                "declared length does not match the fragment bytes");
      return;
    }
    if (frame.decode_failure != DecodeFailure::None) {
      rejectDecode(frame, frame.decode_failure, frame.decode_fault_abs);
      return;
    }
    std::string target = frame.target;
    if (target.empty()) {
      DecodeResult decoded =
          decodeXmlValue(trimAscii(frame.text), declared_charset_);
      if (decoded.failure != DecodeFailure::None) {
        rejectDecode(frame, decoded.failure,
                     frame.text_start_abs + decoded.bad_offset);
        return;
      }
      target = trimAscii(decoded.text);
    }
    if (target.empty()) {
      addReject(RejectCategory::CancelTargetMissing, frame.start_abs,
                frame.start_abs, frame.name, "cancel has no target id");
      return;
    }
    applyCancel(target, frame.start_abs, frame.start_abs,
                "cancel record");
    (void)end_start_abs;
  }

  void finishCorrection(Frame& frame, std::uint64_t end_start_abs) {
    if (frame.length_bad) {
      addReject(RejectCategory::LengthMismatch, frame.start_abs,
                frame.length_attr_abs, frame.name,
                "declared length does not match the fragment bytes");
      return;
    }
    if (frame.draft.decode_failure != DecodeFailure::None) {
      rejectDecode(frame, frame.draft.decode_failure,
                   frame.draft.decode_fault_abs);
      return;
    }
    std::string target = frame.target;
    if (target.empty() && frame.draft.has_id) {
      target = frame.draft.id;
    }
    if (target.empty()) {
      DecodeResult decoded =
          decodeXmlValue(trimAscii(frame.text), declared_charset_);
      if (decoded.failure != DecodeFailure::None) {
        rejectDecode(frame, decoded.failure,
                     frame.text_start_abs + decoded.bad_offset);
        return;
      }
      target = trimAscii(decoded.text);
    }
    applyCorrection(target, frame.draft, frame.start_abs, frame.start_abs);
    (void)end_start_abs;
  }

  void finishStation(Frame& frame) {
    if (frame.length_bad) {
      addReject(RejectCategory::LengthMismatch, frame.start_abs,
                frame.length_attr_abs, frame.name,
                "declared length does not match the fragment bytes");
      return;
    }
    if (frame.decode_failure != DecodeFailure::None) {
      if (frame.enclosing_section >= 0 &&
          frame.enclosing_section < static_cast<int>(frames_.size())) {
        Draft& owner = frames_[static_cast<std::size_t>(frame.enclosing_section)]
                           .draft;
        if (owner.decode_failure == DecodeFailure::None) {
          owner.decode_failure = frame.decode_failure;
          owner.decode_fault_abs = frame.decode_fault_abs;
          owner.decode_detail = "station name";
        }
      } else {
        rejectDecode(frame, frame.decode_failure, frame.decode_fault_abs);
      }
      return;
    }
    if (frame.enclosing_section >= 0 &&
        frame.enclosing_section < static_cast<int>(frames_.size())) {
      Frame& owner =
          frames_[static_cast<std::size_t>(frame.enclosing_section)];
      if (owner.kind == Kind::Section && !owner.draft.has_station) {
        std::string name;
        Draft temporary;
        if (resolveName(frame, &name, &temporary)) {
          owner.draft.station = std::move(name);
          owner.draft.has_station = true;
        } else if (temporary.decode_failure != DecodeFailure::None) {
          owner.draft.decode_failure = temporary.decode_failure;
          owner.draft.decode_fault_abs = temporary.decode_fault_abs;
          owner.draft.decode_detail = "station name";
        }
      }
    }
  }

  void finishInterval(Frame& frame) {
    if (frame.length_bad) {
      addReject(RejectCategory::LengthMismatch, frame.start_abs,
                frame.length_attr_abs, frame.name,
                "declared length does not match the fragment bytes");
      return;
    }
    if (frame.decode_failure != DecodeFailure::None) {
      if (frame.enclosing_section >= 0 &&
          frame.enclosing_section < static_cast<int>(frames_.size())) {
        Draft& owner = frames_[static_cast<std::size_t>(frame.enclosing_section)]
                           .draft;
        if (owner.decode_failure == DecodeFailure::None) {
          owner.decode_failure = frame.decode_failure;
          owner.decode_fault_abs = frame.decode_fault_abs;
          owner.decode_detail = "interval id";
        }
      } else {
        rejectDecode(frame, frame.decode_failure, frame.decode_fault_abs);
      }
      return;
    }
    if (frame.enclosing_section >= 0 &&
        frame.enclosing_section < static_cast<int>(frames_.size())) {
      Frame& owner =
          frames_[static_cast<std::size_t>(frame.enclosing_section)];
      if (owner.kind == Kind::Section && !owner.draft.has_interval) {
        std::string name;
        Draft temporary;
        if (resolveName(frame, &name, &temporary)) {
          owner.draft.interval = std::move(name);
          owner.draft.has_interval = true;
        } else if (temporary.decode_failure != DecodeFailure::None) {
          owner.draft.decode_failure = temporary.decode_failure;
          owner.draft.decode_fault_abs = temporary.decode_fault_abs;
          owner.draft.decode_detail = "interval id";
        }
      }
    }
  }

  void finishField(Frame& frame) {
    if (frame.length_bad) {
      addReject(RejectCategory::LengthMismatch, frame.start_abs,
                frame.length_attr_abs, frame.name,
                "declared length does not match the fragment bytes");
      return;
    }
    FieldKey key = frame.field;
    std::string raw;
    std::uint64_t raw_abs = frame.text_start_abs;
    if (const Attr* value = findAttr(frame, "value")) {
      raw = value->value;
      raw_abs = value->value_abs;
    } else {
      raw = frame.text;
    }
    raw = trimAscii(raw);
    if (raw.empty()) {
      return;
    }
    if (frame.enclosing_record >= 0 &&
        frame.enclosing_record < static_cast<int>(frames_.size())) {
      Frame& record =
          frames_[static_cast<std::size_t>(frame.enclosing_record)];
      if (record.kind == Kind::Cancel) {
        if (key != FieldKey::Id) {
          return;
        }
        DecodeResult decoded = decodeXmlValue(raw, declared_charset_);
        if (decoded.failure != DecodeFailure::None) {
          if (record.decode_failure == DecodeFailure::None) {
            record.decode_failure = decoded.failure;
            record.decode_fault_abs = raw_abs + decoded.bad_offset;
          }
          return;
        }
        record.target = trimAscii(decoded.text);
        record.has_target = true;
        return;
      }
      if (record.kind == Kind::Correction) {
        if (key == FieldKey::Length) {
          return;
        }
        DecodeResult decoded = decodeXmlValue(raw, declared_charset_);
        if (decoded.failure != DecodeFailure::None) {
          if (record.draft.decode_failure == DecodeFailure::None) {
            record.draft.decode_failure = decoded.failure;
            record.draft.decode_fault_abs = raw_abs + decoded.bad_offset;
          }
          return;
        }
        assignKey(record.draft, key, trimAscii(decoded.text), raw_abs);
        if (key == FieldKey::Id) {
          record.target = record.draft.id;
          record.has_target = true;
        }
        return;
      }
    }
    if (frame.enclosing_section < 0 ||
        frame.enclosing_section >= static_cast<int>(frames_.size())) {
      return;
    }
    Frame& owner = frames_[static_cast<std::size_t>(frame.enclosing_section)];
    if (owner.kind != Kind::Section) {
      return;
    }
    Draft& draft = owner.draft;
    if (key == FieldKey::Length) {
      bool total = false;
      isLengthKey(canonical(frame.name), &total);
      std::uint64_t expected = 0;
      owner.has_length = true;
      owner.length_uses_total = total;
      owner.length_attr_abs = raw_abs;
      if (!parseUint64(raw, &expected)) {
        owner.length_bad = true;
        owner.expected_length =
            std::numeric_limits<std::uint64_t>::max();
      } else {
        owner.expected_length = expected;
      }
      return;
    }
    DecodeResult decoded = decodeXmlValue(raw, declared_charset_);
    if (decoded.failure != DecodeFailure::None) {
      if (draft.decode_failure == DecodeFailure::None) {
        draft.decode_failure = decoded.failure;
        draft.decode_fault_abs = raw_abs + decoded.bad_offset;
        draft.decode_detail = frame.name;
      }
      return;
    }
    if (decoded.used_utf8_for_gb_declaration) {
      ++stats_.recovered_charset_values;
    }
    assignKey(draft, key, trimAscii(decoded.text), raw_abs);
  }

  bool resolveName(const Frame& frame, std::string* value, Draft* errors) {
    std::string raw;
    std::uint64_t raw_abs = frame.text_start_abs;
    for (const Attr& attr : frame.attrs) {
      const bool station_key =
          frame.kind == Kind::Station &&
          (attr.norm == "name" || attr.norm == "stationname" ||
           fieldForKey(attr.norm) == FieldKey::Station);
      const bool interval_key =
          frame.kind == Kind::Interval &&
          (attr.norm == "name" || attr.norm == "intervalid" ||
           attr.norm == "id" || attr.norm == "code" ||
           fieldForKey(attr.norm) == FieldKey::Interval);
      if (station_key || interval_key) {
        raw = attr.value;
        raw_abs = attr.value_abs;
        break;
      }
    }
    if (raw.empty()) {
      raw = frame.text;
    }
    raw = trimAscii(raw);
    if (raw.empty()) {
      return false;
    }
    DecodeResult decoded = decodeXmlValue(raw, declared_charset_);
    if (decoded.failure != DecodeFailure::None) {
      if (errors != nullptr && errors->decode_failure == DecodeFailure::None) {
        errors->decode_failure = decoded.failure;
        errors->decode_fault_abs = raw_abs + decoded.bad_offset;
        errors->decode_detail = frame.name;
      }
      return false;
    }
    if (decoded.used_utf8_for_gb_declaration) {
      ++stats_.recovered_charset_values;
    }
    *value = trimAscii(decoded.text);
    return true;
  }

  void inspectLength(Frame& frame) {
    for (const Attr& attr : frame.attrs) {
      bool total = false;
      if (!isLengthKey(attr.norm, &total)) {
        continue;
      }
      std::uint64_t value = 0;
      frame.has_length = true;
      frame.length_uses_total = total;
      frame.length_attr_abs = attr.value_abs;
      if (!parseUint64(attr.value, &value)) {
        frame.length_bad = true;
        frame.expected_length = std::numeric_limits<std::uint64_t>::max();
      } else {
        frame.expected_length = value;
      }
      break;
    }
  }

  void populateFromAttrs(Frame& frame) {
    if (frame.kind == Kind::Section ||
        frame.kind == Kind::Correction) {
      for (const Attr& attr : frame.attrs) {
        if ((frame.kind == Kind::Correction) && targetKey(attr.norm) &&
            attr.norm != "id") {
          if (attr.has_value) {
            std::string decoded;
            if (decodeAttr(frame, attr, &decoded)) {
              frame.target = trimAscii(decoded);
              frame.has_target = true;
            }
          }
          continue;
        }
        const FieldKey key = fieldForKey(attr.norm);
        if (key != FieldKey::None) {
          decodeInto(frame, attr, &frame.draft, attr.norm);
        }
      }
      if (frame.kind == Kind::Correction && !frame.has_target &&
          frame.draft.has_id) {
        frame.target = frame.draft.id;
        frame.has_target = true;
      }
    } else if (frame.kind == Kind::Cancel) {
      for (const Attr& attr : frame.attrs) {
        if (!targetKey(attr.norm) || !attr.has_value) {
          continue;
        }
        std::string decoded;
        if (decodeAttr(frame, attr, &decoded)) {
          frame.target = trimAscii(decoded);
          frame.has_target = true;
        }
        break;
      }
    } else if (frame.kind == Kind::Station ||
               frame.kind == Kind::Interval) {
      Draft scratch;
      resolveName(frame, &scratch.station, &scratch);
      if (scratch.decode_failure != DecodeFailure::None) {
        frame.decode_failure = scratch.decode_failure;
        frame.decode_fault_abs = scratch.decode_fault_abs;
      }
    } else if (frame.kind == Kind::Field) {
      for (const Attr& attr : frame.attrs) {
        if (attr.norm == "name" || attr.norm == "key" ||
            attr.norm == "field" || attr.norm == "value") {
          continue;
        }
        const FieldKey key = fieldForKey(attr.norm);
        if (key != FieldKey::None && frame.field == FieldKey::None) {
          frame.field = key;
        }
      }
    }
  }

  bool decodeAttr(const Frame& frame, const Attr& attr, std::string* value) {
    DecodeResult decoded = decodeXmlValue(attr.value, declared_charset_);
    if (decoded.failure != DecodeFailure::None) {
      if (frame.decode_failure == DecodeFailure::None) {
        const_cast<Frame&>(frame).decode_failure = decoded.failure;
        const_cast<Frame&>(frame).decode_fault_abs =
            attr.value_abs + decoded.bad_offset;
      }
      return false;
    }
    if (decoded.used_utf8_for_gb_declaration) {
      ++stats_.recovered_charset_values;
    }
    *value = std::move(decoded.text);
    return true;
  }

  void decodeInto(Frame& /*frame*/, const Attr& attr, Draft* draft,
                  std::string_view label) {
    DecodeResult decoded = decodeXmlValue(attr.value, declared_charset_);
    if (decoded.failure != DecodeFailure::None) {
      if (draft->decode_failure == DecodeFailure::None) {
        draft->decode_failure = decoded.failure;
        draft->decode_fault_abs = attr.value_abs + decoded.bad_offset;
        draft->decode_detail = std::string(label);
      }
      return;
    }
    if (decoded.used_utf8_for_gb_declaration) {
      ++stats_.recovered_charset_values;
    }
    const FieldKey key = fieldForKey(attr.norm);
    assignKey(*draft, key, trimAscii(decoded.text), attr.value_abs);
  }

  void assignKey(Draft& draft, FieldKey key, std::string value,
                 std::uint64_t value_abs) {
    (void)value_abs;
    switch (key) {
      case FieldKey::Id:
        draft.id = std::move(value);
        draft.has_id = true;
        break;
      case FieldKey::Station:
        draft.station = std::move(value);
        draft.has_station = true;
        break;
      case FieldKey::Interval:
        draft.interval = std::move(value);
        draft.has_interval = true;
        break;
      case FieldKey::Start:
        draft.start = std::move(value);
        draft.has_start = true;
        break;
      case FieldKey::End:
        draft.end = std::move(value);
        draft.has_end = true;
        break;
      case FieldKey::Status:
        draft.status = std::move(value);
        draft.has_status = true;
        break;
      case FieldKey::Budget: {
        double parsed = 0.0;
        if (parseBudget(value, &parsed)) {
          draft.budget = parsed;
          draft.has_budget = true;
        }
        break;
      }
      case FieldKey::None:
      case FieldKey::Length:
        break;
    }
  }

  void applySection(const Draft& draft, std::uint64_t source_abs) {
    const int existing = sections_.find(draft.id);
    const std::uint64_t seq = ++stats_.events;
    if (existing >= 0) {
      StoredSection& section =
          sections_.at(static_cast<std::size_t>(existing));
      if (section.canceled) {
        recordAudit(
            auditEvent("section_ignored_after_cancel", seq, current_doc_no_,
                       current_doc_id_, section, "cancel_tombstone"));
        return;
      }
      removeInterval(section);
      sections_.mergeDraft(section, draft);
      section.event_seq = seq;
      section.active = true;
      section.basis = "section_corrected";
      addInterval(section);
      ++stats_.accepted_sections;
      ++stats_.corrected_sections;
      return;
    }

    const std::size_t index = sections_.insert(draft.id);
    StoredSection& section = sections_.at(index);
    sections_.mergeDraft(section, draft);
    section.document = current_doc_no_;
    section.event_seq = seq;
    section.active = true;
    section.basis = "section_reported";
    addInterval(section);
    ++stats_.accepted_sections;
    (void)source_abs;
  }

  void applyCorrection(const std::string& target, const Draft& draft,
                       std::uint64_t source_abs, std::uint64_t fault_abs) {
    if (target.empty()) {
      addReject(RejectCategory::CancelTargetMissing, source_abs, fault_abs,
                "correction", "correction has no target id");
      return;
    }
    const int existing = sections_.find(target);
    if (existing < 0) {
      addReject(RejectCategory::CancelTargetMissing, source_abs, fault_abs,
                "correction", "correction target does not exist: " + target);
      return;
    }
    StoredSection& section = sections_.at(static_cast<std::size_t>(existing));
    const std::uint64_t seq = ++stats_.events;
    if (section.canceled) {
      recordAudit(auditEvent("correction_ignored_after_cancel", seq,
                             current_doc_no_, current_doc_id_, section,
                             "correction cannot revive a canceled section"));
      return;
    }
    removeInterval(section);
    sections_.mergeDraft(section, draft);
    section.event_seq = seq;
    section.basis = "section_corrected";
    if (draft.has_status && canceledStatus(draft.status)) {
      applyCancel(target, source_abs, fault_abs,
                  "correction status is canceled");
      return;
    }
    ++stats_.corrected_sections;
    addInterval(section);
  }

  void applyCancel(const std::string& target, std::uint64_t source_abs,
                   std::uint64_t fault_abs, const char* reason) {
    const int existing = sections_.find(target);
    if (existing < 0) {
      addReject(RejectCategory::CancelTargetMissing, source_abs, fault_abs,
                "cancel", std::string(reason) + ": target does not exist: " +
                             target);
      return;
    }
    StoredSection& section = sections_.at(static_cast<std::size_t>(existing));
    const std::uint64_t seq = ++stats_.events;
    if (section.active) {
      removeInterval(section);
      section.active = false;
    }
    section.canceled = true;
    section.basis = "section_canceled";
    section.event_seq = seq;
    ++stats_.canceled_sections;
    recordAudit(auditEvent(section.basis, seq, current_doc_no_,
                           current_doc_id_, section, reason));
    // The cancellation event above is the durable evidence. Keep only the
    // identifier tombstone so long-running streams do not retain dead payloads.
    sections_.clearPayload(section);
  }

  void removeInterval(const StoredSection& section) {
    const std::string key =
        intervalKey(std::string(sections_.stationOf(section)),
                    std::string(sections_.intervalOf(section)));
    auto it = intervals_.find(key);
    if (it == intervals_.end()) {
      return;
    }
    it->second.occupied -= section.budget;
    if (std::fabs(it->second.occupied) < 1e-9) {
      it->second.occupied = 0.0;
    }
    if (it->second.sections > 0) {
      --it->second.sections;
    }
    if (it->second.sections == 0) {
      intervals_.erase(it);
    }
  }

  void addInterval(const StoredSection& section) {
    const std::string station(sections_.stationOf(section));
    const std::string interval_name(sections_.intervalOf(section));
    const std::string key = intervalKey(station, interval_name);
    IntervalState& interval = intervals_[key];
    interval.station = station;
    interval.interval = interval_name;
    interval.occupied += section.budget;
    ++interval.sections;
  }

  std::string auditEvent(std::string_view type, std::uint64_t seq,
                         std::uint64_t document, std::string_view document_id,
                         const EffectiveSection& section,
                         std::string_view reason) const {
    std::string out;
    out.reserve(512);
    out.append("{\"type\":");
    detail::appendJsonString(out, type);
    out.append(",\"seq\":");
    out.append(std::to_string(seq));
    out.append(",\"document\":");
    out.append(std::to_string(document));
    out.append(",\"document_id\":");
    detail::appendJsonString(out, document_id);
    out.append(",\"section\":{\"id\":");
    detail::appendJsonString(out, section.id);
    out.append(",\"station\":");
    detail::appendJsonString(out, section.station);
    out.append(",\"interval\":");
    detail::appendJsonString(out, section.interval);
    out.append(",\"start\":");
    detail::appendJsonString(out, section.start);
    out.append(",\"end\":");
    detail::appendJsonString(out, section.end);
    out.append(",\"status\":");
    detail::appendJsonString(out, section.status);
    out.append(",\"budget\":");
    out.append(detail::jsonNumber(section.budget));
    out.append("},\"reason\":");
    detail::appendJsonString(out, reason);
    out.push_back('}');
    return out;
  }

  std::string auditEvent(std::string_view type, std::uint64_t seq,
                         std::uint64_t document, std::string_view document_id,
                         const StoredSection& section,
                         std::string_view reason) const {
    return auditEvent(type, seq, document, document_id,
                      sections_.materialize(section), reason);
  }

  std::string intervalAuditJson(const std::string& station,
                                const std::string& interval,
                                const IntervalState& state) const {
    std::string out;
    out.reserve(220);
    out.append("{\"type\":\"interval_budget\",\"seq\":");
    out.append(std::to_string(stats_.events));
    out.append(",\"document\":");
    out.append(std::to_string(current_doc_no_));
    out.append(",\"station\":");
    detail::appendJsonString(out, station);
    out.append(",\"interval\":");
    detail::appendJsonString(out, interval);
    out.append(",\"occupied\":");
    out.append(detail::jsonNumber(state.occupied));
    out.append(",\"sections\":");
    out.append(std::to_string(state.sections));
    out.push_back('}');
    return out;
  }

  void recordAudit(std::string record) {
    if (audit_) {
      audit_->appendRegular(std::move(record));
    }
  }

  void rejectDecode(const Frame& frame, DecodeFailure failure,
                    std::uint64_t fault_abs) {
    const RejectCategory category =
        failure == DecodeFailure::BrokenContinuation
            ? RejectCategory::BrokenContinuation
            : RejectCategory::CharsetMismatch;
    addReject(category, frame.start_abs, fault_abs, frame.name,
              "value cannot be decoded without a replacement character");
  }

  void addReject(RejectCategory category, std::uint64_t fragment_abs,
                 std::uint64_t fault_abs, std::string_view tag,
                 std::string detail) {
    Reject reject;
    reject.category = category;
    reject.document = current_doc_no_;
    reject.document_id = current_doc_id_;
    reject.offset = relativeOffset(fragment_abs);
    reject.fault_offset =
        fault_abs >= fragment_abs ? relativeOffset(fault_abs)
                                  : reject.offset;
    reject.tag = std::string(tag);
    reject.detail = std::move(detail);
    rejects_.push_back(reject);
    ++stats_.rejected_fragments;

    if (audit_) {
      std::string record;
      record.reserve(320);
      record.append("{\"type\":\"fragment_rejected\",\"document\":");
      record.append(std::to_string(reject.document));
      record.append(",\"document_id\":");
      detail::appendJsonString(record, reject.document_id);
      record.append(",\"category\":");
      detail::appendJsonString(record, rejectCategoryToken(reject.category));
      record.append(",\"category_zh\":");
      detail::appendJsonString(record, rejectCategoryText(reject.category));
      record.append(",\"offset\":");
      record.append(std::to_string(reject.offset));
      record.append(",\"fault_offset\":");
      record.append(std::to_string(reject.fault_offset));
      record.append(",\"tag\":");
      detail::appendJsonString(record, reject.tag);
      record.append(",\"detail\":");
      detail::appendJsonString(record, reject.detail);
      record.push_back('}');
      recordAudit(std::move(record));
    }
  }

  void emitOpenStructureRejects() {
    bool emitted_business = false;
    for (auto it = frames_.rbegin(); it != frames_.rend(); ++it) {
      if (it->kind == Kind::Section || it->kind == Kind::Cancel ||
          it->kind == Kind::Correction) {
        addReject(RejectCategory::StructureUnclosed, it->start_abs,
                  it->start_abs, it->name,
                  "fragment is incomplete at end of stream");
        emitted_business = true;
      }
    }
    if (!emitted_business && !frames_.empty()) {
      const Frame& root = frames_.front();
      addReject(RejectCategory::StructureUnclosed, root.start_abs,
                root.start_abs, root.name,
                "document is missing its closing marker");
    }
  }

  void startDocument(std::uint64_t start_abs) {
    if (pending_doc_start_override_ !=
        std::numeric_limits<std::uint64_t>::max()) {
      doc_start_abs_ = pending_doc_start_override_;
      pending_doc_start_override_ =
          std::numeric_limits<std::uint64_t>::max();
    } else {
      doc_start_abs_ = start_abs;
    }
    current_doc_no_ = ++next_doc_no_;
    current_doc_id_.clear();
    declared_charset_ = "GB18030";
  }

  void finalizeDocument() {
    ++stats_.documents;
    in_document_ = false;
    preamble_ = false;
    declared_charset_ = "GB18030";
    current_doc_id_.clear();
    current_doc_no_ = 0;
  }

  std::uint64_t relativeOffset(std::uint64_t absolute) const {
    return absolute >= doc_start_abs_ ? absolute - doc_start_abs_ : 0;
  }

  std::uint64_t absAt(std::size_t index) const {
    return stream_base_ + static_cast<std::uint64_t>(index);
  }

  void appendText(const char* data, std::size_t size) {
    if (!in_document_ || frames_.empty() || size == 0) {
      return;
    }
    Frame& frame = frames_.back();
    if (frame.text.empty()) {
      frame.text_start_abs = absAt(cursor_);
    }
    constexpr std::size_t kMaxText = 64 * 1024;
    if (frame.text.size() + size > kMaxText) {
      const std::size_t room =
          frame.text.size() < kMaxText ? kMaxText - frame.text.size() : 0;
      frame.text.append(data, room);
      frame.text_overflow = true;
    } else {
      frame.text.append(data, size);
    }
  }

  void compact() {
    if (cursor_ == 0) {
      return;
    }
    buffer_.erase(0, cursor_);
    stream_base_ += cursor_;
    cursor_ = 0;
  }

  void scanOutsideBom(std::size_t begin, std::size_t end) {
    if (begin >= end) {
      return;
    }
    std::string window = bom_carry_;
    const std::uint64_t window_abs =
        bom_carry_.empty() ? absAt(begin) : bom_carry_abs_;
    window.append(buffer_.data() + begin, end - begin);
    const std::size_t bom = window.rfind(
        std::string_view("\xEF\xBB\xBF", 3));
    if (bom != std::string::npos) {
      pending_doc_start_override_ = window_abs + bom;
    }
    if (window.size() > 2) {
      bom_carry_abs_ = window_abs + window.size() - 2;
      bom_carry_.assign(window.data() + window.size() - 2, 2);
    } else {
      bom_carry_ = std::move(window);
    }
  }

  KernelOptions options_;
  std::unique_ptr<detail::AuditLog> audit_;
  std::string buffer_;
  std::size_t cursor_ = 0;
  std::uint64_t stream_base_ = 0;
  std::vector<Frame> frames_;
  SectionTable sections_;
  std::map<std::string, IntervalState> intervals_;
  std::vector<Reject> rejects_;
  Stats stats_;

  bool in_document_ = false;
  bool preamble_ = false;
  bool finished_ = false;
  std::uint64_t doc_start_abs_ = 0;
  std::uint64_t current_doc_no_ = 0;
  std::uint64_t next_doc_no_ = 0;
  std::uint64_t pending_doc_start_override_ =
      std::numeric_limits<std::uint64_t>::max();
  std::string bom_carry_;
  std::uint64_t bom_carry_abs_ = 0;
  std::string current_doc_id_;
  std::string declared_charset_ = "GB18030";
};

Kernel::Kernel(KernelOptions options)
    : impl_(std::make_unique<Impl>(std::move(options))) {}

Kernel::~Kernel() = default;
Kernel::Kernel(Kernel&&) noexcept = default;
Kernel& Kernel::operator=(Kernel&&) noexcept = default;

void Kernel::feed(const void* data, std::size_t size) {
  impl_->feed(data, size);
}

void Kernel::feed(std::string_view bytes) {
  impl_->feed(bytes.data(), bytes.size());
}

void Kernel::finish() {
  impl_->finish();
}

Snapshot Kernel::snapshot() const {
  return impl_->snapshot();
}

void Kernel::writeSnapshotJson(std::ostream& out, bool pretty,
                               std::string_view extra_members) const {
  impl_->writeSnapshotJson(out, pretty, extra_members);
}

}  // namespace gsb
