#include "aerowx/generator.hpp"

#include "aerowx/base64.hpp"

#include <algorithm>
#include <array>
#include <cstdio>
#include <cstring>
#include <limits>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

namespace aerowx {
namespace {

constexpr std::array<std::string_view, 96> kStations = {
    "KJFK", "KLAX", "KORD", "KDFW", "KDEN", "KSFO", "KSEA", "KBOS",
    "KATL", "KMIA", "KPHX", "KIAH", "KLAS", "KMSP", "KDTW", "KCLT",
    "EGLL", "EGKK", "LFPG", "LFPO", "EDDF", "EDDM", "EDDH", "EHAM",
    "EBBR", "LSZH", "LSGG", "LIRF", "LIMC", "LEMD", "LEBL", "LPPT",
    "RJTT", "RJAA", "RJOO", "RJBB", "RKSI", "RKPC", "ZBAA", "ZSPD",
    "ZGGG", "ZUUU", "ZSSS", "ZSHC", "VHHH", "VMMC", "WSSS", "WMKK",
    "YSSY", "YMML", "YBBN", "YPPH", "NZAA", "NZCH", "OMDB", "OTHH",
    "OERK", "OBBI", "VIDP", "VABB", "VOMM", "VTBS", "VTSP", "WIII",
    "RPLL", "RPVM", "CYYZ", "CYVR", "CYYC", "CYUL", "SBGR", "SBGL",
    "SAEZ", "SCEL", "SKBO", "SEQM", "SPJC", "SEGG", "MMMX", "MMUN",
    "FAOR", "FACT", "HECA", "HAAB", "GMMN", "DAAG", "DTTA", "HLLT",
    "UUDD", "ULLI", "UUEE", "UKBB", "LOWW", "LKPR", "LHBP", "EPWA"
};

constexpr std::array<std::string_view, 24> kWeatherSymbols = {
    "☁", "☂", "☃", "☀", "⛅", "🌧", "🌦", "🌩", "🌫", "🌪",
    "℃", "℉", "✈", "🛫", "🛬", "🌀", "⚠", "❄", "⚡", "🌊",
    "🗺", "⏱", "🧭", "🛰"
};

constexpr std::array<std::string_view, 28> kWords = {
    "CUMULUS", "CONGESTUS", "STRATOCUMULUS", "TOWERING", "CB", "TCU",
    "VIS", "RVR", "WIND", "GUST", "PRESSURE", "QNH", "TEMPERATURE",
    "DEWPOINT", "REMARK", "TREND", "NOSIG", "BECMG", "TEMPO", "PROB30",
    "SCT", "BKN", "OVC", "FEW", "VCSH", "SHRA", "TSRA", "FG"
};

class FastRng {
public:
    explicit FastRng(std::uint64_t seed) : state_(seed == 0U ? 1U : seed) {}

    std::uint64_t next() {
        state_ ^= state_ << 13U;
        state_ ^= state_ >> 7U;
        state_ ^= state_ << 17U;
        return state_;
    }

    std::uint32_t bounded(std::uint32_t bound) {
        return bound == 0U ? 0U : static_cast<std::uint32_t>(next() % bound);
    }

private:
    std::uint64_t state_;
};

std::string revision_for(std::uint32_t value) {
    char buffer[32]{};
    std::snprintf(buffer, sizeof(buffer), "REV%04u", value);
    return buffer;
}

struct BodyPair {
    std::string decoded;
    std::string raw;
    std::uint64_t escape_count = 0;
    std::uint64_t multibyte_count = 0;
};

void append_escaped(BodyPair& pair, char value, FastRng& rng) {
    static_cast<void>(rng);
    pair.decoded.push_back(value);
    pair.raw.push_back('\\');
    pair.raw.push_back(value);
    ++pair.escape_count;
}

BodyPair make_body(FastRng& rng, bool dense, std::uint32_t target) {
    BodyPair pair;
    pair.decoded.reserve(static_cast<std::size_t>(target) + 64U);
    pair.raw.reserve(static_cast<std::size_t>(target) + 256U);

    const std::uint32_t escape_gap = dense ? 20U : 200U;
    std::uint32_t next_escape =
        escape_gap / 2U + rng.bounded(escape_gap / 2U + 1U);
    std::uint32_t next_symbol = 55U + rng.bounded(110U);
    std::uint32_t next_newline = 100U + rng.bounded(180U);

    while (pair.decoded.size() < target) {
        const std::uint32_t decoded_size =
            static_cast<std::uint32_t>(pair.decoded.size());

        if (decoded_size >= next_escape) {
            const std::uint32_t kind = rng.bounded(3U);
            const char value = kind == 0U ? '|' : (kind == 1U ? '=' : '\\');
            append_escaped(pair, value, rng);
            next_escape = decoded_size + escape_gap / 2U +
                          rng.bounded(escape_gap / 2U + 1U);
            continue;
        }

        if (decoded_size >= next_symbol) {
            const std::string_view symbol =
                kWeatherSymbols[rng.bounded(static_cast<std::uint32_t>(
                    kWeatherSymbols.size()))];
            pair.decoded.append(symbol);
            pair.raw.append(symbol);
            ++pair.multibyte_count;
            next_symbol = decoded_size + 45U + rng.bounded(100U);
            continue;
        }

        if (decoded_size >= next_newline) {
            pair.decoded.push_back('\n');
            pair.raw.push_back('\n');
            next_newline = decoded_size + 110U + rng.bounded(170U);
            continue;
        }

        const std::string_view word =
            kWords[rng.bounded(static_cast<std::uint32_t>(kWords.size()))];
        if (pair.decoded.size() + word.size() > target) {
            break;
        }
        pair.decoded.append(word);
        pair.raw.append(word);
        pair.decoded.push_back(' ');
        pair.raw.push_back(' ');
    }

    if (pair.decoded.empty()) {
        const std::string_view word = "NOSIG VIS 9999";
        pair.decoded.assign(word);
        pair.raw.assign(word);
    }
    while (!pair.decoded.empty() && pair.decoded.back() == '\n') {
        pair.decoded.pop_back();
        pair.raw.pop_back();
    }
    return pair;
}

struct Writer {
    std::FILE* data = nullptr;
    std::FILE* reference = nullptr;
    std::uint64_t position = 0;
    std::uint64_t sequence = 0;
    std::uint64_t accepted = 0;
    std::uint64_t duplicates = 0;
    std::uint64_t rejected = 0;

    bool write_bytes(std::string_view bytes) {
        if (!bytes.empty() &&
            std::fwrite(bytes.data(), 1U, bytes.size(), data) != bytes.size()) {
            return false;
        }
        position += bytes.size();
        return true;
    }

    bool write_ref(std::string_view flag, std::string_view type,
                   std::string_view station, std::string_view revision,
                   std::uint64_t revision_offset, std::uint64_t start,
                   std::uint64_t end, std::uint64_t header_end,
                   std::uint64_t body_start, std::uint64_t body_end,
                   std::uint64_t marker_offset, std::string_view decision,
                   std::uint64_t duplicate_of, bool has_duplicate,
                   std::string_view reject, std::uint64_t reject_offset,
                   bool has_reject_offset, std::string_view decoded_body,
                   std::string_view raw_body) {
        const std::string body64 = base64_encode(decoded_body);
        const std::string raw64 = base64_encode(raw_body);
        char line[512]{};
        const int head_len = std::snprintf(
            line, sizeof(line),
            "%s\t%llu\t%llu\t%llu\t%llu\t%llu\t%llu\t%llu\t%s\t%s\t%s\t%llu\t%s\t%s\t%s\t%s\t",
            std::string(flag).c_str(),
            static_cast<unsigned long long>(sequence),
            static_cast<unsigned long long>(start),
            static_cast<unsigned long long>(end),
            static_cast<unsigned long long>(header_end),
            static_cast<unsigned long long>(body_start),
            static_cast<unsigned long long>(body_end),
            static_cast<unsigned long long>(marker_offset),
            std::string(type).c_str(),
            std::string(station).c_str(),
            revision.empty() ? "-" : std::string(revision).c_str(),
            static_cast<unsigned long long>(revision_offset),
            std::string(decision).c_str(),
            has_duplicate ? std::to_string(duplicate_of).c_str() : "-",
            std::string(reject).c_str(),
            has_reject_offset ? std::to_string(reject_offset).c_str() : "-");
        if (head_len <= 0) {
            return false;
        }
        std::string ref_line(line, static_cast<std::size_t>(head_len));
        ref_line += body64;
        ref_line.push_back('\t');
        ref_line += raw64;
        ref_line.push_back('\n');
        return std::fwrite(ref_line.data(), 1U, ref_line.size(), reference) ==
               ref_line.size();
    }
};

struct EmitSpec {
    std::string header;
    std::string raw_body;
    std::string decoded_body;
    std::string type;
    std::string station;
    std::string revision;
    std::uint64_t revision_offset = 0;
    std::uint64_t marker_offset = 0;
    std::uint64_t body_end = 0;
    std::uint64_t end = 0;
    std::string decision = "accepted";
    std::uint64_t duplicate_of = 0;
    bool has_duplicate = false;
    std::string reject = "none";
    std::uint64_t reject_offset = 0;
    bool has_reject_offset = false;
};

bool emit_record(Writer& writer, const EmitSpec& spec, bool blank_after) {
    const std::uint64_t start = writer.position;
    const std::uint64_t header_end =
        start + static_cast<std::uint64_t>(spec.header.size());
    const std::uint64_t body_start = header_end;
    const std::uint64_t body_end =
        body_start + static_cast<std::uint64_t>(spec.raw_body.size());
    const std::uint64_t marker = body_end + 1U;
    const std::uint64_t end = marker + 2U;

    if (!writer.write_bytes(spec.header) ||
        !writer.write_bytes(spec.raw_body) ||
        !writer.write_bytes("\n=\n")) {
        return false;
    }
    if (blank_after && !writer.write_bytes("\n")) {
        return false;
    }

    if (!writer.write_ref(
            "R", spec.type, spec.station, spec.revision, spec.revision_offset,
            start, end, header_end, body_start, body_end, marker, spec.decision,
            spec.duplicate_of, spec.has_duplicate, spec.reject,
            spec.reject_offset, spec.has_reject_offset, spec.decoded_body,
            spec.raw_body)) {
        return false;
    }

    if (spec.decision == "accepted") {
        ++writer.accepted;
    } else if (spec.decision == "duplicate_superseded") {
        ++writer.duplicates;
    } else {
        ++writer.rejected;
    }
    ++writer.sequence;
    return true;
}

std::string make_header(std::string_view type, std::string_view station,
                        std::string_view revision) {
    std::string header;
    header.reserve(type.size() + station.size() + revision.size() + 4U);
    header.append(type);
    header.push_back(' ');
    header.append(station);
    if (!revision.empty()) {
        header.push_back(' ');
        header.append(revision);
    }
    header.push_back('\n');
    return header;
}

bool normal_corpus(const GenerateOptions& options, Writer& writer) {
    FastRng rng(options.seed);
    std::unordered_map<std::string, std::uint64_t> first_seen;
    std::vector<std::pair<std::string, std::uint64_t>> duplicate_pool;
    std::unordered_map<std::string, std::uint32_t> revision_counter;
    duplicate_pool.reserve(static_cast<std::size_t>(options.count / 16U + 32U));

    for (std::uint64_t index = 0; index < options.count; ++index) {
        char station_buffer[16]{};
        const std::string_view station =
            kStations[rng.bounded(static_cast<std::uint32_t>(kStations.size()))];
        std::memcpy(station_buffer, station.data(), station.size());
        const std::string station_text(station_buffer, station.size());

        std::string revision;
        std::uint64_t duplicate_of = 0;
        if (!duplicate_pool.empty() &&
            (rng.bounded(100U) < 5U || index + 1U == options.count)) {
            const auto& selected =
                duplicate_pool[rng.bounded(
                    static_cast<std::uint32_t>(duplicate_pool.size()))];
            duplicate_of = selected.second;
            const std::size_t separator = selected.first.find('\x1f');
            const std::string duplicate_station =
                selected.first.substr(0U, separator);
            revision = selected.first.substr(separator + 1U);
            const std::string header = make_header(
                duplicate_station == station_text ? "METAR" : "METAR",
                duplicate_station, revision);
            const std::uint32_t target =
                4400U + rng.bounded((options.dense ? 1200U : 1500U));
            BodyPair body = make_body(rng, options.dense, target);
            EmitSpec spec;
            spec.header = header;
            spec.raw_body = std::move(body.raw);
            spec.decoded_body = std::move(body.decoded);
            spec.type = "METAR";
            spec.station = duplicate_station;
            spec.revision = revision;
            spec.revision_offset =
                writer.position + header.rfind(revision);
            spec.decision = "duplicate_superseded";
            spec.duplicate_of = duplicate_of;
            spec.has_duplicate = true;
            if (!emit_record(writer, spec, rng.bounded(2U) != 0U)) {
                return false;
            }
            continue;
        }

        const bool taf = rng.bounded(100U) < 30U;
        const std::string type = taf ? "TAF" : "METAR";
        const std::uint32_t revision_number = revision_counter[station_text]++;
        revision = revision_for(revision_number);
        const std::string header = make_header(type, station_text, revision);
        const std::uint32_t target =
            (options.dense ? 4300U : 4700U) +
            rng.bounded((options.dense ? 1300U : 1200U));
        BodyPair body = make_body(rng, options.dense, target);

        EmitSpec spec;
        spec.header = header;
        spec.raw_body = std::move(body.raw);
        spec.decoded_body = std::move(body.decoded);
        spec.type = type;
        spec.station = station_text;
        spec.revision = revision;
        spec.revision_offset = writer.position + header.rfind(revision);
        spec.decision = "accepted";
        if (!emit_record(writer, spec, rng.bounded(2U) != 0U)) {
            return false;
        }

        const std::string key = station_text + std::string(1U, '\x1f') + revision;
        if (first_seen.emplace(key, writer.sequence - 1U).second) {
            duplicate_pool.emplace_back(key, writer.sequence - 1U);
        }
    }
    return true;
}

bool write_comment_header(std::FILE* reference, const GenerateOptions& options) {
    char line[256]{};
    const int length = std::snprintf(
        line, sizeof(line), "#AEROWX-REF\t1\tcorrupt=%d\tdense=%d\n",
        options.corrupt ? 1 : 0, options.dense ? 1 : 0);
    return length > 0 &&
           std::fwrite(line, 1U, static_cast<std::size_t>(length), reference) ==
               static_cast<std::size_t>(length);
}

bool corrupt_corpus(Writer& writer) {
    FastRng rng(0xC0FFEEU);

    auto emit_valid = [&](std::string station, std::string revision,
                          bool duplicate, std::uint64_t duplicate_of,
                          bool ambiguous, bool invalid_utf8,
                          bool escaped_only) {
        const std::string header = make_header("METAR", station, revision);
        BodyPair body = make_body(rng, false, 900U + rng.bounded(1000U));
        std::uint64_t ambiguous_offset = 0;
        if (ambiguous) {
            const std::uint64_t marker_line_start =
                writer.position + header.size() + body.raw.size();
            const std::string ambiguous_line = "\n==\n";
            body.raw.append(ambiguous_line);
            body.decoded.append("\n==\n");
            ambiguous_offset = marker_line_start + 1U;
        }
        if (invalid_utf8) {
            const std::uint64_t invalid_offset =
                writer.position + header.size() + body.raw.size();
            body.raw.push_back(static_cast<char>(0x80));
            body.decoded.push_back(static_cast<char>(0x80));
            static_cast<void>(invalid_offset);
        }
        if (escaped_only) {
            body.raw.append("\\=");
            body.decoded.push_back('=');
        }
        const std::uint64_t start = writer.position;
        const std::uint64_t header_end =
            start + static_cast<std::uint64_t>(header.size());
        const std::uint64_t body_start = header_end;
        const std::uint64_t body_end =
            body_start + static_cast<std::uint64_t>(body.raw.size());
        const std::uint64_t marker = body_end + 1U;
        const std::uint64_t end = marker + 2U;

        EmitSpec spec;
        spec.header = header;
        spec.raw_body = std::move(body.raw);
        spec.decoded_body = std::move(body.decoded);
        spec.type = "METAR";
        spec.station = station;
        spec.revision = revision;
        spec.revision_offset = start + header.rfind(revision);
        spec.marker_offset = marker;
        spec.body_end = body_end;
        spec.end = end;
        if (ambiguous) {
            spec.decision = "rejected";
            spec.reject = "AMBIGUOUS_END_MARKER";
            spec.reject_offset = ambiguous_offset;
            spec.has_reject_offset = true;
        } else if (invalid_utf8) {
            spec.decision = "rejected";
            spec.reject = "INVALID_UTF8";
            spec.reject_offset = start + header.size() +
                static_cast<std::uint64_t>(spec.raw_body.size()) - 1U;
            spec.has_reject_offset = true;
        } else if (duplicate) {
            spec.decision = "duplicate_superseded";
            spec.duplicate_of = duplicate_of;
            spec.has_duplicate = true;
        }
        return emit_record(writer, spec, true);
    };

    if (!emit_valid("ZBAA", "REV0001", false, 0U, false, false, false)) {
        return false;
    }
    if (!emit_valid("ZBAA", "REV0001", true, 0U, false, false, false)) {
        return false;
    }
    if (!emit_valid("ZSPD", "REV0002", false, 0U, true, false, false)) {
        return false;
    }
    if (!emit_valid("ZGGG", "REV0003", false, 0U, false, true, false)) {
        return false;
    }
    if (!emit_valid("ZUUU", "REV0004", false, 0U, false, false, true)) {
        return false;
    }

    // A record that lacks an end marker but is followed by a valid header.
    {
        const std::string station = "ZSSS";
        const std::string revision = "REV0005";
        const std::string header = make_header("METAR", station, revision);
        BodyPair body = make_body(rng, true, 1000U);
        body.raw.push_back('\n');
        body.decoded.push_back('\n');
        const std::uint64_t start = writer.position;
        const std::uint64_t body_start =
            start + static_cast<std::uint64_t>(header.size());
        const std::uint64_t missing_end = body_start +
            static_cast<std::uint64_t>(body.raw.size());
        if (!writer.write_bytes(header) || !writer.write_bytes(body.raw)) {
            return false;
        }
        if (!writer.write_ref(
                "R", "METAR", station, revision,
                start + header.rfind(revision), start, missing_end,
                body_start, body_start, missing_end, 0U, "rejected", 0U,
                false, "MISSING_END_MARKER", missing_end, true,
                body.decoded, body.raw)) {
            return false;
        }
        ++writer.rejected;
        ++writer.sequence;
    }

    if (!emit_valid("ZSHC", "REV0006", false, 0U, false, false, false)) {
        return false;
    }

    // Final record: a valid prefix of a four-byte UTF-8 weather symbol and
    // then EOF. This must be rejected as TRUNCATED_UTF8.
    {
        const std::string station = "VHHH";
        const std::string revision = "REV0007";
        const std::string header = make_header("METAR", station, revision);
        BodyPair body = make_body(rng, false, 900U);
        const std::uint64_t start = writer.position;
        const std::uint64_t body_start =
            start + static_cast<std::uint64_t>(header.size());
        body.raw.append("\xF0\x9F\x9A");
        body.decoded.append("\xF0\x9F\x9A");
        const std::uint64_t end = body_start +
            static_cast<std::uint64_t>(body.raw.size());
        const std::uint64_t truncate_offset =
            body_start + static_cast<std::uint64_t>(body.raw.size()) - 3U;
        if (!writer.write_bytes(header) || !writer.write_bytes(body.raw)) {
            return false;
        }
        if (!writer.write_ref(
                "R", "METAR", station, revision,
                start + header.rfind(revision), start, end, body_start,
                body_start, end, 0U, "rejected", 0U, false,
                "TRUNCATED_UTF8", truncate_offset, true, body.decoded,
                body.raw)) {
            return false;
        }
        ++writer.rejected;
        ++writer.sequence;
    }
    return true;
}

} // namespace

GenerateResult generate_corpus(const GenerateOptions& options) {
    GenerateResult result;
    if (options.data_path.empty() || options.reference_path.empty()) {
        result.error = "data and reference paths are required";
        return result;
    }
    Writer writer;
    writer.data = std::fopen(options.data_path.c_str(), "wb");
    writer.reference = std::fopen(options.reference_path.c_str(), "wb");
    if (writer.data == nullptr || writer.reference == nullptr) {
        result.error = "unable to open output file";
        if (writer.data != nullptr) {
            std::fclose(writer.data);
        }
        if (writer.reference != nullptr) {
            std::fclose(writer.reference);
        }
        return result;
    }

    bool ok = write_comment_header(writer.reference, options);
    if (ok) {
        ok = options.corrupt ? corrupt_corpus(writer)
                             : normal_corpus(options, writer);
    }
    const bool close_ok =
        std::fclose(writer.data) == 0 && std::fclose(writer.reference) == 0;
    if (!ok || !close_ok) {
        result.error = "corpus generation failed while writing";
        return result;
    }

    result.ok = true;
    result.records = writer.sequence;
    result.bytes = writer.position;
    result.accepted = writer.accepted;
    result.duplicates = writer.duplicates;
    result.rejected = writer.rejected;

    const std::string metadata_path = options.reference_path + ".meta.json";
    std::FILE* metadata = std::fopen(metadata_path.c_str(), "wb");
    if (metadata != nullptr) {
        char line[512]{};
        const int length = std::snprintf(
            line, sizeof(line),
            "{\"kind\":\"corpus_metadata\",\"records\":%llu,\"bytes\":%llu,"
            "\"accepted\":%llu,\"duplicates\":%llu,\"rejected\":%llu,"
            "\"dense\":%s,\"corrupt\":%s,\"seed\":%u}\n",
            static_cast<unsigned long long>(result.records),
            static_cast<unsigned long long>(result.bytes),
            static_cast<unsigned long long>(result.accepted),
            static_cast<unsigned long long>(result.duplicates),
            static_cast<unsigned long long>(result.rejected),
            options.dense ? "true" : "false",
            options.corrupt ? "true" : "false", options.seed);
        if (length > 0) {
            std::fwrite(line, 1U, static_cast<std::size_t>(length), metadata);
        }
        std::fclose(metadata);
    }
    return result;
}

} // namespace aerowx
