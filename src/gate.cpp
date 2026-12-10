#include "subtitle_gate/gate.hpp"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <ctime>
#include <functional>
#include <sstream>
#include <stdexcept>

namespace subtitle_gate {

namespace {

uint16_t read_u16_be_local(const unsigned char* p) {
    return static_cast<uint16_t>((static_cast<uint16_t>(p[0]) << 8) | p[1]);
}

}  // namespace

Utf8Result decode_utf8_strict(const unsigned char* data, size_t size) {
    Utf8Result result;
    size_t i = 0;
    while (i < size) {
        const unsigned char lead = data[i];
        if (lead < 0x80) {
            result.text.push_back(static_cast<char>(lead));
            ++i;
            continue;
        }

        size_t continuation_count = 0;
        uint32_t codepoint = 0;
        if ((lead & 0xE0) == 0xC0) {
            continuation_count = 1;
            codepoint = lead & 0x1Fu;
            if (lead < 0xC2) {
                result.error_offset = i;
                return result;
            }
        } else if ((lead & 0xF0) == 0xE0) {
            continuation_count = 2;
            codepoint = lead & 0x0Fu;
        } else if ((lead & 0xF8) == 0xF0) {
            continuation_count = 3;
            codepoint = lead & 0x07u;
        } else {
            result.error_offset = i;
            return result;
        }

        if (i + continuation_count + 1 > size) {
            result.incomplete = true;
            result.error_offset = i;
            return result;
        }

        for (size_t j = 1; j <= continuation_count; ++j) {
            const unsigned char byte = data[i + j];
            if ((byte & 0xC0) != 0x80) {
                result.error_offset = i + j;
                return result;
            }
            codepoint = (codepoint << 6) | (byte & 0x3Fu);
        }

        bool valid = true;
        if (continuation_count == 1 && codepoint < 0x80) valid = false;
        if (continuation_count == 2 && (codepoint < 0x800 ||
                                       (codepoint >= 0xD800 && codepoint <= 0xDFFF))) {
            valid = false;
        }
        if (continuation_count == 3 && (codepoint < 0x10000 || codepoint > 0x10FFFF)) {
            valid = false;
        }
        if (!valid) {
            result.error_offset = i;
            return result;
        }

        result.text.append(reinterpret_cast<const char*>(data + i), continuation_count + 1);
        i += continuation_count + 1;
    }
    result.ok = true;
    return result;
}

std::string json_escape(const std::string& value) {
    std::string escaped;
    escaped.reserve(value.size() + 8);
    for (unsigned char byte : value) {
        switch (byte) {
            case '"': escaped += "\\\""; break;
            case '\\': escaped += "\\\\"; break;
            case '\b': escaped += "\\b"; break;
            case '\f': escaped += "\\f"; break;
            case '\n': escaped += "\\n"; break;
            case '\r': escaped += "\\r"; break;
            case '\t': escaped += "\\t"; break;
            default:
                if (byte < 0x20) {
                    char buffer[8];
                    std::snprintf(buffer, sizeof(buffer), "\\u%04x", static_cast<unsigned>(byte));
                    escaped += buffer;
                } else {
                    escaped.push_back(static_cast<char>(byte));
                }
                break;
        }
    }
    return escaped;
}

std::string language_code(uint8_t language_id) {
    switch (language_id) {
        case kLanguageZh: return "zh";
        case kLanguageEn: return "en";
        default: return "unknown";
    }
}

Gate::Gate(GateConfig config) : config_(std::move(config)) {}

uint32_t Gate::read_u32_be(const unsigned char* p) {
    return (static_cast<uint32_t>(p[0]) << 24) |
           (static_cast<uint32_t>(p[1]) << 16) |
           (static_cast<uint32_t>(p[2]) << 8) |
           static_cast<uint32_t>(p[3]);
}

uint16_t Gate::read_u16_be(const unsigned char* p) {
    return static_cast<uint16_t>((static_cast<uint16_t>(p[0]) << 8) | p[1]);
}

uint64_t Gate::owner_key(uint32_t event_seq, uint8_t language) {
    return (static_cast<uint64_t>(event_seq) << 8) | language;
}

std::string Gate::timestamp() const {
    if (!config_.fixed_timestamp.empty()) return config_.fixed_timestamp;
    using namespace std::chrono;
    const auto now = system_clock::now();
    const std::time_t seconds = system_clock::to_time_t(now);
    const auto micros = duration_cast<microseconds>(now.time_since_epoch()).count() % 1'000'000;
    std::tm utc{};
    gmtime_r(&seconds, &utc);
    char buffer[48];
    std::snprintf(buffer, sizeof(buffer), "%04d-%02d-%02dT%02d:%02d:%02d.%06lldZ",
                  utc.tm_year + 1900, utc.tm_mon + 1, utc.tm_mday,
                  utc.tm_hour, utc.tm_min, utc.tm_sec,
                  static_cast<long long>(micros));
    return buffer;
}

void Gate::write_fragment(const std::string& line) {
    if (config_.fragments_out) *config_.fragments_out << line << '\n';
}

void Gate::write_ledger(const std::string& line) {
    if (config_.ledger_out) *config_.ledger_out << line << '\n';
}

void Gate::write_seal(const std::string& line) {
    if (config_.seals_out) *config_.seals_out << line << '\n';
}

void Gate::write_request(const std::string& line) {
    if (config_.requests_out) *config_.requests_out << line << '\n';
}

void Gate::feed(const unsigned char* data, size_t size) {
    stats_.bytes_fed += size;
    buffer_.append(reinterpret_cast<const char*>(data), size);

    while (buffer_.size() - position_ >= kHeaderSize) {
        const auto* header = reinterpret_cast<const unsigned char*>(buffer_.data() + position_);
        if (std::memcmp(header, kMagic, sizeof(kMagic)) != 0) {
            throw std::runtime_error("subtitle gate: invalid frame magic at byte " +
                                     std::to_string(buffer_base_offset_ + position_));
        }
        const uint16_t payload_size = read_u16_be(header + 16);
        const size_t frame_size = kHeaderSize + payload_size;
        if (buffer_.size() - position_ < frame_size) break;

        const uint64_t frame_start = buffer_base_offset_ + position_;
        process_frame(frame_start, header, frame_size);
        position_ += frame_size;
        ++stats_.frames_seen;
    }

    if (position_ > 1 << 20) {
        buffer_.erase(0, position_);
        buffer_base_offset_ += position_;
        position_ = 0;
    }
}

void Gate::finish() {
    if (buffer_.size() - position_ != 0) {
        const uint64_t trigger = buffer_base_offset_ + position_;
        std::ostringstream request;
        request << "{\"record_type\":\"resend_request\",\"run_id\":\""
                << json_escape(config_.run_id) << "\",\"event_seq\":0,\"language\":\"unknown\","
                   "\"language_id\":0,\"reason\":\"truncated_frame\",\"trigger_byte_position\":"
                << trigger << ",\"byte_start\":" << trigger
                << ",\"byte_end\":" << stats_.bytes_fed
                << ",\"detail\":\"incomplete frame at end of stream\"}";
        write_request(request.str());
        ++stats_.requests;
    }
}

void Gate::process_frame(uint64_t frame_start, const unsigned char* frame, size_t frame_size) {
    const uint8_t version = frame[8];
    const uint8_t type = frame[9];
    const uint32_t event_seq = read_u32_be(frame + 10);
    const uint8_t language_id = frame[14];
    (void)frame[15];
    const uint16_t payload_size = read_u16_be(frame + 16);
    if (version != kVersion) throw std::runtime_error("subtitle gate: unsupported frame version");
    if (frame_size != kHeaderSize + payload_size) throw std::runtime_error("subtitle gate: bad frame length");

    const unsigned char* payload = frame + kHeaderSize;
    const size_t payload_length = payload_size;

    if (type == kEventStart) {
        started_owners_.insert(owner_key(event_seq, language_id));
        return;
    }
    if (type == kCancelEvent) {
        handle_cancel(frame_start, frame);
        return;
    }
    if (type != kTextFragment) {
        throw std::runtime_error("subtitle gate: unknown frame type");
    }

    handle_text(frame_start, frame, payload, payload_length);
}

void Gate::handle_text(uint64_t frame_start, const unsigned char* header,
                      const unsigned char* payload, size_t payload_size) {
    const uint32_t event_seq = read_u32_be(header + 10);
    const uint8_t language_id = header[14];
    const uint16_t payload_length = read_u16_be(header + 16);
    const uint64_t payload_start = frame_start + kHeaderSize;
    const uint64_t frame_end = frame_start + kHeaderSize + payload_length;
    const std::string language = language_code(language_id);
    const uint64_t fragment_index = stats_.fragments;
    ++stats_.fragments;

    const Utf8Result utf8 = decode_utf8_strict(payload, payload_size);
    const bool contains_replacement = utf8.ok && utf8.text.find("\xEF\xBF\xBD") != std::string::npos;

    std::string decision = "screen";
    bool screenable = false;
    bool utf8_complete = utf8.ok && !contains_replacement;
    std::string raw_hex;

    if (!utf8_complete) {
        decision = utf8.incomplete ? "incomplete_utf8" : "invalid_utf8";
        ++stats_.decode_failed_fragments;
        const uint64_t trigger = payload_start + utf8.error_offset;
        std::ostringstream request;
        request << "{\"record_type\":\"resend_request\",\"run_id\":\""
                << json_escape(config_.run_id) << "\",\"event_seq\":" << event_seq
                << ",\"language\":\"" << language << "\",\"language_id\":" << static_cast<unsigned>(language_id)
                << ",\"reason\":\"" << decision << "\",\"trigger_byte_position\":" << trigger
                << ",\"byte_start\":" << payload_start << ",\"byte_end\":" << frame_end
                << ",\"detail\":\"UTF-8 character is incomplete or invalid\"}";
        write_request(request.str());
        ++stats_.requests;
        raw_hex.reserve(payload_size * 2);
        static const char hex_digits[] = "0123456789abcdef";
        for (size_t i = 0; i < payload_size; ++i) {
            raw_hex.push_back(hex_digits[payload[i] >> 4]);
            raw_hex.push_back(hex_digits[payload[i] & 0x0F]);
        }
    } else if (canceled_events_.count(event_seq) != 0) {
        decision = "suppressed_canceled";
        ++stats_.canceled_fragments;
    } else if (started_owners_.count(owner_key(event_seq, language_id)) == 0) {
        decision = "unknown_owner";
        ++stats_.unknown_owner_fragments;
        std::ostringstream request;
        request << "{\"record_type\":\"resend_request\",\"run_id\":\""
                << json_escape(config_.run_id) << "\",\"event_seq\":" << event_seq
                << ",\"language\":\"" << language << "\",\"language_id\":" << static_cast<unsigned>(language_id)
                << ",\"reason\":\"unknown_owner\",\"trigger_byte_position\":" << frame_start
                << ",\"byte_start\":" << payload_start << ",\"byte_end\":" << frame_end
                << ",\"detail\":\"no complete event start for this language channel\"}";
        write_request(request.str());
        ++stats_.requests;
    } else if (utf8.text.empty()) {
        decision = "empty_text";
        ++stats_.empty_fragments;
    } else {
        decision = "screen";
        screenable = true;
        ++stats_.deliveries;
        ++ledger_index_;
        delivered_count_by_event_[event_seq] += 1;
        last_delivered_end_by_event_[event_seq] = frame_end;

        std::ostringstream ledger;
        ledger << "{\"record_type\":\"delivery\",\"ledger_index\":" << ledger_index_
               << ",\"run_id\":\"" << json_escape(config_.run_id) << "\""
               << ",\"event_seq\":" << event_seq
               << ",\"language\":\"" << language << "\",\"language_id\":" << static_cast<unsigned>(language_id)
               << ",\"text\":\"" << json_escape(utf8.text) << "\""
               << ",\"byte_start\":" << payload_start << ",\"byte_end\":" << frame_end
               << ",\"decision_offset\":" << frame_end
               << ",\"decided_at\":\"" << timestamp() << "\""
               << ",\"screen_basis\":\"complete_frame_and_utf8_grapheme\"}";
        write_ledger(ledger.str());
    }

    std::ostringstream fragment;
    fragment << "{\"record_type\":\"fragment\",\"run_id\":\"" << json_escape(config_.run_id) << "\""
             << ",\"fragment_index\":" << fragment_index
             << ",\"event_seq\":" << event_seq
             << ",\"language\":\"" << language << "\",\"language_id\":" << static_cast<unsigned>(language_id)
             << ",\"text\":\"" << json_escape(utf8_complete ? utf8.text : std::string()) << "\""
             << ",\"byte_start\":" << payload_start << ",\"byte_end\":" << frame_end
             << ",\"frame_start\":" << frame_start << ",\"frame_end\":" << frame_end
             << ",\"utf8_complete\":" << (utf8_complete ? "true" : "false")
             << ",\"screenable\":" << (screenable ? "true" : "false")
             << ",\"decision\":\"" << decision << "\""
             << ",\"error_offset\":" << utf8.error_offset;
    if (!raw_hex.empty()) fragment << ",\"raw_hex\":\"" << raw_hex << '"';
    fragment << '}';
    write_fragment(fragment.str());

    if (screenable && (!utf8_complete || utf8.text.find("\xEF\xBF\xBD") != std::string::npos)) {
        ++stats_.replacement_screen;
    }
}

void Gate::handle_cancel(uint64_t frame_start, const unsigned char* header) {
    const uint32_t event_seq = read_u32_be(header + 10);
    const uint16_t payload_length = read_u16_be(header + 16);
    const uint64_t frame_end = frame_start + kHeaderSize + payload_length;
    const uint64_t delivered_count = delivered_count_by_event_[event_seq];
    const uint64_t last_end = last_delivered_end_by_event_[event_seq];

    canceled_events_.insert(event_seq);
    ++stats_.seals;

    std::ostringstream seal;
    seal << "{\"record_type\":\"event_seal\",\"run_id\":\"" << json_escape(config_.run_id) << "\""
         << ",\"event_seq\":" << event_seq
         << ",\"kind\":\"cancel\",\"frame_start\":" << frame_start
         << ",\"frame_end\":" << frame_end
         << ",\"seal_boundary\":" << frame_start
         << ",\"delivered_fragment_count\":" << delivered_count
         << ",\"last_delivered_byte_end\":" << last_end
         << ",\"sealed_at\":\"" << timestamp() << "\"}";
    write_seal(seal.str());
}

void for_each_chunk(const std::string& data, const std::string& mode, uint64_t fixed_size,
                    const std::string& chunk_sizes, const ChunkEmitter& emit) {
    const size_t size = data.size();
    auto add_interval = [&](size_t begin, size_t end) {
        if (end > begin && begin < size) emit(begin, std::min(end, size) - begin);
    };

    if (mode == "whole" || mode.empty()) {
        add_interval(0, size);
        return;
    }
    if (mode == "byte") {
        for (size_t i = 0; i < size; ++i) emit(i, 1);
        return;
    }
    if (mode == "fixed" || mode.rfind("fixed:", 0) == 0) {
        uint64_t block = fixed_size;
        if (mode.rfind("fixed:", 0) == 0) block = std::stoull(mode.substr(6));
        if (block == 0) block = 4096;
        for (size_t begin = 0; begin < size; begin += static_cast<size_t>(block)) {
            add_interval(begin, std::min(size, begin + static_cast<size_t>(block)));
        }
        return;
    }
    if (mode == "plan-sizes") {
        size_t offset = 0;
        std::string token;
        std::istringstream input(chunk_sizes);
        while (std::getline(input, token, ',')) {
            if (token.empty()) continue;
            const size_t length = static_cast<size_t>(std::stoull(token));
            if (length == 0) continue;
            add_interval(offset, std::min(size, offset + length));
            offset = std::min(size, offset + length);
            if (offset >= size) break;
        }
        if (offset < size) add_interval(offset, size);
        return;
    }
    if (mode == "start-mid" || mode == "utf8-mid") {
        std::vector<size_t> cuts;
        size_t pos = 0;
        while (pos + kHeaderSize <= size) {
            const auto* header = reinterpret_cast<const unsigned char*>(data.data() + pos);
            if (std::memcmp(header, kMagic, sizeof(kMagic)) != 0) break;
            const uint16_t payload_size = read_u16_be_local(header + 16);
            const size_t frame_size = kHeaderSize + payload_size;
            if (pos + frame_size > size) break;
            const uint8_t type = header[9];
            if (mode == "start-mid" && type == kEventStart) {
                cuts.push_back(pos + 4);
            } else if (mode == "utf8-mid" && type == kTextFragment) {
                for (size_t i = 0; i < payload_size; ++i) {
                    const unsigned char byte = static_cast<unsigned char>(data[pos + kHeaderSize + i]);
                    if (byte >= 0x80 && (byte & 0x40) != 0) {
                        cuts.push_back(pos + kHeaderSize + i + 1);
                    }
                }
            }
            pos += frame_size;
        }
        std::sort(cuts.begin(), cuts.end());
        cuts.erase(std::unique(cuts.begin(), cuts.end()), cuts.end());
        size_t previous = 0;
        for (size_t cut : cuts) {
            if (cut > previous) add_interval(previous, cut);
            previous = cut;
        }
        add_interval(previous, size);
        return;
    }
    if (mode == "burst") {
        const uint64_t chunk_count = std::max<uint64_t>(1, static_cast<uint64_t>(size) / 60000);
        uint64_t seed = 0x9e3779b97f4a7c15ULL;
        size_t begin = 0;
        for (uint64_t index = 0; index < chunk_count; ++index) {
            if (index + 1 == chunk_count) {
                add_interval(begin, size);
                break;
            }
            seed ^= seed << 13;
            seed ^= seed >> 7;
            seed ^= seed << 17;
            const uint64_t remaining_bytes = static_cast<uint64_t>(size - begin);
            const uint64_t remaining_chunks = chunk_count - index;
            const double factor = 0.72 + static_cast<double>(seed % 56) / 100.0;
            uint64_t desired = static_cast<uint64_t>(static_cast<double>(remaining_bytes / remaining_chunks) * factor);
            const uint64_t max_length = remaining_bytes - (remaining_chunks - 1);
            desired = std::max<uint64_t>(1, std::min(desired, max_length));
            const size_t end = begin + static_cast<size_t>(desired);
            add_interval(begin, end);
            begin = end;
        }
        return;
    }
    throw std::invalid_argument("unknown chunk mode: " + mode);
}

std::vector<ChunkRange> make_chunks(const std::string& data, const std::string& mode,
                                    uint64_t fixed_size, const std::string& chunk_sizes) {
    std::vector<ChunkRange> ranges;
    for_each_chunk(data, mode, fixed_size, chunk_sizes, [&](size_t offset, size_t length) {
        ranges.push_back({offset, length});
    });
    return ranges;
}

}  // namespace subtitle_gate
