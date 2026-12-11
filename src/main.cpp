#include "ink/kernel.hpp"
#include "ink/report.hpp"

#include <algorithm>
#include <cerrno>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <iostream>
#include <limits>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

namespace {

struct Options {
    std::string command;
    std::string input;
    std::string ledger;
    std::string returns;
    std::string ingest;
    std::string chunk_plan;
    std::uint64_t chunk_size = 16 * 1024;
    bool whole = false;
    bool include_chunks = false;
    bool bench = false;
    bool quiet = false;
    ink::Budgets budgets;
};

void usage(std::ostream& out) {
    out <<
        "inkernel - chunk-invariant nested print-notification admission kernel\n"
        "\n"
        "Usage:\n"
        "  inkernel analyze <stream.ink> --ledger <ledger.json> [options]\n"
        "  inkernel bench   <stream.ink> [options]\n"
        "\n"
        "Input selection:\n"
        "  --whole                 feed the full file as one chunk (reference run)\n"
        "  --bytewise              feed one byte per chunk\n"
        "  --chunk-size <bytes>    fixed chunk size (default 16384)\n"
        "  --chunk-plan <file>     one decimal chunk size per line\n"
        "\n"
        "Budgets:\n"
        "  --max-depth <n>                 default 12\n"
        "  --max-members <n>               default 24 per object\n"
        "  --max-expanded-bytes <n>        default 4096\n"
        "  --max-frame-bytes <n>           default 262144\n"
        "\n"
        "Output:\n"
        "  --ledger <path>         full machine-readable ledger\n"
        "  --returns <path>        JSONL evidence for return-for-resend records\n"
        "  --ingest <path>         JSONL list of direct-ingest records\n"
        "  --chunks                include per-chunk metrics in ledger\n"
        "  --quiet                 do not print the final summary\n"
        "\n"
        "The wire format and field semantics are documented in docs/protocol.md.\n";
}

bool require_value(int argc, char** argv, int& index, std::string& target) {
    if (index + 1 >= argc) {
        std::cerr << "missing value for " << argv[index] << '\n';
        return false;
    }
    target = argv[++index];
    return true;
}

bool parse_u64(std::string_view text, std::uint64_t& value) {
    if (text.empty()) {
        return false;
    }
    std::uint64_t result = 0;
    for (char c : text) {
        if (c < '0' || c > '9') {
            return false;
        }
        const std::uint64_t digit = static_cast<std::uint64_t>(c - '0');
        if (result > (std::numeric_limits<std::uint64_t>::max() - digit) / 10) {
            return false;
        }
        result = result * 10 + digit;
    }
    value = result;
    return true;
}

std::optional<Options> parse_options(int argc, char** argv) {
    Options options;
    if (argc < 2) {
        usage(std::cerr);
        return std::nullopt;
    }
    options.command = argv[1];
    if (options.command == "--help" || options.command == "-h" ||
        options.command == "help") {
        usage(std::cout);
        return std::nullopt;
    }
    if (options.command != "analyze" && options.command != "bench") {
        std::cerr << "unknown command: " << options.command << '\n';
        usage(std::cerr);
        return std::nullopt;
    }

    for (int i = 2; i < argc; ++i) {
        const std::string arg = argv[i];
        if (arg == "--whole") {
            options.whole = true;
        } else if (arg == "--bytewise") {
            options.chunk_size = 1;
        } else if (arg == "--chunks") {
            options.include_chunks = true;
        } else if (arg == "--quiet") {
            options.quiet = true;
        } else if (arg == "--bench") {
            options.bench = true;
        } else if (arg == "--ledger") {
            if (!require_value(argc, argv, i, options.ledger)) {
                return std::nullopt;
            }
        } else if (arg == "--returns") {
            if (!require_value(argc, argv, i, options.returns)) {
                return std::nullopt;
            }
        } else if (arg == "--ingest") {
            if (!require_value(argc, argv, i, options.ingest)) {
                return std::nullopt;
            }
        } else if (arg == "--chunk-plan") {
            if (!require_value(argc, argv, i, options.chunk_plan)) {
                return std::nullopt;
            }
        } else if (arg == "--chunk-size") {
            std::string value;
            if (!require_value(argc, argv, i, value) ||
                !parse_u64(value, options.chunk_size) || options.chunk_size == 0) {
                std::cerr << "invalid --chunk-size\n";
                return std::nullopt;
            }
        } else if (arg == "--max-depth") {
            std::string value;
            std::uint64_t parsed = 0;
            if (!require_value(argc, argv, i, value) || !parse_u64(value, parsed) ||
                parsed > std::numeric_limits<std::uint32_t>::max()) {
                std::cerr << "invalid --max-depth\n";
                return std::nullopt;
            }
            options.budgets.max_depth = static_cast<std::uint32_t>(parsed);
        } else if (arg == "--max-members") {
            std::string value;
            std::uint64_t parsed = 0;
            if (!require_value(argc, argv, i, value) || !parse_u64(value, parsed) ||
                parsed > std::numeric_limits<std::uint32_t>::max()) {
                std::cerr << "invalid --max-members\n";
                return std::nullopt;
            }
            options.budgets.max_members_per_object =
                static_cast<std::uint32_t>(parsed);
        } else if (arg == "--max-expanded-bytes") {
            std::string value;
            if (!require_value(argc, argv, i, value)) {
                return std::nullopt;
            }
            std::uint64_t parsed = 0;
            if (!parse_u64(value, parsed)) {
                std::cerr << "invalid --max-expanded-bytes\n";
                return std::nullopt;
            }
            options.budgets.max_expanded_bytes = parsed;
        } else if (arg == "--max-frame-bytes") {
            std::string value;
            std::uint64_t parsed = 0;
            if (!require_value(argc, argv, i, value) || !parse_u64(value, parsed) ||
                parsed < ink::kFrameHeaderSize ||
                parsed > std::numeric_limits<std::uint32_t>::max()) {
                std::cerr << "invalid --max-frame-bytes\n";
                return std::nullopt;
            }
            options.budgets.max_frame_bytes = static_cast<std::uint32_t>(parsed);
        } else if (arg == "--help" || arg == "-h") {
            usage(std::cout);
            return std::nullopt;
        } else if (!arg.empty() && arg[0] == '-') {
            std::cerr << "unknown option: " << arg << '\n';
            return std::nullopt;
        } else if (options.input.empty()) {
            options.input = arg;
        } else {
            std::cerr << "unexpected argument: " << arg << '\n';
            return std::nullopt;
        }
    }

    if (options.input.empty()) {
        std::cerr << "missing input stream path\n";
        return std::nullopt;
    }
    if (options.command == "analyze" && options.ledger.empty()) {
        std::cerr << "analyze requires --ledger\n";
        return std::nullopt;
    }
    return options;
}

bool load_chunk_plan(const std::string& path, std::vector<std::uint64_t>& sizes) {
    std::ifstream input(path);
    if (!input) {
        std::cerr << "cannot open chunk plan: " << path << '\n';
        return false;
    }
    std::string line;
    while (std::getline(input, line)) {
        const std::size_t comment = line.find('#');
        if (comment != std::string::npos) {
            line.resize(comment);
        }
        const std::size_t begin = line.find_first_not_of(" \t\r\n");
        if (begin == std::string::npos) {
            continue;
        }
        const std::size_t end = line.find_last_not_of(" \t\r\n");
        const std::string token = line.substr(begin, end - begin + 1);
        std::uint64_t size = 0;
        if (!parse_u64(token, size) || size == 0) {
            std::cerr << "invalid chunk size in plan: " << token << '\n';
            return false;
        }
        sizes.push_back(size);
    }
    return true;
}

bool feed_file(ink::Session& session, const Options& options) {
    std::ifstream input(options.input, std::ios::binary);
    if (!input) {
        std::cerr << "cannot open input stream: " << options.input
                  << " (" << std::strerror(errno) << ")\n";
        return false;
    }
    input.seekg(0, std::ios::end);
    const std::streamoff stream_length = input.tellg();
    input.seekg(0, std::ios::beg);
    if (stream_length > 0) {
        const std::size_t estimate =
            static_cast<std::size_t>(stream_length / 560) + 32;
        session.reserve_notifications(estimate);
    }

    if (options.whole) {
        const std::streamoff length = stream_length;
        if (length < 0) {
            std::cerr << "cannot size input stream\n";
            return false;
        }
        input.seekg(0, std::ios::beg);
        std::string bytes(static_cast<std::size_t>(length), '\0');
        if (length > 0) {
            input.read(bytes.data(), length);
        }
        if (!input && !input.eof()) {
            std::cerr << "read error on input stream\n";
            return false;
        }
        session.feed_owned(std::move(bytes));
        return true;
    }

    if (options.chunk_plan.empty() && options.chunk_size == 1) {
        std::vector<char> bytes(1024 * 1024);
        while (input) {
            input.read(bytes.data(), static_cast<std::streamsize>(bytes.size()));
            const std::streamsize got = input.gcount();
            if (got <= 0) {
                break;
            }
            const std::size_t count = static_cast<std::size_t>(got);
            for (std::size_t index = 0; index < count; ++index) {
                session.feed(std::string_view(bytes.data() + index, 1));
            }
            if (count < bytes.size()) {
                break;
            }
        }
        if (input.bad()) {
            std::cerr << "read error on input stream\n";
            return false;
        }
        return true;
    }

    std::vector<std::uint64_t> plan;
    if (!options.chunk_plan.empty()) {
        if (!load_chunk_plan(options.chunk_plan, plan)) {
            return false;
        }
    }

    std::vector<char> buffer(static_cast<std::size_t>(
        std::min<std::uint64_t>(std::max<std::uint64_t>(
                                    options.chunk_size, 4096),
                                1024 * 1024)));
    std::size_t plan_index = 0;
    while (input) {
        const std::uint64_t requested =
            plan.empty() ? options.chunk_size
                         : plan[std::min(plan_index, plan.size() - 1)];
        if (!plan.empty() && plan_index < plan.size()) {
            ++plan_index;
        }
        const std::size_t to_read = static_cast<std::size_t>(
            std::min<std::uint64_t>(requested, buffer.size()));
        input.read(buffer.data(), static_cast<std::streamsize>(to_read));
        const std::streamsize got = input.gcount();
        if (got <= 0) {
            break;
        }
        session.feed(std::string_view(buffer.data(), static_cast<std::size_t>(got)));
        if (static_cast<std::size_t>(got) < to_read) {
            break;
        }
    }
    if (input.bad()) {
        std::cerr << "read error on input stream\n";
        return false;
    }
    return true;
}

void print_summary(const ink::SessionResult& result) {
    const double seconds =
        result.elapsed_ns == 0
            ? 0.0
            : static_cast<double>(result.elapsed_ns) / 1'000'000'000.0;
    const double mib = static_cast<double>(result.summary.stream_bytes) /
                       (1024.0 * 1024.0);
    const double throughput = seconds > 0.0 ? mib / seconds : 0.0;
    const double p99_ms =
        static_cast<double>(result.chunk_stats.p99_ns) / 1'000'000.0;
    const double max_ms =
        static_cast<double>(result.chunk_stats.max_ns) / 1'000'000.0;

    std::cout << "notifications=" << result.summary.notification_count
              << " ingest=" << result.summary.direct_ingest
              << " return=" << result.summary.return_for_resend
              << " bytes=" << result.summary.stream_bytes
              << " throughput=" << throughput << " MiB/s"
              << " peak_rss=" << result.peak_rss_kib << " KiB"
              << " chunk_p99=" << p99_ms << " ms"
              << " chunk_max=" << max_ms << " ms\n";
}

}  // namespace

int main(int argc, char** argv) {
    const auto parsed = parse_options(argc, argv);
    if (!parsed) {
        return argc > 1 && (std::string(argv[1]) == "--help" ||
                            std::string(argv[1]) == "-h")
                   ? 0
                   : 2;
    }
    const Options& options = *parsed;

    const std::uint64_t start = ink::monotonic_ns();
    ink::Session session(options.budgets, options.include_chunks);
    if (!feed_file(session, options)) {
        return 2;
    }
    session.finish();
    const std::uint64_t end = ink::monotonic_ns();
    ink::SessionResult& result = session.result();
    result.elapsed_ns = end - start;
    result.peak_rss_kib = ink::peak_rss_kib();

    if (!options.ledger.empty()) {
        std::ofstream ledger(options.ledger, std::ios::binary);
        if (!ledger) {
            std::cerr << "cannot open ledger output: " << options.ledger << '\n';
            return 2;
        }
        ink::write_ledger_json(ledger, result, options.input,
                               options.include_chunks);
    }
    if (!options.returns.empty()) {
        std::ofstream returns(options.returns, std::ios::binary);
        if (!returns) {
            std::cerr << "cannot open returns output: " << options.returns << '\n';
            return 2;
        }
        ink::write_return_jsonl(returns, result);
    }
    if (!options.ingest.empty()) {
        std::ofstream ingest(options.ingest, std::ios::binary);
        if (!ingest) {
            std::cerr << "cannot open ingest output: " << options.ingest << '\n';
            return 2;
        }
        ink::write_ingest_jsonl(ingest, result);
    }

    if (!options.quiet) {
        print_summary(result);
    }
    return 0;
}
