#include "gsb/format.hpp"
#include "gsb/json.hpp"
#include "gsb/reducer.hpp"

#include <algorithm>
#include <array>
#include <cctype>
#include <cerrno>
#include <csignal>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <limits>
#include <string>
#include <string_view>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>
#include <vector>

namespace {

constexpr std::size_t kMaxCommandLine = 1024U * 1024U;

void print_help() {
    std::cout
        << "Usage:\n"
        << "  gsb_reducer --batch FILE [FILE ...] [--snapshot] [--pretty]\n"
        << "  gsb_reducer --server\n"
        << "  gsb_reducer --listen /path/to/reducer.sock\n"
        << "\n"
        << "Reducer commands (one per line):\n"
        << "  SUBMIT PATH [PATH ...]\n"
        << "  SNAPSHOT\n"
        << "  SUMMARY\n"
        << "  LOCATE SAMPLE_ID [LIMIT]\n"
        << "  RESET\n"
        << "  PING\n"
        << "  QUIT\n"
        << "\n"
        << "Options:\n"
        << "  --batch PATH        Positional paths are also accepted\n"
        << "  --snapshot          Include a cumulative snapshot (default for --batch)\n"
        << "  --no-snapshot       Omit the cumulative snapshot in one-shot mode\n"
        << "  --server            Serve the line protocol on stdin/stdout\n"
        << "  --listen PATH       Serve the line protocol on a Unix domain socket\n"
        << "  --max-labels N      Maximum accepted label domain (default 1000000)\n"
        << "  --buffer-mib N      Streaming input buffer size (default 4)\n"
        << "  --pretty            Pretty-print one-shot JSON\n"
        << "  --version           Print version\n";
}

std::string upper(std::string value) {
    for (char& c : value) {
        c = static_cast<char>(
            std::toupper(static_cast<unsigned char>(c)));
    }
    return value;
}

bool tokenize(const std::string& line, std::vector<std::string>& tokens,
              std::string& error) {
    tokens.clear();
    std::size_t i = 0;
    while (i < line.size()) {
        while (i < line.size() &&
               std::isspace(static_cast<unsigned char>(line[i])) != 0) {
            ++i;
        }
        if (i == line.size()) {
            break;
        }
        if (line[i] == '#') {
            break;
        }

        std::string token;
        bool quoted = false;
        while (i < line.size()) {
            const char c = line[i];
            if (quoted) {
                if (c == '"') {
                    quoted = false;
                    ++i;
                    continue;
                }
                if (c == '\\' && i + 1 < line.size()) {
                    token.push_back(line[i + 1]);
                    i += 2;
                    continue;
                }
                token.push_back(c);
                ++i;
                continue;
            }
            if (std::isspace(static_cast<unsigned char>(c)) != 0) {
                break;
            }
            if (c == '"') {
                quoted = true;
                ++i;
                continue;
            }
            if (c == '\\' && i + 1 < line.size()) {
                token.push_back(line[i + 1]);
                i += 2;
                continue;
            }
            token.push_back(c);
            ++i;
        }
        if (quoted) {
            error = "unterminated quoted argument";
            return false;
        }
        tokens.push_back(std::move(token));
    }
    return true;
}

void append_reason_counts(std::string& out,
                          const std::array<std::uint64_t, 5>& counts) {
    out.push_back('{');
    bool first = true;
    for (std::uint8_t status = 1; status <= 4; ++status) {
        if (!first) {
            out.push_back(',');
        }
        first = false;
        gsb::json_key(out, gsb::reject_reason_name(status));
        gsb::json_u64(out, counts[status]);
    }
    out.push_back('}');
}

void append_frequency(std::string& out,
                      const std::vector<gsb::LabelFrequency>& frequency) {
    out.push_back('[');
    for (std::size_t i = 0; i < frequency.size(); ++i) {
        if (i != 0) {
            out.push_back(',');
        }
        out += "{\"label\":";
        gsb::json_u64(out, frequency[i].label);
        out += ",\"samples\":";
        gsb::json_u64(out, frequency[i].samples);
        out.push_back('}');
    }
    out.push_back(']');
}

std::string render_batch(const gsb::BatchInfo& batch) {
    std::string out;
    out += "{\"ok\":";
    out += batch.ok ? "true" : "false";
    out += ",\"cmd\":\"submit\",\"status\":";
    if (!batch.ok) {
        gsb::json_string(out, "error");
    } else if (batch.rejected != 0) {
        gsb::json_string(out, "partial");
    } else {
        gsb::json_string(out, "ok");
    }
    if (!batch.error.empty()) {
        gsb::json_key(out, "error");
        gsb::json_string(out, batch.error);
    }
    gsb::json_key(out, "batch_seq");
    gsb::json_u64(out, batch.batch_seq);
    gsb::json_key(out, "mode");
    gsb::json_string(out, batch.mode);
    gsb::json_key(out, "load_tier");
    gsb::json_string(out, batch.load_tier);
    gsb::json_key(out, "records");
    gsb::json_u64(out, batch.records);
    gsb::json_key(out, "accepted");
    gsb::json_u64(out, batch.accepted);
    gsb::json_key(out, "rejected");
    gsb::json_u64(out, batch.rejected);
    gsb::json_key(out, "encoded_points");
    gsb::json_u64(out, batch.encoded_points);
    gsb::json_key(out, "frequency");
    append_frequency(out, batch.frequency);
    out += ",\"padding\":{\"zero_points_ignored\":";
    gsb::json_u64(out, batch.padding_points_ignored);
    out += ",\"label_contributions\":0}";
    gsb::json_key(out, "rejected_by_reason");
    append_reason_counts(out, batch.rejected_by_reason);
    gsb::json_key(out, "files");
    out.push_back('[');
    for (std::size_t i = 0; i < batch.files.size(); ++i) {
        if (i != 0) {
            out.push_back(',');
        }
        const auto& file = batch.files[i];
        out += "{\"path\":";
        gsb::json_string(out, file.path);
        out += ",\"bytes\":";
        gsb::json_u64(out, file.bytes);
        out += ",\"records\":";
        gsb::json_u64(out, file.records);
        out += ",\"point_width\":";
        gsb::json_u64(out, file.point_width);
        out += ",\"points_per_sample\":";
        gsb::json_u64(out, file.points_per_sample);
        out.push_back('}');
    }
    out.push_back(']');

    gsb::json_key(out, "diagnostics");
    out += "{\"count\":";
    gsb::json_u64(out, batch.diagnostics.size());
    out += ",\"items\":[";
    for (std::size_t i = 0; i < batch.diagnostics.size(); ++i) {
        if (i != 0) {
            out.push_back(',');
        }
        const auto& item = batch.diagnostics[i];
        out += "{\"file_index\":";
        gsb::json_u64(out, item.file_index);
        out += ",\"path\":";
        if (item.file_index < batch.files.size()) {
            gsb::json_string(out, batch.files[item.file_index].path);
        } else {
            gsb::json_string(out, "");
        }
        out += ",\"record_index\":";
        gsb::json_u64(out, item.record_index);
        out += ",\"sample_id\":";
        gsb::json_u64(out, item.sample_id);
        out += ",\"label\":";
        gsb::json_u64(out, item.label);
        out += ",\"valid_points\":";
        gsb::json_u64(out, item.valid_points);
        out += ",\"reason\":";
        gsb::json_string(out, gsb::reject_reason_name(item.status));
        out += ",\"point_index\":";
        if (item.status == gsb::kStatusCounted ||
            item.status == gsb::kStatusPaddingNonzero ||
            item.status == gsb::kStatusInvalidPointLength) {
            gsb::json_u64(out, item.point_index);
        } else {
            out += "null";
        }
        out += ",\"counted\":false}";
    }
    out += "]}";

    gsb::json_key(out, "elapsed_us");
    gsb::json_u64(out, batch.elapsed_us);
    gsb::json_key(out, "rss_kib");
    gsb::json_u64(out, batch.rss_kib);
    gsb::json_key(out, "peak_rss_kib");
    gsb::json_u64(out, batch.peak_rss_kib);
    out.push_back('}');
    return out;
}

std::string render_snapshot(const gsb::Snapshot& snapshot) {
    std::string out;
    out += "{\"ok\":true,\"cmd\":\"snapshot\",\"batch_seq\":";
    gsb::json_u64(out, snapshot.batch_seq);
    out += ",\"batches\":";
    gsb::json_u64(out, snapshot.batches);
    out += ",\"label_count\":";
    gsb::json_u64(out, snapshot.label_count);
    out += ",\"records\":";
    gsb::json_u64(out, snapshot.records);
    out += ",\"total_samples\":";
    gsb::json_u64(out, snapshot.records);
    out += ",\"accepted\":";
    gsb::json_u64(out, snapshot.accepted);
    out += ",\"rejected\":";
    gsb::json_u64(out, snapshot.rejected);
    out += ",\"frequency\":[";
    for (std::size_t i = 0; i < snapshot.frequency.size(); ++i) {
        if (i != 0) {
            out.push_back(',');
        }
        out += "{\"label\":";
        gsb::json_u64(out, i);
        out += ",\"samples\":";
        gsb::json_u64(out, snapshot.frequency[i]);
        out.push_back('}');
    }
    out += "],\"character_distribution\":[";
    for (std::size_t i = 0; i < snapshot.frequency.size(); ++i) {
        if (i != 0) {
            out.push_back(',');
        }
        out += "{\"label\":";
        gsb::json_u64(out, i);
        out += ",\"count\":";
        gsb::json_u64(out, snapshot.frequency[i]);
        out += ",\"share\":";
        const double share = snapshot.accepted == 0
                                 ? 0.0
                                 : static_cast<double>(snapshot.frequency[i]) /
                                       static_cast<double>(snapshot.accepted);
        gsb::json_double(out, share, 8);
        out.push_back('}');
    }
    out += "],\"padding\":{\"zero_points_ignored\":";
    gsb::json_u64(out, snapshot.padding_points_ignored);
    out += ",\"label_contributions\":0}";
    gsb::json_key(out, "rejected_by_reason");
    append_reason_counts(out, snapshot.rejected_by_reason);
    gsb::json_key(out, "rss_kib");
    gsb::json_u64(out, snapshot.rss_kib);
    gsb::json_key(out, "peak_rss_kib");
    gsb::json_u64(out, snapshot.peak_rss_kib);
    out.push_back('}');
    return out;
}

void append_latency_summary(std::string& out,
                            const gsb::HistogramSummary& latency) {
    out += "{\"count\":";
    gsb::json_u64(out, latency.count);
    out += ",\"min_us\":";
    gsb::json_u64(out, latency.min_us);
    out += ",\"p50_us\":";
    gsb::json_u64(out, latency.p50_us);
    out += ",\"p95_us\":";
    gsb::json_u64(out, latency.p95_us);
    out += ",\"p99_us\":";
    gsb::json_u64(out, latency.p99_us);
    out += ",\"max_us\":";
    gsb::json_u64(out, latency.max_us);
    out += ",\"mean_us\":";
    gsb::json_double(out, latency.mean_us, 3);
    out.push_back('}');
}

void append_distribution(std::string& out,
                         const gsb::DistributionSummary& distribution) {
    out += "{\"latency\":";
    append_latency_summary(out, distribution.latency);
    out += ",\"peak_rss_kib\":";
    gsb::json_u64(out, distribution.peak_rss_kib);
    out.push_back('}');
}

std::string render_summary(const gsb::Summary& summary) {
    static constexpr std::array<const char*, 3> modes = {"single", "medium", "large"};
    static constexpr std::array<const char*, 3> tiers = {"small", "base", "extended"};

    std::string out;
    out += "{\"ok\":true,\"cmd\":\"summary\",\"batch_seq\":";
    gsb::json_u64(out, summary.batch_seq);
    out += ",\"batches\":";
    gsb::json_u64(out, summary.batches);
    out += ",\"retained_location_entries\":";
    gsb::json_u64(out, summary.retained_location_entries);
    out += ",\"latency\":{\"overall\":";
    append_latency_summary(out, summary.overall.latency);
    out += ",\"by_mode\":{";
    for (std::size_t i = 0; i < modes.size(); ++i) {
        if (i != 0) {
            out.push_back(',');
        }
        gsb::json_key(out, modes[i]);
        append_latency_summary(out, summary.by_mode[i].latency);
    }
    out += "},\"by_tier\":{";
    for (std::size_t i = 0; i < tiers.size(); ++i) {
        if (i != 0) {
            out.push_back(',');
        }
        gsb::json_key(out, tiers[i]);
        append_latency_summary(out, summary.by_tier[i].latency);
    }
    out += "}},\"memory\":{\"current_rss_kib\":";
    gsb::json_u64(out, summary.rss_kib);
    out += ",\"peak_rss_kib\":";
    gsb::json_u64(out, summary.peak_rss_kib);
    out += ",\"by_mode\":{";
    for (std::size_t i = 0; i < modes.size(); ++i) {
        if (i != 0) {
            out.push_back(',');
        }
        gsb::json_key(out, modes[i]);
        append_distribution(out, summary.by_mode[i]);
    }
    out += "},\"by_tier\":{";
    for (std::size_t i = 0; i < tiers.size(); ++i) {
        if (i != 0) {
            out.push_back(',');
        }
        gsb::json_key(out, tiers[i]);
        append_distribution(out, summary.by_tier[i]);
    }
    out += "}}}";
    return out;
}

std::string render_locate(const gsb::LocateResult& result) {
    std::string out;
    out += "{\"ok\":true,\"cmd\":\"locate\",\"batch_seq\":";
    gsb::json_u64(out, result.batch_seq);
    out += ",\"sample_id\":";
    gsb::json_u64(out, result.sample_id);
    out += ",\"total_found\":";
    gsb::json_u64(out, result.total_found);
    out += ",\"truncated\":";
    out += result.truncated ? "true" : "false";
    out += ",\"items\":[";
    for (std::size_t i = 0; i < result.items.size(); ++i) {
        if (i != 0) {
            out.push_back(',');
        }
        const auto& item = result.items[i];
        out += "{\"file_index\":";
        gsb::json_u64(out, item.file_index);
        out += ",\"path\":";
        gsb::json_string(out, item.path);
        out += ",\"record_index\":";
        gsb::json_u64(out, item.record_index);
        out += ",\"sample_id\":";
        gsb::json_u64(out, item.sample_id);
        out += ",\"label\":";
        gsb::json_u64(out, item.label);
        out += ",\"valid_points\":";
        gsb::json_u64(out, item.valid_points);
        out += ",\"status\":";
        gsb::json_string(out, gsb::reject_reason_name(item.status));
        out += ",\"counted\":";
        out += item.counted ? "true" : "false";
        out += ",\"counted_label\":";
        if (item.counted) {
            gsb::json_u64(out, item.label);
        } else {
            out += "null";
        }
        out += ",\"point_index\":";
        if (item.status == gsb::kStatusPaddingNonzero ||
            item.status == gsb::kStatusInvalidPointLength) {
            gsb::json_u64(out, item.point_index);
        } else {
            out += "null";
        }
        out.push_back('}');
    }
    out += "]}";
    return out;
}

std::string error_response(std::string_view command, const std::string& error) {
    std::string out = "{\"ok\":false,\"cmd\":";
    gsb::json_string(out, command);
    out += ",\"error\":";
    gsb::json_string(out, error);
    out.push_back('}');
    return out;
}

bool process_command(const std::string& line, gsb::Reducer& reducer,
                     std::string& response, bool& should_quit) {
    std::vector<std::string> tokens;
    std::string token_error;
    if (!tokenize(line, tokens, token_error)) {
        response = error_response("parse", token_error);
        return true;
    }
    if (tokens.empty() || tokens[0].empty() || tokens[0][0] == '#') {
        response.clear();
        return true;
    }

    const std::string command = upper(tokens[0]);
    should_quit = false;
    if (command == "SUBMIT") {
        if (tokens.size() < 2) {
            response = error_response("submit", "SUBMIT requires at least one path");
            return true;
        }
        std::vector<std::string> paths(tokens.begin() + 1, tokens.end());
        response = render_batch(reducer.submit(paths));
        return true;
    }
    if (command == "SNAPSHOT") {
        response = render_snapshot(reducer.snapshot());
        return true;
    }
    if (command == "SUMMARY") {
        response = render_summary(reducer.summary());
        return true;
    }
    if (command == "LOCATE" || command == "EXPLAIN") {
        if (tokens.size() < 2) {
            response = error_response("locate", "LOCATE requires a sample id");
            return true;
        }
        errno = 0;
        char* end = nullptr;
        const unsigned long long id =
            std::strtoull(tokens[1].c_str(), &end, 10);
        if (errno != 0 || end == tokens[1].c_str() || *end != '\0') {
            response = error_response("locate", "sample id is not a uint64");
            return true;
        }
        std::size_t limit = 64;
        if (tokens.size() >= 3) {
            errno = 0;
            const unsigned long long parsed =
                std::strtoull(tokens[2].c_str(), &end, 10);
            if (errno != 0 || end == tokens[2].c_str() || *end != '\0') {
                response = error_response("locate", "limit is not a uint64");
                return true;
            }
            limit = static_cast<std::size_t>(parsed);
        }
        response = render_locate(
            reducer.locate(static_cast<std::uint64_t>(id), limit));
        return true;
    }
    if (command == "RESET") {
        reducer.reset();
        response = "{\"ok\":true,\"cmd\":\"reset\"}";
        return true;
    }
    if (command == "PING") {
        response = "{\"ok\":true,\"cmd\":\"ping\"}";
        return true;
    }
    if (command == "QUIT" || command == "EXIT") {
        response = "{\"ok\":true,\"cmd\":\"quit\"}";
        should_quit = true;
        return true;
    }
    if (command == "HELP") {
        response =
            "{\"ok\":true,\"cmd\":\"help\",\"commands\":[\"SUBMIT\","
            "\"SNAPSHOT\",\"SUMMARY\",\"LOCATE\",\"RESET\",\"PING\",\"QUIT\"]}";
        return true;
    }
    response = error_response(command, "unknown command");
    return true;
}

bool write_line(FILE* out, const std::string& line) {
    if (!line.empty() &&
        std::fwrite(line.data(), 1, line.size(), out) != line.size()) {
        return false;
    }
    if (std::fputc('\n', out) == EOF) {
        return false;
    }
    return std::fflush(out) == 0;
}

void serve_stream(FILE* in, FILE* out, gsb::Reducer& reducer) {
    char* line = nullptr;
    std::size_t capacity = 0;
    while (true) {
        const ssize_t length = ::getline(&line, &capacity, in);
        if (length < 0) {
            break;
        }
        if (static_cast<std::size_t>(length) > kMaxCommandLine) {
            const std::string response =
                error_response("parse", "command line exceeds 1 MiB");
            if (!write_line(out, response)) {
                break;
            }
            continue;
        }
        std::string command_line(line, static_cast<std::size_t>(length));
        while (!command_line.empty() &&
               (command_line.back() == '\n' || command_line.back() == '\r')) {
            command_line.pop_back();
        }
        std::string response;
        bool should_quit = false;
        process_command(command_line, reducer, response, should_quit);
        if (!response.empty() && !write_line(out, response)) {
            break;
        }
        if (should_quit) {
            break;
        }
    }
    std::free(line);
}

int run_stdio_server(gsb::Reducer& reducer) {
    serve_stream(stdin, stdout, reducer);
    return 0;
}

int run_socket_server(const std::string& socket_path, gsb::Reducer& reducer) {
    if (socket_path.size() + 1 > sizeof(sockaddr_un::sun_path)) {
        std::cerr << "socket path is too long\n";
        return 2;
    }
    std::signal(SIGPIPE, SIG_IGN);
    const int server_fd = ::socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (server_fd < 0) {
        std::cerr << "socket: " << std::strerror(errno) << "\n";
        return 1;
    }

    (void)::unlink(socket_path.c_str());
    sockaddr_un address{};
    address.sun_family = AF_UNIX;
    std::memcpy(address.sun_path, socket_path.c_str(), socket_path.size() + 1);
    if (::bind(server_fd, reinterpret_cast<const sockaddr*>(&address),
               sizeof(address)) != 0) {
        std::cerr << "bind: " << std::strerror(errno) << "\n";
        ::close(server_fd);
        return 1;
    }
    (void)::chmod(socket_path.c_str(), 0660);
    if (::listen(server_fd, 16) != 0) {
        std::cerr << "listen: " << std::strerror(errno) << "\n";
        ::unlink(socket_path.c_str());
        ::close(server_fd);
        return 1;
    }

    std::cerr << "gsb_reducer listening on " << socket_path << "\n";
    while (true) {
        const int client = ::accept4(server_fd, nullptr, nullptr, SOCK_CLOEXEC);
        if (client < 0) {
            if (errno == EINTR) {
                continue;
            }
            std::cerr << "accept: " << std::strerror(errno) << "\n";
            break;
        }
        FILE* in = ::fdopen(::dup(client), "r");
        FILE* out = ::fdopen(::dup(client), "w");
        if (in == nullptr || out == nullptr) {
            if (in != nullptr) {
                std::fclose(in);
            }
            if (out != nullptr) {
                std::fclose(out);
            }
            ::close(client);
            continue;
        }
        serve_stream(in, out, reducer);
        std::fclose(in);
        std::fclose(out);
        ::close(client);
    }
    ::unlink(socket_path.c_str());
    ::close(server_fd);
    return 0;
}

bool parse_u64(const std::string& text, std::uint64_t& value) {
    if (text.empty() || text[0] == '-') {
        return false;
    }
    errno = 0;
    char* end = nullptr;
    const unsigned long long parsed = std::strtoull(text.c_str(), &end, 10);
    if (errno != 0 || end == text.c_str() || *end != '\0') {
        return false;
    }
    value = static_cast<std::uint64_t>(parsed);
    return true;
}

}  // namespace

int main(int argc, char** argv) {
    gsb::ReducerConfig config;
    bool server = false;
    bool include_snapshot = true;
    bool snapshot_explicit = false;
    bool pretty = false;
    std::string listen_path;
    std::vector<std::string> paths;

    for (int i = 1; i < argc; ++i) {
        const std::string arg = argv[i];
        auto next = [&](const char* name) -> const char* {
            if (i + 1 >= argc) {
                std::cerr << "missing value for " << name << "\n";
                std::exit(2);
            }
            return argv[++i];
        };
        if (arg == "--help" || arg == "-h") {
            print_help();
            return 0;
        } else if (arg == "--version") {
            std::cout << "gsb_reducer 1.0.0\n";
            return 0;
        } else if (arg == "--server") {
            server = true;
        } else if (arg == "--listen") {
            listen_path = next("--listen");
        } else if (arg == "--batch" || arg == "--input") {
            paths.emplace_back(next("--batch"));
        } else if (arg == "--snapshot") {
            include_snapshot = true;
            snapshot_explicit = true;
        } else if (arg == "--no-snapshot") {
            include_snapshot = false;
            snapshot_explicit = true;
        } else if (arg == "--pretty") {
            pretty = true;
        } else if (arg == "--max-labels") {
            std::uint64_t value = 0;
            if (!parse_u64(next("--max-labels"), value) ||
                value > std::numeric_limits<std::uint32_t>::max()) {
                std::cerr << "invalid --max-labels\n";
                return 2;
            }
            config.max_label_count = static_cast<std::uint32_t>(value);
        } else if (arg == "--buffer-mib") {
            std::uint64_t value = 0;
            if (!parse_u64(next("--buffer-mib"), value) || value == 0 ||
                value > 1024) {
                std::cerr << "invalid --buffer-mib\n";
                return 2;
            }
            config.io_buffer_bytes =
                static_cast<std::size_t>(value) * 1024U * 1024U;
        } else if (arg == "--compact") {
            pretty = false;
        } else if (!arg.empty() && arg[0] == '-') {
            std::cerr << "unknown option: " << arg << "\n";
            return 2;
        } else {
            paths.push_back(arg);
        }
    }

    gsb::Reducer reducer(config);
    if (!listen_path.empty()) {
        return run_socket_server(listen_path, reducer);
    }
    if (server) {
        return run_stdio_server(reducer);
    }
    if (paths.empty()) {
        std::cerr << "no input files; use --batch, positional paths, --server, "
                     "or --listen\n";
        return 2;
    }
    (void)snapshot_explicit;

    const gsb::BatchInfo batch = reducer.submit(paths);
    std::string combined = "{\"ok\":";
    combined += batch.ok ? "true" : "false";
    combined += ",\"cmd\":\"batch\",\"batch\":";
    combined += render_batch(batch);
    if (include_snapshot) {
        combined += ",\"snapshot\":";
        combined += render_snapshot(reducer.snapshot());
    }
    combined.push_back('}');

    if (!pretty) {
        std::cout << combined << '\n';
    } else {
        std::string formatted;
        int indent = 0;
        bool in_string = false;
        bool escaped = false;
        for (const char c : combined) {
            if (in_string) {
                formatted.push_back(c);
                if (escaped) {
                    escaped = false;
                } else if (c == '\\') {
                    escaped = true;
                } else if (c == '"') {
                    in_string = false;
                }
                continue;
            }
            if (c == '"') {
                in_string = true;
                formatted.push_back(c);
            } else if (c == '{' || c == '[') {
                formatted.push_back(c);
                formatted.push_back('\n');
                ++indent;
                formatted.append(static_cast<std::size_t>(indent) * 2, ' ');
            } else if (c == '}' || c == ']') {
                formatted.push_back('\n');
                --indent;
                formatted.append(static_cast<std::size_t>(indent) * 2, ' ');
                formatted.push_back(c);
            } else if (c == ',') {
                formatted.push_back(c);
                formatted.push_back('\n');
                formatted.append(static_cast<std::size_t>(indent) * 2, ' ');
            } else if (c == ':') {
                formatted += ": ";
            } else {
                formatted.push_back(c);
            }
        }
        std::cout << formatted << '\n';
    }
    return batch.ok ? 0 : 1;
}
