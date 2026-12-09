#include "gsb/gsb.hpp"

#include <algorithm>
#include <array>
#include <charconv>
#include <cctype>
#include <unordered_map>
#include <utility>

#if defined(__linux__)
#include <sys/resource.h>
#endif

namespace gsb {
namespace {

struct Attribute {
    std::string key;
    std::string value;
};

struct ParsedTag {
    std::string name;
    std::vector<Attribute> attrs;
    bool closing{};
    bool self_closing{};
    bool malformed{};
};

std::string_view trim_view(std::string_view value) {
    while (!value.empty() && std::isspace(static_cast<unsigned char>(value.front())) != 0) {
        value.remove_prefix(1);
    }
    while (!value.empty() && std::isspace(static_cast<unsigned char>(value.back())) != 0) {
        value.remove_suffix(1);
    }
    return value;
}

std::size_t find_tag_end(std::string_view bytes, std::size_t offset) {
    char quote = '\0';
    for (std::size_t i = offset; i < bytes.size(); ++i) {
        const char ch = bytes[i];
        if (quote != '\0') {
            if (ch == quote) {
                quote = '\0';
            }
            continue;
        }
        if (ch == '"' || ch == '\'') {
            quote = ch;
        } else if (ch == '>') {
            return i;
        }
    }
    return std::string_view::npos;
}

ParsedTag parse_tag(std::string_view raw) {
    ParsedTag result;
    if (raw.size() < 3 || raw.front() != '<' || raw.back() != '>') {
        result.malformed = true;
        return result;
    }

    std::string_view body = std::string_view(raw).substr(1, raw.size() - 2);
    body = trim_view(body);
    if (body.empty()) {
        result.malformed = true;
        return result;
    }

    if (body.front() == '/') {
        result.closing = true;
        body.remove_prefix(1);
        result.name = std::string(trim_view(body));
        if (result.name.empty()) {
            result.malformed = true;
        }
        return result;
    }

    if (body.back() == '/') {
        result.self_closing = true;
        body.remove_suffix(1);
        body = trim_view(body);
    }

    std::size_t pos = 0;
    while (pos < body.size() && std::isspace(static_cast<unsigned char>(body[pos])) == 0 &&
           body[pos] != '/') {
        ++pos;
    }
    result.name = std::string(body.substr(0, pos));
    if (result.name.empty()) {
        result.malformed = true;
        return result;
    }

    while (pos < body.size()) {
        while (pos < body.size() && std::isspace(static_cast<unsigned char>(body[pos])) != 0) {
            ++pos;
        }
        if (pos >= body.size()) {
            break;
        }

        const std::size_t key_start = pos;
        while (pos < body.size() && std::isspace(static_cast<unsigned char>(body[pos])) == 0 &&
               body[pos] != '=') {
            ++pos;
        }
        Attribute attr;
        attr.key = std::string(body.substr(key_start, pos - key_start));
        while (pos < body.size() && std::isspace(static_cast<unsigned char>(body[pos])) != 0) {
            ++pos;
        }
        if (pos < body.size() && body[pos] == '=') {
            ++pos;
            while (pos < body.size() && std::isspace(static_cast<unsigned char>(body[pos])) != 0) {
                ++pos;
            }
            if (pos < body.size() && (body[pos] == '"' || body[pos] == '\'')) {
                const char quote = body[pos++];
                const std::size_t value_start = pos;
                while (pos < body.size() && body[pos] != quote) {
                    ++pos;
                }
                attr.value = std::string(body.substr(value_start, pos - value_start));
                if (pos < body.size()) {
                    ++pos;
                } else {
                    result.malformed = true;
                }
            } else {
                const std::size_t value_start = pos;
                while (pos < body.size() && std::isspace(static_cast<unsigned char>(body[pos])) == 0) {
                    ++pos;
                }
                attr.value = std::string(body.substr(value_start, pos - value_start));
            }
        }
        if (!attr.key.empty()) {
            result.attrs.push_back(std::move(attr));
        }
    }
    return result;
}

std::string attr_value(const ParsedTag& tag, std::string_view key, std::string_view fallback = {}) {
    for (const auto& attr : tag.attrs) {
        if (attr.key == key) {
            return attr.value;
        }
    }
    return std::string(fallback);
}

bool attr_present(const ParsedTag& tag, std::string_view key) {
    return std::find_if(tag.attrs.begin(), tag.attrs.end(), [&](const Attribute& attr) {
               return attr.key == key;
           }) != tag.attrs.end();
}

bool metadata_field(std::string_view name) {
    return name == "interface" || name == "generation" || name == "seq" || name == "reset";
}

std::uint64_t parse_u64(std::string_view text, std::uint64_t fallback) {
    std::uint64_t result = 0;
    const auto parsed = std::from_chars(text.data(), text.data() + text.size(), result);
    if (parsed.ec != std::errc{} || parsed.ptr != text.data() + text.size()) {
        return fallback;
    }
    return result;
}

std::string_view partial_attr_value(std::string_view tag_prefix, std::string_view key,
                                    std::size_t& relative_start) {
    std::string needle;
    needle.reserve(key.size() + 3);
    needle.push_back(' ');
    needle.append(key);
    needle.append("=\"");

    std::size_t pos = tag_prefix.find(needle);
    if (pos == std::string_view::npos) {
        needle.assign(key);
        needle.append("=\"");
        pos = tag_prefix.find(needle);
        if (pos == std::string_view::npos) {
            relative_start = 0;
            return {};
        }
        relative_start = pos + needle.size();
    } else {
        relative_start = pos + needle.size();
    }

    const std::size_t end = tag_prefix.find('"', relative_start);
    if (end == std::string_view::npos) {
        return tag_prefix.substr(relative_start);
    }
    return tag_prefix.substr(relative_start, end - relative_start);
}

}  // namespace

struct StreamParser::Impl {
    enum class State {
        idle,
        in_doc,
        in_sensor,
        in_field,
    };

    struct ActiveSensor {
        std::string interface_id;
        std::string generation;
        std::uint32_t occurrence{};
        std::size_t decision_index{};
    };

    struct ActiveDocument {
        std::uint64_t start{};
        std::uint64_t seq{};
        std::string buoy;
        std::string station;
        std::string document_id;
        std::vector<SensorEvent> decisions;
        std::vector<ValueEvent> values;
        std::unordered_map<std::string, std::uint32_t> occurrence;
        std::vector<std::string> ordered_interfaces;
    };

    Impl(std::string source_name, Sink& output)
        : source(std::move(source_name)), sink(output) {}

    std::string source;
    Sink& sink;
    std::string buffer;
    std::size_t cursor{};
    std::uint64_t buffer_base{};
    std::uint64_t received{};
    SourceCounters stats;
    State state{State::idle};
    ActiveDocument doc;
    ActiveSensor sensor;
    bool sensor_open{};
    bool field_open{};
    std::string field_name;
    std::uint64_t field_start{};
    bool have_previous{};
    std::uint64_t previous_end{};
    std::unordered_map<std::string, std::string> generations;

    std::uint64_t absolute(std::size_t relative) const {
        return buffer_base + static_cast<std::uint64_t>(relative);
    }

    void diagnostic(std::uint64_t offset, std::string kind, std::string detail) {
        DiagnosticEvent event;
        event.source = source;
        event.offset = offset;
        event.kind = std::move(kind);
        event.detail = std::move(detail);
        sink.on_diagnostic(event);
    }

    void begin_document(std::uint64_t start, const ParsedTag& tag) {
        const std::uint64_t fallback_seq = stats.started_docs + 1;
        doc = {};
        doc.start = start;
        doc.seq = parse_u64(attr_value(tag, "seq"), fallback_seq);
        doc.buoy = attr_value(tag, "buoy", source);
        doc.station = attr_value(tag, "station");
        doc.document_id = attr_value(tag, "doc");
        if (doc.document_id.empty()) {
            doc.document_id = source + "-D" + std::to_string(doc.seq);
        }
        ++stats.started_docs;
    }

    void emit_document(std::uint64_t end, std::string linkage, std::uint64_t gap_bytes) {
        if (sensor_open) {
            close_sensor();
            diagnostic(end, "implicit-sensor-close", sensor.interface_id);
        }
        if (field_open) {
            field_open = false;
            diagnostic(end, "unterminated-field", field_name);
        }

        DocumentEvent document;
        document.source = source;
        document.doc_seq = doc.seq;
        document.start = doc.start;
        document.end = end;
        document.linkage = std::move(linkage);
        document.gap_bytes = gap_bytes;
        document.buoy = doc.buoy;
        document.station = doc.station;
        document.document_id = doc.document_id;
        sink.on_document(document);

        for (auto& decision : doc.decisions) {
            decision.start = doc.start;
            decision.end = end;
            sink.on_sensor(decision);
        }
        if (doc.decisions.empty()) {
            SensorEvent boundary;
            boundary.source = source;
            boundary.doc_seq = doc.seq;
            boundary.start = doc.start;
            boundary.end = end;
            boundary.document_id = doc.document_id;
            boundary.decision = Decision::Boundary;
            boundary.reason = document.linkage == "adjacent" ? "adjacent-root-tag"
                                                             : "inter-document-gap";
            sink.on_sensor(boundary);
        }
        for (auto& value : doc.values) {
            sink.on_value(value);
        }

        previous_end = end;
        have_previous = true;
        ++stats.completed_docs;
        state = State::idle;
        sensor_open = false;
        field_open = false;
    }

    std::pair<std::string, std::uint64_t> linkage_for(std::uint64_t start) const {
        if (!have_previous) {
            return {"first", 0};
        }
        if (start == previous_end) {
            return {"adjacent", 0};
        }
        if (start > previous_end) {
            return {"separated", start - previous_end};
        }
        return {"overlap", 0};
    }

    Decision decide_generation(const std::string& interface_id, const std::string& generation,
                               bool explicit_reset, std::string& reason) {
        const auto found = generations.find(interface_id);
        if (found == generations.end()) {
            generations[interface_id] = generation;
            reason = "first-interface-observation";
            return Decision::First;
        }
        if (explicit_reset) {
            found->second = generation;
            reason = "explicit-reset-marker";
            return Decision::Reset;
        }
        if (found->second != generation) {
            found->second = generation;
            reason = "generation-changed";
            return Decision::Reset;
        }
        reason = "same-generation";
        return Decision::Continuation;
    }

    void add_value(const std::string& interface_id, std::uint32_t occurrence, std::string field,
                   std::string value) {
        ValueEvent event;
        event.source = source;
        event.doc_seq = doc.seq;
        event.occurrence = occurrence;
        event.interface_id = interface_id;
        event.field = std::move(field);
        event.value = std::move(value);
        if (is_valid_number(event.value)) {
            event.status = "valid";
            ++stats.values_completed;
        } else {
            event.status = "invalid";
            ++stats.numeric_errors;
        }
        doc.values.push_back(std::move(event));
    }

    bool start_sensor(const ParsedTag& tag) {
        if (sensor_open) {
            close_sensor();
            diagnostic(absolute(cursor), "implicit-sensor-close", sensor.interface_id);
        }

        const std::string interface_id = attr_value(tag, "interface");
        if (interface_id.empty()) {
            ++stats.malformed_tags;
            diagnostic(absolute(cursor), "sensor-without-interface", source);
            return false;
        }
        const std::string generation = attr_value(tag, "generation", "0");
        const bool reset = attr_present(tag, "reset");
        std::string reason;
        const Decision decision = decide_generation(interface_id, generation, reset, reason);

        std::uint32_t occurrence =
            static_cast<std::uint32_t>(doc.decisions.size() + 1);
        doc.occurrence[interface_id] = occurrence;
        if (std::find(doc.ordered_interfaces.begin(), doc.ordered_interfaces.end(), interface_id) ==
            doc.ordered_interfaces.end()) {
            doc.ordered_interfaces.push_back(interface_id);
        }

        SensorEvent event;
        event.source = source;
        event.doc_seq = doc.seq;
        event.start = doc.start;
        event.document_id = doc.document_id;
        event.occurrence = occurrence;
        event.interface_id = interface_id;
        event.generation = generation;
        event.decision = decision;
        event.reason = reason;
        doc.decisions.push_back(std::move(event));
        ++stats.sensor_decisions;

        sensor = {};
        sensor.interface_id = interface_id;
        sensor.generation = generation;
        sensor.occurrence = occurrence;

        for (const auto& attr : tag.attrs) {
            if (!metadata_field(attr.key)) {
                add_value(interface_id, occurrence, attr.key, attr.value);
            }
        }

        if (!tag.self_closing) {
            sensor_open = true;
        }
        return true;
    }

    void close_sensor() {
        if (!sensor_open) {
            return;
        }
        sensor_open = false;
    }

    bool begin_field(const ParsedTag& tag) {
        if (!sensor_open) {
            ++stats.malformed_tags;
            diagnostic(absolute(cursor), "field-outside-sensor", tag.name);
            return false;
        }
        if (tag.self_closing) {
            add_value(sensor.interface_id, sensor.occurrence, tag.name, "");
            return true;
        }
        field_open = true;
        field_name = tag.name;
        field_start = absolute(cursor);
        state = State::in_field;
        return true;
    }

    void finish_field(std::string value) {
        add_value(sensor.interface_id, sensor.occurrence, field_name, std::move(value));
        field_open = false;
        field_name.clear();
        state = State::in_sensor;
    }

    void handle_close_tag(const ParsedTag& tag, std::uint64_t end_absolute) {
        if (tag.name == "obsdoc") {
            if (!sensor_open) {
                if (field_open) {
                    field_open = false;
                }
                const auto linkage = linkage_for(doc.start);
                emit_document(end_absolute, linkage.first, linkage.second);
                return;
            }
            close_sensor();
            const auto linkage = linkage_for(doc.start);
            emit_document(end_absolute, linkage.first, linkage.second);
            return;
        }
        if (tag.name == "sensor") {
            if (sensor_open) {
                close_sensor();
                if (state == State::in_field) {
                    state = State::in_sensor;
                }
                state = State::in_doc;
            } else {
                ++stats.unmatched_close_tags;
                diagnostic(end_absolute, "unmatched-sensor-close", source);
            }
            return;
        }
        if (state == State::in_field && tag.name == field_name) {
            field_open = false;
        }
    }

    void process() {
        for (;;) {
            if (state == State::in_field) {
                std::string close_tag = "</";
                close_tag.append(field_name);
                close_tag.push_back('>');
                const std::size_t close = buffer.find(close_tag, cursor);
                if (close == std::string::npos) {
                    return;
                }
                const std::string value =
                    buffer.substr(cursor, close - cursor);
                cursor = close + close_tag.size();
                finish_field(value);
                continue;
            }

            const std::size_t open = buffer.find('<', cursor);
            if (open == std::string::npos) {
                if (state == State::idle) {
                    cursor = buffer.size();
                } else {
                    cursor = buffer.size();
                }
                return;
            }
            cursor = open;

            if (state == State::idle) {
                static constexpr std::string_view marker = "<obsdoc";
                if (buffer.size() < open + marker.size() &&
                    marker.substr(0, buffer.size() - open) ==
                        std::string_view(buffer).substr(open)) {
                    return;
                }
                if (std::string_view(buffer).substr(open, marker.size()) != marker) {
                    cursor = open + 1;
                    continue;
                }
            }

            const std::size_t close = find_tag_end(buffer, open);
            if (close == std::string::npos) {
                return;
            }
            ParsedTag tag = parse_tag(std::string_view(buffer).substr(open, close - open + 1));
            const std::uint64_t tag_start_absolute = absolute(open);
            const std::uint64_t tag_end_absolute = absolute(close + 1);
            cursor = close + 1;

            if (tag.malformed) {
                ++stats.malformed_tags;
                diagnostic(tag_start_absolute, "malformed-tag", tag.name);
                continue;
            }

            if (state == State::idle) {
                if (tag.closing) {
                    ++stats.unmatched_close_tags;
                    diagnostic(tag_start_absolute, "unmatched-close-tag", tag.name);
                    continue;
                }
                if (tag.name != "obsdoc") {
                    diagnostic(tag_start_absolute, "unexpected-root", tag.name);
                    continue;
                }
                begin_document(tag_start_absolute, tag);
                if (tag.self_closing) {
                    const auto linkage = linkage_for(doc.start);
                    emit_document(tag_end_absolute, linkage.first, linkage.second);
                } else {
                    state = State::in_doc;
                }
                continue;
            }

            if (tag.closing) {
                handle_close_tag(tag, tag_end_absolute);
                continue;
            }

            if (state == State::in_doc) {
                if (tag.name == "sensor") {
                    start_sensor(tag);
                    if (!tag.self_closing) {
                        state = State::in_sensor;
                    }
                } else {
                    diagnostic(tag_start_absolute, "unexpected-document-tag", tag.name);
                }
                continue;
            }

            if (state == State::in_sensor) {
                if (tag.name == "sensor") {
                    close_sensor();
                    start_sensor(tag);
                    state = tag.self_closing ? State::in_doc : State::in_sensor;
                } else {
                    begin_field(tag);
                }
                continue;
            }
        }
    }

    void compact() {
        if (cursor == 0) {
            return;
        }
        buffer.erase(0, cursor);
        buffer_base += static_cast<std::uint64_t>(cursor);
        cursor = 0;
    }

    void feed(std::string_view bytes) {
        received += static_cast<std::uint64_t>(bytes.size());
        if (bytes.empty()) {
            return;
        }
        if (buffer.empty()) {
            buffer_base = received - static_cast<std::uint64_t>(bytes.size());
        }
        buffer.append(bytes.data(), bytes.size());
        process();
        compact();
    }

    void append_pending_field(std::vector<PendingFieldEvent>& fields, std::string interface_id,
                              std::string field, std::string tail, std::uint64_t start,
                              std::uint64_t end) {
        PendingFieldEvent event;
        event.interface_id = std::move(interface_id);
        event.field = std::move(field);
        event.tail = std::move(tail);
        event.start = start;
        event.end = end;
        fields.push_back(std::move(event));
    }

    bool extract_partial_attr_field(std::string_view prefix, std::string& interface_id,
                                    std::string& field, std::string& tail,
                                    std::uint64_t& start) {
        const std::size_t quote_count =
            static_cast<std::size_t>(std::count(prefix.begin(), prefix.end(), '"'));
        if (quote_count == 0 || quote_count % 2 == 0) {
            return false;
        }
        const std::size_t last_quote = prefix.rfind('"');
        if (prefix.find('=', last_quote + 1) != std::string_view::npos) {
            return false;
        }

        std::size_t key_end = last_quote;
        while (key_end > 0 && std::isspace(static_cast<unsigned char>(prefix[key_end - 1])) != 0) {
            --key_end;
        }
        if (key_end > 0 && prefix[key_end - 1] == '=') {
            --key_end;
            while (key_end > 0 &&
                   std::isspace(static_cast<unsigned char>(prefix[key_end - 1])) != 0) {
                --key_end;
            }
        }
        std::size_t key_start = key_end;
        while (key_start > 0 && (std::isalnum(static_cast<unsigned char>(prefix[key_start - 1])) != 0 ||
                                 prefix[key_start - 1] == '-' || prefix[key_start - 1] == '_')) {
            --key_start;
        }
        if (key_start == key_end) {
            return false;
        }
        field = std::string(prefix.substr(key_start, key_end - key_start));
        if (metadata_field(field)) {
            return false;
        }
        tail = std::string(prefix.substr(last_quote + 1));
        start = absolute(cursor) + static_cast<std::uint64_t>(last_quote + 1);

        std::size_t interface_start = 0;
        const std::string_view interface_value =
            partial_attr_value(prefix, "interface", interface_start);
        if (!interface_value.empty()) {
            interface_id = std::string(interface_value);
        } else if (sensor_open) {
            interface_id = sensor.interface_id;
        }
        return true;
    }

    void snapshot() {
        if (state == State::idle || (doc.start == 0 && doc.document_id.empty())) {
            return;
        }
        PendingEvent event;
        event.source = source;
        event.doc_seq = doc.seq;
        event.document_id = doc.document_id;
        event.start = doc.start;
        event.received_end = received;
        event.interfaces = doc.ordered_interfaces;
        event.completed = stats.completed_docs;
        event.started = stats.started_docs;
        event.invariant_ok = stats.started_docs == stats.completed_docs + 1 &&
                             doc.start >= previous_end;

        if (field_open) {
            const std::string tail =
                buffer.substr(cursor, buffer.size() - cursor);
            append_pending_field(event.fields, sensor.interface_id, field_name, tail,
                                 field_start, received);
        } else if (state == State::in_doc || state == State::in_sensor) {
            const std::size_t open = buffer.rfind('<', cursor);
            if (open != std::string::npos && find_tag_end(buffer, open) == std::string::npos) {
                std::string interface_id;
                std::string pending_field;
                std::string tail;
                std::uint64_t start = 0;
                if (extract_partial_attr_field(std::string_view(buffer).substr(open),
                                               interface_id, pending_field, tail, start)) {
                    if (!interface_id.empty() &&
                        std::find(event.interfaces.begin(), event.interfaces.end(),
                                  interface_id) == event.interfaces.end()) {
                        event.interfaces.push_back(interface_id);
                    }
                    append_pending_field(event.fields, std::move(interface_id),
                                         std::move(pending_field), std::move(tail), start,
                                         received);
                }
            }
        }

        if (!event.invariant_ok) {
            ++stats.pending_invariant_failures;
        }
        stats.pending_fields += event.fields.size();
        sink.on_pending(event);
    }

    void finish() {
        if (state != State::idle) {
            snapshot();
        }
    }
};

StreamParser::StreamParser(std::string source, Sink& sink)
    : impl_(std::make_unique<Impl>(std::move(source), sink)) {}

StreamParser::StreamParser(StreamParser&&) noexcept = default;
StreamParser& StreamParser::operator=(StreamParser&&) noexcept = default;
StreamParser::~StreamParser() = default;

void StreamParser::feed(std::string_view bytes) {
    impl_->feed(bytes);
}

void StreamParser::feed_byte(char byte) {
    impl_->feed(std::string_view(&byte, 1));
}

void StreamParser::snapshot() {
    impl_->snapshot();
}

void StreamParser::finish() {
    impl_->finish();
}

const std::string& StreamParser::source() const {
    return impl_->source;
}

const SourceCounters& StreamParser::counters() const {
    return impl_->stats;
}

bool StreamParser::document_open() const {
    return impl_->state != Impl::State::idle;
}

std::uint64_t StreamParser::received_bytes() const {
    return impl_->received;
}

std::uint64_t StreamParser::completed_docs() const {
    return impl_->stats.completed_docs;
}

struct MultiplexIngest::Impl {
    Sink& sink;
    IngestOptions options;
    std::unordered_map<std::string, StreamParser> parsers;
};

MultiplexIngest::MultiplexIngest(Sink& sink, IngestOptions options)
    : impl_(std::make_unique<Impl>(sink, options)) {}

MultiplexIngest::~MultiplexIngest() = default;

void MultiplexIngest::feed(std::string_view source, std::string_view bytes) {
    auto found = impl_->parsers.find(std::string(source));
    if (found == impl_->parsers.end()) {
        found = impl_->parsers
                    .emplace(std::string(source), StreamParser(std::string(source), impl_->sink))
                    .first;
    }
    found->second.feed(bytes);
}

void MultiplexIngest::feed_byte(std::string_view source, char byte) {
    auto found = impl_->parsers.find(std::string(source));
    if (found == impl_->parsers.end()) {
        found = impl_->parsers
                    .emplace(std::string(source), StreamParser(std::string(source), impl_->sink))
                    .first;
    }
    found->second.feed_byte(byte);
}

void MultiplexIngest::snapshot() {
    for (auto& [source, parser] : impl_->parsers) {
        (void)source;
        parser.snapshot();
    }
}

void MultiplexIngest::snapshot(std::string_view source) {
    const auto found = impl_->parsers.find(std::string(source));
    if (found != impl_->parsers.end()) {
        found->second.snapshot();
    }
}

void MultiplexIngest::snapshot_all() {
    snapshot();
}

void MultiplexIngest::finish() {
    for (auto& [source, parser] : impl_->parsers) {
        (void)source;
        parser.finish();
    }
}

SourceCounters MultiplexIngest::counters(std::string_view source) const {
    const auto found = impl_->parsers.find(std::string(source));
    if (found == impl_->parsers.end()) {
        return {};
    }
    return found->second.counters();
}

std::size_t MultiplexIngest::open_documents() const {
    std::size_t result = 0;
    for (const auto& [source, parser] : impl_->parsers) {
        (void)source;
        if (parser.document_open()) {
            ++result;
        }
    }
    return result;
}

std::size_t MultiplexIngest::source_count() const {
    return impl_->parsers.size();
}

std::string_view decision_name(Decision decision) {
    switch (decision) {
        case Decision::First:
            return "first";
        case Decision::Continuation:
            return "continuation";
        case Decision::Reset:
            return "reset";
        case Decision::Boundary:
            return "boundary";
    }
    return "unknown";
}

std::string_view reason_name(Decision decision) {
    switch (decision) {
        case Decision::First:
            return "first-interface-observation";
        case Decision::Continuation:
            return "same-generation";
        case Decision::Reset:
            return "generation-changed";
        case Decision::Boundary:
            return "document-boundary";
    }
    return "unknown";
}

bool is_valid_number(std::string_view text) {
    std::size_t pos = 0;
    if (pos < text.size() && (text[pos] == '+' || text[pos] == '-')) {
        ++pos;
    }
    const std::size_t integer_start = pos;
    while (pos < text.size() && std::isdigit(static_cast<unsigned char>(text[pos])) != 0) {
        ++pos;
    }
    const bool have_integer_digits = pos != integer_start;
    bool have_fraction_digits = false;
    if (pos < text.size() && text[pos] == '.') {
        ++pos;
        const std::size_t fraction_start = pos;
        while (pos < text.size() && std::isdigit(static_cast<unsigned char>(text[pos])) != 0) {
            ++pos;
        }
        have_fraction_digits = pos != fraction_start;
    }
    if (!have_integer_digits && !have_fraction_digits) {
        return false;
    }
    if (pos < text.size() && (text[pos] == 'e' || text[pos] == 'E')) {
        ++pos;
        if (pos < text.size() && (text[pos] == '+' || text[pos] == '-')) {
            ++pos;
        }
        const std::size_t exponent_start = pos;
        while (pos < text.size() && std::isdigit(static_cast<unsigned char>(text[pos])) != 0) {
            ++pos;
        }
        if (pos == exponent_start) {
            return false;
        }
    }
    return pos == text.size();
}

std::uint64_t fnv1a64(std::string_view bytes, std::uint64_t seed) {
    std::uint64_t hash = seed;
    for (const char byte : bytes) {
        hash ^= static_cast<unsigned char>(byte);
        hash *= 0x100000001b3ULL;
    }
    return hash;
}

std::uint64_t peak_rss_bytes() {
#if defined(__linux__)
    rusage usage{};
    if (getrusage(RUSAGE_SELF, &usage) == 0) {
#if defined(__APPLE__)
        return static_cast<std::uint64_t>(usage.ru_maxrss);
#else
        return static_cast<std::uint64_t>(usage.ru_maxrss) * 1024ULL;
#endif
    }
#endif
    return 0;
}

}  // namespace gsb
