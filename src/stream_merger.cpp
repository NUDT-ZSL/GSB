#include "brm/stream_merger.hpp"

#include <algorithm>
#include <chrono>
#include <map>
#include <sstream>
#include <utility>

#include "brm/json_writer.hpp"
#include "brm/xml_text.hpp"

namespace brm {

namespace {

std::string constructPendingId(std::string_view kind, std::uint64_t offset) {
    return "PF-" + std::string(kind) + "-" + std::to_string(offset);
}

bool isXmlNameByte(unsigned char c) {
    return c == ':' || c == '_' || c == '-' || c == '.' ||
           (c >= '0' && c <= '9') || (c >= 'A' && c <= 'Z') ||
           (c >= 'a' && c <= 'z') || c >= 0x80;
}

bool equalsAsciiName(std::string_view actual, std::string_view expected) {
    if (actual.size() != expected.size()) return false;
    for (std::size_t i = 0; i < actual.size(); ++i) {
        unsigned char a = static_cast<unsigned char>(actual[i]);
        unsigned char b = static_cast<unsigned char>(expected[i]);
        if (a == b) continue;
        if (a >= 'A' && a <= 'Z') a = static_cast<unsigned char>(a + 32);
        if (b >= 'A' && b <= 'Z') b = static_cast<unsigned char>(b + 32);
        if (a != b) return false;
    }
    return true;
}

bool matchesNameList(const std::string& name,
                     const std::vector<std::string>& names) {
    for (const std::string& expected : names) {
        if (name == expected || equalsAsciiName(name, expected)) return true;
    }
    return false;
}

std::size_t incompleteUtf8TailStart(std::string_view bytes) {
    if (bytes.empty()) return std::string_view::npos;
    std::size_t i = bytes.size();
    while (i > 0 &&
           (static_cast<unsigned char>(bytes[i - 1]) & 0xC0) == 0x80) {
        --i;
        if (bytes.size() - i > 3) return std::string_view::npos;
    }
    if (i == 0) return std::string_view::npos;
    unsigned char lead = static_cast<unsigned char>(bytes[i - 1]);
    std::size_t expected_length = 0;
    if ((lead & 0xE0) == 0xC0) expected_length = 2;
    else if ((lead & 0xF0) == 0xE0) expected_length = 3;
    else if ((lead & 0xF8) == 0xF0) expected_length = 4;
    else return std::string_view::npos;
    std::size_t have = bytes.size() - (i - 1);
    if (have < expected_length) return i - 1;
    return std::string_view::npos;
}

void addUnique(std::vector<std::string>& values, const std::string& value) {
    if (value.empty()) return;
    if (std::find(values.begin(), values.end(), value) == values.end()) {
        values.push_back(value);
    }
}

} // namespace

struct StreamMerger::Frame {
    std::string name;
    std::uint64_t start = 0;
    std::uint64_t end = 0;
    int occurrence = 0;
    std::string path;
    std::string xpath;
    std::vector<Attribute> attributes;
    std::map<std::string, int> child_counts;
    std::string text_raw;
    bool is_record = false;
    bool is_description = false;
    bool self_closing = false;
    int source_index = -1;
};

struct StreamMerger::ActiveRecord {
    std::uint64_t ordinal = 0;
    std::string id;
    std::string observation_point;
    std::string id_text;
    std::string station_text;
    std::uint64_t begin = 0;
    std::uint64_t end = 0;
    bool result_emitted = false;
    bool failed = false;
};

struct StreamMerger::ActiveDescription {
    std::uint64_t start_begin = 0;
    std::uint64_t start_end = 0;
    std::string path;
    std::string xpath;
    std::vector<SourceSegment> sources;
    std::string plain_raw;
    std::uint64_t plain_begin = 0;
    bool plain_active = false;
    std::vector<std::string> resolved_pending;
};

StreamMerger::StreamMerger(ParserOptions options, RecordSink sink)
    : options_(std::move(options)), sink_(std::move(sink)) {}

StreamMerger::~StreamMerger() = default;

void StreamMerger::setSink(RecordSink sink) { sink_ = std::move(sink); }

const ParseMetrics& StreamMerger::metrics() const { return metrics_; }

void StreamMerger::feed(std::string_view data) {
    feed(reinterpret_cast<const std::uint8_t*>(data.data()), data.size());
}

void StreamMerger::feed(const std::uint8_t* data, std::size_t size) {
    if (finished_ || size == 0) return;
    std::uint64_t base = total_bytes_;
    metrics_.bytes += static_cast<std::uint64_t>(size);
    processBytes(data, size, base);
    total_bytes_ += static_cast<std::uint64_t>(size);
}

void StreamMerger::processBytes(const std::uint8_t* data, std::size_t size,
                                std::uint64_t base_offset) {
    for (std::size_t i = 0; i < size; ++i) {
        consumeByte(data[i], base_offset + i);
    }
}

bool StreamMerger::isRecordName(const std::string& name) const {
    return matchesNameList(name, options_.record_names);
}

bool StreamMerger::isDescriptionName(const std::string& name) const {
    return matchesNameList(name, options_.description_names);
}

bool StreamMerger::isIdAttribute(const std::string& name) const {
    return matchesNameList(name, options_.id_attribute_names);
}

bool StreamMerger::isStationAttribute(const std::string& name) const {
    return matchesNameList(name, options_.station_attribute_names);
}

std::string StreamMerger::framePath(const Frame& parent,
                                   const std::string& name,
                                   int occurrence) const {
    bool indexed = isRecordName(name) || occurrence > 1;
    std::string path = parent.path + "/" + name;
    if (indexed) path += "[" + std::to_string(occurrence) + "]";
    return path;
}

void StreamMerger::consumeByte(std::uint8_t value, std::uint64_t offset) {
    switch (lex_state_) {
        case LexState::Text:
            if (value == '<') beginMarkup(value, offset);
            else routeTextByte(value, offset);
            break;
        case LexState::Markup:
            handleMarkupByte(value, offset);
            break;
        case LexState::Comment:
            handleCommentByte(value, offset);
            break;
        case LexState::CData:
            handleCDataByte(value, offset);
            break;
        case LexState::CDataLookahead:
            handleCDataLookaheadByte(value, offset);
            break;
        case LexState::ProcessingInstruction:
            handleProcessingInstructionByte(value, offset);
            break;
    }
}

void StreamMerger::routeTextByte(std::uint8_t value, std::uint64_t offset) {
    if (description_) {
        Frame* top = stack_.empty() ? nullptr : &stack_.back();
        bool direct_description_text = top == nullptr || top->is_description;
        if (direct_description_text) {
            if (!description_->plain_active) {
                description_->plain_active = true;
                description_->plain_begin = offset;
                description_->plain_raw.clear();
            }
            description_->plain_raw.push_back(static_cast<char>(value));
        } else if (top != nullptr) {
            top->text_raw.push_back(static_cast<char>(value));
        }
        return;
    }

    if (record_ && !stack_.empty()) {
        const Frame& top = stack_.back();
        if (isIdAttribute(top.name) && !top.text_raw.empty()) {
            record_->id_text.push_back(static_cast<char>(value));
        } else if (isStationAttribute(top.name)) {
            record_->station_text.push_back(static_cast<char>(value));
        }
    }
}

void StreamMerger::flushPlainSegment() {
    if (!description_ || !description_->plain_active) return;
    SourceSegment segment;
    segment.kind = "plain_text";
    segment.text = description_->plain_raw;
    segment.range = {
        description_->plain_begin,
        description_->plain_begin + description_->plain_raw.size()
    };
    segment.token_range = segment.range;
    description_->sources.push_back(std::move(segment));
    description_->plain_active = false;
    description_->plain_raw.clear();
}

void StreamMerger::beginMarkup(std::uint8_t value, std::uint64_t offset) {
    flushPlainSegment();
    lex_state_ = LexState::Markup;
    markup_buffer_.assign(1, static_cast<char>(value));
    markup_start_ = offset;
    markup_quote_ = 0;
}

void StreamMerger::handleMarkupByte(std::uint8_t value, std::uint64_t offset) {
    markup_buffer_.push_back(static_cast<char>(value));

    if (markup_quote_ != 0) {
        if (value == static_cast<std::uint8_t>(markup_quote_)) {
            markup_quote_ = 0;
        }
        return;
    }
    if (value == '"' || value == '\'') {
        markup_quote_ = static_cast<char>(value);
        return;
    }

    if (markup_buffer_.size() >= 4 && markup_buffer_.compare(0, 4, "<!--") == 0) {
        beginComment(offset);
        return;
    }
    if (markup_buffer_.size() >= 9 &&
        markup_buffer_.compare(0, 9, "<![CDATA[") == 0) {
        beginCData(offset);
        return;
    }
    if (markup_buffer_.size() >= 2 && markup_buffer_.compare(0, 2, "<?") == 0) {
        beginProcessingInstruction(offset);
        return;
    }
    if (value == '>') parseCompleteTag(offset);
}

void StreamMerger::beginComment(std::uint64_t offset) {
    special_start_ = markup_start_;
    special_content_start_ = markup_start_ + 4;
    special_buffer_.clear();
    lex_state_ = LexState::Comment;
    (void)offset;
}

void StreamMerger::handleCommentByte(std::uint8_t value, std::uint64_t offset) {
    special_buffer_.push_back(static_cast<char>(value));
    if (special_buffer_.size() >= 3 &&
        special_buffer_.compare(special_buffer_.size() - 3, 3, "-->") == 0) {
        std::string content = special_buffer_.substr(0, special_buffer_.size() - 3);
        SourceSegment segment;
        segment.kind = "comment";
        segment.text = content;
        segment.range = {special_start_ + 4, offset - 2};
        segment.token_range = {special_start_, offset + 1};
        segment.pending_id = constructPendingId("comment", special_start_);
        if (description_) {
            description_->sources.push_back(std::move(segment));
            addUnique(description_->resolved_pending, segment.pending_id);
        }
        lex_state_ = LexState::Text;
        special_buffer_.clear();
    }
}

void StreamMerger::beginCData(std::uint64_t offset) {
    special_start_ = markup_start_;
    special_content_start_ = markup_start_ + 9;
    special_buffer_.clear();
    lookahead_buffer_.clear();
    lex_state_ = LexState::CData;
    (void)offset;
}

void StreamMerger::handleCDataByte(std::uint8_t value, std::uint64_t offset) {
    if (options_.recover_malformed && value == '<') {
        lex_state_ = LexState::CDataLookahead;
        lookahead_buffer_.assign(1, '<');
        lookahead_start_ = offset;
        return;
    }

    special_buffer_.push_back(static_cast<char>(value));
    if (special_buffer_.size() >= 3 &&
        special_buffer_.compare(special_buffer_.size() - 3, 3, "]]>") == 0) {
        special_buffer_.resize(special_buffer_.size() - 3);
        SourceSegment segment;
        segment.kind = "cdata";
        segment.text = special_buffer_;
        segment.range = {
            special_content_start_,
            special_content_start_ + special_buffer_.size()
        };
        segment.token_range = {special_start_, offset + 1};
        segment.pending_id = constructPendingId("cdata", special_start_);
        if (description_) {
            description_->sources.push_back(segment);
            addUnique(description_->resolved_pending, segment.pending_id);
        }
        lex_state_ = LexState::Text;
        special_buffer_.clear();
    }
}

void StreamMerger::handleCDataLookaheadByte(std::uint8_t value,
                                             std::uint64_t offset) {
    lookahead_buffer_.push_back(static_cast<char>(value));

    std::vector<std::string> boundaries;
    for (const std::string& name : options_.description_names) {
        boundaries.push_back("</" + name + ">");
    }
    for (const std::string& name : options_.record_names) {
        boundaries.push_back("</" + name + ">");
        boundaries.push_back("<" + name);
    }
    boundaries.push_back("<record");
    boundaries.push_back("</description>");
    boundaries.push_back("</record>");

    for (const std::string& boundary : boundaries) {
        if (lookahead_buffer_ == boundary) {
            recoverCDataBoundary(boundary, lookahead_start_, offset + 1);
            return;
        }
    }

    bool possible_prefix = false;
    for (const std::string& boundary : boundaries) {
        if (boundary.size() >= lookahead_buffer_.size() &&
            boundary.compare(0, lookahead_buffer_.size(), lookahead_buffer_) == 0) {
            possible_prefix = true;
            break;
        }
    }
    if (!possible_prefix) {
        special_buffer_ += lookahead_buffer_;
        lookahead_buffer_.clear();
        lex_state_ = LexState::CData;
    }
}

void StreamMerger::recoverCDataBoundary(const std::string& boundary,
                                        std::uint64_t start,
                                        std::uint64_t end) {
    if (description_) {
        SourceSegment segment;
        segment.kind = "cdata";
        segment.text = special_buffer_;
        segment.range = {
            special_content_start_,
            special_content_start_ + special_buffer_.size()
        };
        segment.token_range = {special_start_, start};
        segment.pending_id = constructPendingId("cdata", special_start_);
        description_->sources.push_back(segment);
        addUnique(description_->resolved_pending, segment.pending_id);

        emitRecordError(kStatusResend, kVerdictNeedResend,
                        "E_CDATA_UNCLOSED", "cdata_unclosed",
                        "CDATA section is missing its ]]> terminator",
                        ByteRange{special_start_, end});
        description_.reset();
    }

    if (boundary.rfind("<record", 0) == 0) {
        while (stack_.size() > 1) stack_.pop_back();
        record_.reset();
    }

    lex_state_ = LexState::Text;
    std::string replay = lookahead_buffer_;
    lookahead_buffer_.clear();
    processBytes(reinterpret_cast<const std::uint8_t*>(replay.data()),
                replay.size(), start);
    if (lex_state_ == LexState::Markup && markup_buffer_.empty()) {
        lex_state_ = LexState::Text;
    }
    (void)boundary;
}

void StreamMerger::beginProcessingInstruction(std::uint64_t offset) {
    special_start_ = markup_start_;
    special_content_start_ = markup_start_ + 2;
    special_buffer_.clear();
    lex_state_ = LexState::ProcessingInstruction;
    (void)offset;
}

void StreamMerger::handleProcessingInstructionByte(std::uint8_t value,
                                                   std::uint64_t offset) {
    special_buffer_.push_back(static_cast<char>(value));
    if (special_buffer_.size() >= 2 &&
        special_buffer_.compare(special_buffer_.size() - 2, 2, "?>") == 0) {
        std::string content = special_buffer_.substr(0, special_buffer_.size() - 2);
        SourceSegment segment;
        segment.kind = "processing_instruction";
        segment.text = content;
        segment.range = {special_content_start_, offset - 1};
        segment.token_range = {special_start_, offset + 1};
        segment.pending_id = constructPendingId("pi", special_start_);
        if (description_) {
            description_->sources.push_back(std::move(segment));
            addUnique(description_->resolved_pending, segment.pending_id);
        }
        lex_state_ = LexState::Text;
        special_buffer_.clear();
    }
}

void StreamMerger::parseAttributes(const std::string& tag,
                                   std::size_t name_end,
                                   std::vector<Attribute>& attributes,
                                   bool& self_closing) const {
    self_closing = tag.size() >= 2 && tag[tag.size() - 2] == '/';
    std::size_t i = name_end;
    const std::size_t limit = tag.size() - 1;

    while (i < limit) {
        while (i < limit && (tag[i] == ' ' || tag[i] == '\t' ||
                             tag[i] == '\n' || tag[i] == '\r')) {
            ++i;
        }
        if (i >= limit || tag[i] == '/' || tag[i] == '>') break;

        std::size_t name_begin = i;
        while (i < limit && isXmlNameByte(static_cast<unsigned char>(tag[i]))) {
            ++i;
        }
        std::string name = tag.substr(name_begin, i - name_begin);

        while (i < limit && (tag[i] == ' ' || tag[i] == '\t' ||
                             tag[i] == '\n' || tag[i] == '\r')) {
            ++i;
        }
        std::string raw_value;
        ByteRange value_range{0, 0};
        if (i < limit && tag[i] == '=') {
            ++i;
            while (i < limit && (tag[i] == ' ' || tag[i] == '\t')) ++i;
            if (i < limit && (tag[i] == '"' || tag[i] == '\'')) {
                char quote = tag[i++];
                std::size_t value_begin = i;
                while (i < limit && tag[i] != quote) ++i;
                raw_value = tag.substr(value_begin, i - value_begin);
                value_range = {markup_start_ + value_begin,
                               markup_start_ + std::min(i, limit)};
                if (i < limit) ++i;
            } else {
                std::size_t value_begin = i;
                while (i < limit && tag[i] != ' ' && tag[i] != '\t' &&
                       tag[i] != '/' && tag[i] != '>') {
                    ++i;
                }
                raw_value = tag.substr(value_begin, i - value_begin);
                value_range = {markup_start_ + value_begin,
                               markup_start_ + i};
            }
        }

        bool entity_ok = true;
        std::string entity_error;
        std::string value = decodeXmlText(raw_value, &entity_ok, &entity_error);
        Attribute attribute;
        attribute.name = name;
        attribute.value = value;
        attribute.range = {markup_start_ + name_begin,
                           markup_start_ + i};
        attributes.push_back(std::move(attribute));
        (void)value_range;
    }
}

void StreamMerger::parseCompleteTag(std::uint64_t end_offset) {
    const std::string tag = markup_buffer_;
    if (tag.size() < 2) {
        markup_buffer_.clear();
        lex_state_ = LexState::Text;
        return;
    }

    bool closing = tag[1] == '/';
    std::size_t name_begin = closing ? 2 : 1;
    std::size_t name_end = name_begin;
    while (name_end < tag.size() &&
           isXmlNameByte(static_cast<unsigned char>(tag[name_end]))) {
        ++name_end;
    }
    std::string name = tag.substr(name_begin, name_end - name_begin);

    if (closing) {
        handleEndTag(name, end_offset);
    } else {
        handleStartTag(tag, name, name_end, end_offset);
    }

    markup_buffer_.clear();
    markup_quote_ = 0;
    lex_state_ = LexState::Text;
}

void StreamMerger::handleStartTag(const std::string& tag,
                                  const std::string& name,
                                  std::size_t name_end,
                                  std::uint64_t end_offset) {
    std::vector<Attribute> attributes;
    bool self_closing = false;
    parseAttributes(tag, name_end, attributes, self_closing);

    Frame frame;
    frame.name = name;
    frame.start = markup_start_;
    frame.end = end_offset + 1;
    frame.attributes = std::move(attributes);
    frame.self_closing = self_closing;

    if (stack_.empty()) {
        frame.occurrence = 1;
        frame.path = "/" + name;
        frame.xpath = "/" + name + "[1]";
    } else {
        Frame& parent = stack_.back();
        int occurrence = ++parent.child_counts[name];
        frame.occurrence = occurrence;
        frame.path = framePath(parent, name, occurrence);
        frame.xpath = parent.xpath + "/" + name + "[" +
                      std::to_string(occurrence) + "]";
    }

    bool starts_record = isRecordName(name);
    bool starts_description = isDescriptionName(name);
    frame.is_record = starts_record;
    frame.is_description = starts_description;
    stack_.push_back(std::move(frame));
    Frame& pushed = stack_.back();

    if (starts_record) {
        ++records_started_;
        metrics_.records_started = records_started_;
        auto record = std::make_unique<ActiveRecord>();
        record->ordinal = records_started_;
        record->begin = markup_start_;
        for (const Attribute& attribute : pushed.attributes) {
            if (record->id.empty() && isIdAttribute(attribute.name)) {
                record->id = attribute.value;
            }
            if (record->observation_point.empty() &&
                isStationAttribute(attribute.name)) {
                record->observation_point = attribute.value;
            }
        }
        record_ = std::move(record);
    }

    if (starts_description) {
        auto description = std::make_unique<ActiveDescription>();
        description->start_begin = markup_start_;
        description->start_end = end_offset + 1;
        description->path = pushed.path;
        description->xpath = pushed.xpath;
        description_ = std::move(description);
    } else if (description_) {
        flushPlainSegment();
        SourceSegment segment;
        segment.kind = "inline_element";
        segment.path = pushed.xpath;
        segment.range = {markup_start_, end_offset + 1};
        segment.token_range = segment.range;
        segment.attributes = pushed.attributes;
        segment.pending_id = constructPendingId("tag", markup_start_);
        description_->sources.push_back(std::move(segment));
        pushed.source_index = static_cast<int>(description_->sources.size()) - 1;
        addUnique(description_->resolved_pending,
                  description_->sources.back().pending_id);
    }

    if (self_closing && starts_description && description_) {
        completeDescription(end_offset + 1);
        if (!stack_.empty() && stack_.back().is_description) stack_.pop_back();
    } else if (self_closing && starts_record && record_) {
        completeRecord(end_offset + 1);
        if (!stack_.empty() && stack_.back().is_record) stack_.pop_back();
    } else if (self_closing && !stack_.empty()) {
        stack_.pop_back();
    }
}

void StreamMerger::handleEndTag(const std::string& name,
                                std::uint64_t end_offset) {
    if (stack_.empty()) return;

    Frame& top = stack_.back();
    if (top.name == name) {
        if (top.source_index >= 0 && description_ &&
            top.source_index < static_cast<int>(description_->sources.size())) {
            SourceSegment& segment = description_->sources[top.source_index];
            segment.token_range = {top.start, end_offset + 1};
            segment.range = {top.end, markup_start_};
            segment.text = top.text_raw;
        }
        bool closes_description = top.is_description;
        bool closes_record = top.is_record;
        stack_.pop_back();
        if (closes_description) completeDescription(end_offset + 1);
        else if (closes_record) completeRecord(end_offset + 1);
        return;
    }

    auto ancestor = stack_.rend();
    std::size_t ancestor_index = static_cast<std::size_t>(-1);
    for (auto it = stack_.rbegin(); it != stack_.rend(); ++it) {
        if (it->name == name) {
            ancestor = it;
            ancestor_index = static_cast<std::size_t>(
                it.base() - stack_.begin() - 1);
            break;
        }
    }

    if (ancestor_index != static_cast<std::size_t>(-1)) {
        if (description_ && isRecordName(name)) {
            emitRecordError(kStatusResend, kVerdictNeedResend,
                            "E_DESCRIPTION_UNCLOSED", "description_unclosed",
                            "Description element closed before the record end tag",
                            ByteRange{description_->start_begin, end_offset + 1});
        } else if (record_ && !record_->result_emitted) {
            emitRecordError(kStatusReject, kVerdictRejected,
                            "E_END_TAG_MISMATCH", "end_tag_mismatch",
                            "Expected closing tag </" + top.name +
                                "> but found </" + name + ">",
                            ByteRange{markup_start_, end_offset + 1});
        }

        while (stack_.size() > ancestor_index) {
            Frame removed = std::move(stack_.back());
            stack_.pop_back();
            if (removed.is_description) description_.reset();
            if (removed.is_record) record_.reset();
        }
        return;
    }

    if (record_ && !record_->result_emitted) {
        emitRecordError(kStatusReject, kVerdictRejected,
                        "E_END_TAG_MISMATCH", "end_tag_mismatch",
                        "Closing tag </" + name + "> does not match open element </" +
                            top.name + ">",
                        ByteRange{markup_start_, end_offset + 1});
    }
    description_.reset();
}

void StreamMerger::addDiagnostic(RecordResult& result, const std::string& code,
                                 const std::string& category,
                                 const std::string& severity,
                                 const std::string& message,
                                 ByteRange range) const {
    Diagnostic diagnostic;
    diagnostic.code = code;
    diagnostic.category = category;
    diagnostic.severity = severity;
    diagnostic.message = message;
    diagnostic.range = range;
    diagnostic.path = result.path;
    result.diagnostics.push_back(std::move(diagnostic));
}

void StreamMerger::collectResolvedPending(RecordResult& result) const {
    if (!description_) return;
    for (const SourceSegment& source : description_->sources) {
        addUnique(result.resolved_pending_ids, source.pending_id);
    }
    auto issued = issued_pending_.find(record_ ? record_->ordinal : 0);
    if (issued != issued_pending_.end()) {
        for (const std::string& id : issued->second) {
            addUnique(result.resolved_pending_ids, id);
        }
    }
}

RecordResult StreamMerger::buildDescriptionResult(std::uint64_t close_end,
                                                   bool incomplete) {
    RecordResult result;
    result.ordinal = record_ ? record_->ordinal : records_started_;
    if (record_) {
        result.record_id = record_->id.empty() ? record_->id_text : record_->id;
        result.observation_point = record_->observation_point.empty()
                                       ? record_->station_text
                                       : record_->observation_point;
        result.record_range = {record_->begin, record_->end == 0 ? close_end : record_->end};
    }

    if (description_) {
        result.path = description_->path;
        result.xpath = description_->xpath;
        result.description_range = {description_->start_begin, close_end};
        result.content_range = {description_->start_end, close_end};
        result.sources = description_->sources;

        std::string merged;
        merged.reserve(description_->plain_raw.size() + 16);
        bool entity_valid = true;
        std::string entity_error;

        for (std::size_t i = 0; i < result.sources.size(); ++i) {
            SourceSegment& source = result.sources[i];
            if (source.path.empty()) source.path = result.xpath;
            result.source_sequence.push_back(source.kind);
            result.source_ranges.push_back(source.range);

            if (source.kind == "plain_text") {
                std::string normalized = options_.normalize_line_endings
                                             ? normalizeXmlLineEndings(source.text)
                                             : source.text;
                bool segment_valid = true;
                std::string segment_error;
                source.text = decodeXmlText(normalized, &segment_valid,
                                            &segment_error);
                if (!segment_valid) {
                    entity_valid = false;
                    entity_error = segment_error;
                }
                result.merge_source_sequence.push_back(source.kind);
                result.merge_source_ranges.push_back(source.range);
                merged += source.text;
            } else if (source.kind == "cdata") {
                source.text = options_.normalize_line_endings
                                  ? normalizeXmlLineEndings(source.text)
                                  : source.text;
                result.merge_source_sequence.push_back(source.kind);
                result.merge_source_ranges.push_back(source.range);
                merged += source.text;
            } else if (source.kind == "inline_element") {
                std::string normalized = options_.normalize_line_endings
                                             ? normalizeXmlLineEndings(source.text)
                                             : source.text;
                bool segment_valid = true;
                std::string segment_error;
                source.text = decodeXmlText(normalized, &segment_valid,
                                            &segment_error);
                if (!segment_valid) {
                    entity_valid = false;
                    entity_error = segment_error;
                }
                result.merge_source_sequence.push_back(source.kind);
                result.merge_source_ranges.push_back(source.range);
                merged += source.text;
            }
        }

        result.merged_text = std::move(merged);
        result.empty_description = result.merged_text.empty();
        collectResolvedPending(result);

        if (!entity_valid) {
            result.status = kStatusReject;
            result.verdict = kVerdictRejected;
            result.reason_code = "E_XML_ENTITY_INVALID";
            result.reason_category = "xml_entity_invalid";
            addDiagnostic(result, result.reason_code, result.reason_category,
                          "error", entity_error, result.description_range);
        }

        std::size_t illegal_offset = 0;
        char32_t illegal_codepoint = 0;
        if (containsIllegalXmlCharacter(result.merged_text, &illegal_offset,
                                        &illegal_codepoint)) {
            result.status = kStatusReject;
            result.verdict = kVerdictRejected;
            result.reason_code = "E_ILLEGAL_XML_CHARACTER";
            result.reason_category = "illegal_xml_character";
            std::ostringstream message;
            message << "Illegal XML character U+" << std::hex
                    << static_cast<std::uint32_t>(illegal_codepoint)
                    << " at merged byte offset " << std::dec << illegal_offset;
            addDiagnostic(result, result.reason_code, result.reason_category,
                          "error", message.str(), result.content_range);
        }

        for (const std::string& marker : options_.pending_markers) {
            std::size_t marker_offset = result.merged_text.find(marker);
            if (marker_offset != std::string::npos) {
                if (result.status.empty()) {
                    result.status = kStatusResend;
                    result.verdict = kVerdictNeedResend;
                    result.reason_code = "E_DESCRIPTION_PENDING_MARKER";
                    result.reason_category = "description_not_finalizable";
                }
                addDiagnostic(result, "E_DESCRIPTION_PENDING_MARKER",
                              "description_not_finalizable", "warning",
                              "Description contains non-finalizable marker: " +
                                  marker + " at byte offset " +
                                  std::to_string(marker_offset),
                              result.content_range);
                break;
            }
        }
    }

    if (record_ && result.record_id.empty()) {
        result.status = kStatusReject;
        result.verdict = kVerdictRejected;
        result.reason_code = "E_RECORD_ID_MISSING";
        result.reason_category = "record_id_missing";
        addDiagnostic(result, result.reason_code, result.reason_category,
                      "error", "Record has no identifier", result.record_range);
    }

    if (result.status.empty() && !incomplete) {
        result.status = kStatusReady;
        result.verdict = kVerdictFinalizable;
    }
    return result;
}

void StreamMerger::emitResult(RecordResult result) {
    if (result.status == kStatusReady) ++metrics_.ready;
    else if (result.status == kStatusResend) ++metrics_.resend;
    else if (result.status == kStatusReject) ++metrics_.reject;
    else if (result.status == kStatusIncomplete) ++metrics_.incomplete;
    ++metrics_.results;
    metrics_.finalize_latencies_ns.push_back(result.finalize_ns);
    if (sink_) sink_(result);
}

void StreamMerger::completeDescription(std::uint64_t end_offset) {
    if (!description_) return;
    auto start_time = std::chrono::steady_clock::now();
    RecordResult result = buildDescriptionResult(end_offset, false);
    auto end_time = std::chrono::steady_clock::now();
    result.finalize_ns = static_cast<std::uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(end_time - start_time)
            .count());
    emitResult(std::move(result));
    if (record_) record_->result_emitted = true;
    description_.reset();
}

void StreamMerger::completeRecord(std::uint64_t end_offset) {
    if (!record_) return;
    record_->end = end_offset;
    if (!record_->result_emitted) {
        auto start_time = std::chrono::steady_clock::now();
        RecordResult result;
        result.ordinal = record_->ordinal;
        result.record_id = record_->id.empty() ? record_->id_text : record_->id;
        result.observation_point = record_->observation_point.empty()
                                       ? record_->station_text
                                       : record_->observation_point;
        result.record_range = {record_->begin, end_offset};
        result.status = kStatusResend;
        result.verdict = kVerdictNeedResend;
        result.reason_code = "E_DESCRIPTION_MISSING";
        result.reason_category = "description_missing";
        addDiagnostic(result, result.reason_code, result.reason_category,
                      "error", "Record has no description element",
                      result.record_range);
        auto end_time = std::chrono::steady_clock::now();
        result.finalize_ns = static_cast<std::uint64_t>(
            std::chrono::duration_cast<std::chrono::nanoseconds>(end_time - start_time)
                .count());
        emitResult(std::move(result));
    }
    record_.reset();
}

void StreamMerger::emitRecordError(const std::string& status,
                                   const std::string& verdict,
                                   const std::string& code,
                                   const std::string& category,
                                   const std::string& message,
                                   ByteRange range,
                                   bool tail_truncated) {
    auto start_time = std::chrono::steady_clock::now();
    RecordResult result = buildDescriptionResult(range.end, true);
    result.status = status;
    result.verdict = verdict;
    result.reason_code = code;
    result.reason_category = category;
    result.tail_truncated = tail_truncated;
    addDiagnostic(result, code, category,
                  status == kStatusReject ? "error" : "warning",
                  message, range);
    auto end_time = std::chrono::steady_clock::now();
    result.finalize_ns = static_cast<std::uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(end_time - start_time)
            .count());
    emitResult(std::move(result));
    if (record_) {
        record_->result_emitted = true;
        record_->failed = status == kStatusReject;
    }
}

void StreamMerger::emitTailResult() {
    if (description_) {
        flushPlainSegment();
        if (lex_state_ == LexState::CData && !special_buffer_.empty()) {
            SourceSegment partial_cdata;
            partial_cdata.kind = "cdata";
            partial_cdata.text = special_buffer_;
            partial_cdata.range = {
                special_content_start_,
                special_content_start_ + special_buffer_.size()
            };
            partial_cdata.token_range = {special_start_, total_bytes_};
            partial_cdata.pending_id =
                constructPendingId("cdata", special_start_);
            description_->sources.push_back(std::move(partial_cdata));
        }
        std::string code = "E_DESCRIPTION_UNCLOSED";
        std::string category = "description_unclosed";
        if (lex_state_ == LexState::CData ||
            lex_state_ == LexState::CDataLookahead) {
            code = "E_CDATA_UNCLOSED";
            category = "cdata_unclosed";
        } else if (lex_state_ == LexState::Comment) {
            code = "E_COMMENT_UNCLOSED";
            category = "comment_unclosed";
        } else if (lex_state_ == LexState::Markup) {
            code = "E_TAG_UNCLOSED";
            category = "tag_unclosed";
        }
        emitRecordError(kStatusIncomplete, kVerdictUnconverged, code, category,
                        "Stream ended before the record description converged",
                        ByteRange{description_->start_begin, total_bytes_}, true);
        description_.reset();
        if (record_) record_.reset();
        return;
    }

    if (record_) {
        auto start_time = std::chrono::steady_clock::now();
        RecordResult result;
        result.ordinal = record_->ordinal;
        result.record_id = record_->id.empty() ? record_->id_text : record_->id;
        result.observation_point = record_->observation_point.empty()
                                       ? record_->station_text
                                       : record_->observation_point;
        result.record_range = {record_->begin, total_bytes_};
        result.status = kStatusIncomplete;
        result.verdict = kVerdictUnconverged;
        result.reason_code = "E_RECORD_UNCLOSED";
        result.reason_category = "record_unclosed";
        result.tail_truncated = true;
        addDiagnostic(result, result.reason_code, result.reason_category,
                      "error", "Final record is truncated at end of stream",
                      result.record_range);
        auto end_time = std::chrono::steady_clock::now();
        result.finalize_ns = static_cast<std::uint64_t>(
            std::chrono::duration_cast<std::chrono::nanoseconds>(end_time - start_time)
                .count());
        emitResult(std::move(result));
        record_.reset();
    }
}

void StreamMerger::finish() {
    if (finished_) return;
    finished_ = true;
    emitTailResult();
}

std::vector<PendingFragment> StreamMerger::buildPendingFragments() const {
    std::vector<PendingFragment> pending;
    std::string record_id = record_ ? record_->id : std::string();
    std::string path = description_ ? description_->xpath
                                    : (stack_.empty() ? std::string()
                                                      : stack_.back().xpath);

    auto append_fragment = [&](std::string id, std::string kind, ByteRange range,
                               std::string hex, std::string detail) {
        PendingFragment fragment;
        fragment.id = std::move(id);
        fragment.kind = std::move(kind);
        fragment.range = range;
        fragment.record_id = record_id;
        fragment.path = path;
        fragment.hex_prefix = std::move(hex);
        fragment.detail = std::move(detail);
        pending.push_back(std::move(fragment));
    };

    auto is_prefix_of = [](const std::string& buffer, std::string_view marker) {
        return buffer.size() <= marker.size() &&
               marker.compare(0, buffer.size(), buffer) == 0;
    };

    if (lex_state_ == LexState::Markup && !markup_buffer_.empty()) {
        std::string id;
        std::string kind;
        if (is_prefix_of(markup_buffer_, "<!--")) {
            id = constructPendingId("comment", markup_start_);
            kind = "comment_open_marker";
        } else if (is_prefix_of(markup_buffer_, "<![CDATA[")) {
            id = constructPendingId("cdata", markup_start_);
            kind = "cdata_open_marker";
        } else if (markup_buffer_.size() >= 2 && is_prefix_of(markup_buffer_, "<?") ) {
            id = constructPendingId("pi", markup_start_);
            kind = "processing_instruction_marker";
        } else if (markup_buffer_.rfind("</", 0) == 0) {
            id = constructPendingId("tag", markup_start_);
            kind = "end_tag_fragment";
        } else {
            id = constructPendingId("tag", markup_start_);
            kind = "start_tag_fragment";
        }
        append_fragment(id, kind,
                        {markup_start_, markup_start_ + markup_buffer_.size()},
                        hexEncode(markup_buffer_), std::string());
    }

    if (lex_state_ == LexState::Comment) {
        append_fragment(constructPendingId("comment", special_start_),
                        "comment_fragment",
                        {special_start_,
                         special_content_start_ + special_buffer_.size()},
                        hexEncode(special_buffer_), std::string());
    }

    if (lex_state_ == LexState::CData) {
        append_fragment(constructPendingId("cdata", special_start_),
                        "cdata_fragment",
                        {special_start_,
                         special_content_start_ + special_buffer_.size()},
                        hexEncode(special_buffer_), std::string());
        std::size_t utf8_start = incompleteUtf8TailStart(special_buffer_);
        if (utf8_start != std::string_view::npos) {
            std::string tail = special_buffer_.substr(utf8_start);
            append_fragment(
                utf8FragmentId(special_content_start_ + utf8_start),
                "utf8_boundary",
                {special_content_start_ + utf8_start,
                 special_content_start_ + special_buffer_.size()},
                hexEncode(tail), std::string());
        }
    }

    if (lex_state_ == LexState::CDataLookahead) {
        append_fragment(constructPendingId("cdata", special_start_),
                        "cdata_recovery_lookahead",
                        {special_start_,
                         lookahead_start_ + lookahead_buffer_.size()},
                        hexEncode(lookahead_buffer_), std::string());
    }

    if (lex_state_ == LexState::ProcessingInstruction) {
        append_fragment(constructPendingId("pi", special_start_),
                        "processing_instruction_fragment",
                        {special_start_,
                         special_content_start_ + special_buffer_.size()},
                        hexEncode(special_buffer_), std::string());
    }

    if (lex_state_ == LexState::Text && description_ &&
        description_->plain_active) {
        std::size_t utf8_start = incompleteUtf8TailStart(description_->plain_raw);
        if (utf8_start != std::string_view::npos) {
            std::string tail = description_->plain_raw.substr(utf8_start);
            append_fragment(
                utf8FragmentId(description_->plain_begin + utf8_start),
                "utf8_boundary",
                {description_->plain_begin + utf8_start,
                 description_->plain_begin + description_->plain_raw.size()},
                hexEncode(tail), std::string());
        }
    }

    std::sort(pending.begin(), pending.end(),
              [](const PendingFragment& a, const PendingFragment& b) {
                  return a.range.begin < b.range.begin;
              });
    return pending;
}

void StreamMerger::rememberPending(const std::vector<PendingFragment>& fragments) {
    std::uint64_t ordinal = record_ ? record_->ordinal : 0;
    for (const PendingFragment& fragment : fragments) {
        issued_pending_ids_.insert(fragment.id);
        issued_pending_[ordinal].push_back(fragment.id);
    }
}

std::vector<PendingFragment> StreamMerger::pendingFragments() {
    std::vector<PendingFragment> fragments = buildPendingFragments();
    rememberPending(fragments);
    return fragments;
}

} // namespace brm
