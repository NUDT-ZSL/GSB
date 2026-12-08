#include <chrono>
#include <cstdint>
#include <algorithm>
#include <filesystem>
#include <fstream>
#include <memory>
#include <iostream>
#include <string>
#include <vector>

#include "gsb/AccountJson.h"
#include "gsb/Batch.h"
#include "gsb/Compare.h"
#include "gsb/Decoder.h"
#include "gsb/Generator.h"
#include "gsb/SelfTest.h"
#include "gsb/SummaryJson.h"
#include "gsb/TruthJson.h"

#if defined(__linux__)
#include <sys/resource.h>
#endif

namespace {

std::string optionValue(const std::vector<std::string>& args, const std::string& name,
                        const std::string& defaultValue = "") {
    for (std::size_t i = 0; i < args.size(); ++i) {
        if (args[i] == name && i + 1 < args.size()) return args[i + 1];
    }
    return defaultValue;
}

bool hasOption(const std::vector<std::string>& args, const std::string& name) {
    for (const std::string& argument : args) if (argument == name) return true;
    return false;
}

long peakRssKb() {
#if defined(__linux__)
    struct rusage usage {};
    getrusage(RUSAGE_SELF, &usage);
    return static_cast<long>(usage.ru_maxrss);
#else
    return 0;
#endif
}

void printUsage() {
    std::cout <<
        "GSB weave archive kernel\n"
        "Usage:\n"
        "  gsb_tool selftest\n"
        "  gsb_tool generate --profile <name|suite> --out <dir> [--seed 20261209]\n"
        "  gsb_tool decode --archive <archive.gsb> --account <account.jsonl> [--summary <summary.json>]\n"
        "  gsb_tool compare --truth <truth.json> --account <account.jsonl> [--summary <summary.json>] "
        "[--report <report.json>] [--text <comparison.txt>]\n"
        "  gsb_tool perf-check --clean-summary <json> --malformed-summary <json> "
        "--pressure-summary <json> --malformed-truth <truth.json> --pressure-truth <truth.json>\n"
        "Profiles: demo empty-frame single-frame baseline alignment bitfault index-context "
        "resync perf-clean perf-malformed pressure50 suite\n";
}

int runGenerate(const std::vector<std::string>& args) {
    const std::string profile = optionValue(args, "--profile", "demo");
    const std::string output = optionValue(args, "--out", "work/generated");
    const std::uint64_t seed = static_cast<std::uint64_t>(
        std::stoull(optionValue(args, "--seed", "20261209")));

    if (profile == "suite") {
        gsb::generateSuite(output, seed);
        std::cout << "generated validation suite under " << output << " seed=" << seed << "\n";
    } else {
        gsb::ProfileSpec spec = gsb::profileByName(profile);
        gsb::generateProfile(spec, output, seed);
        const std::string archive = (std::filesystem::path(output) / "archive.gsb").string();
        const std::string truth = (std::filesystem::path(output) / "truth.json").string();
        std::cout << "generated profile=" << profile << " seed=" << seed << "\n";
        std::cout << "archive=" << archive << " bytes=" << gsb::fileSize(archive) << "\n";
        std::cout << "truth=" << truth << "\n";
    }
    return 0;
}

int runDecode(const std::vector<std::string>& args) {
    const std::string archive = optionValue(args, "--archive");
    const std::string accountPath = optionValue(args, "--account");
    const std::string summaryPath = optionValue(args, "--summary");
    if (archive.empty() || accountPath.empty()) {
        printUsage();
        return 2;
    }

    std::ofstream accountOutput(accountPath, std::ios::binary | std::ios::trunc);
    if (!accountOutput) throw std::runtime_error("cannot write account: " + accountPath);

    gsb::DecodeOptions options;
    gsb::DecodeSummary summary;
    const auto started = std::chrono::steady_clock::now();
    summary = gsb::decodeArchive(archive, options, [&](const gsb::FrameAccount& frame) {
        gsb::FrameAccount mutableFrame = frame;
        accountOutput << gsb::accountJsonLine(mutableFrame);
    });
    const auto finished = std::chrono::steady_clock::now();
    summary.elapsed_ns = static_cast<std::uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(finished - started).count());
    summary.peak_rss_kb = peakRssKb();
    accountOutput.close();

    if (!summaryPath.empty()) {
        std::ofstream summaryOutput(summaryPath, std::ios::binary | std::ios::trunc);
        if (!summaryOutput) throw std::runtime_error("cannot write summary: " + summaryPath);
        summaryOutput << gsb::decodeSummaryToJson(summary).dump(2) << '\n';
    }

    std::cout << "decoded=" << archive << " frames=" << summary.frame_count
              << " recovered=" << summary.recovered_frames
              << " unrecoverable=" << summary.unrecoverable_frames
              << " corrected=" << summary.bit_corrected_frames
              << " ext_mismatch=" << summary.extension_mismatch_frames
              << " resync_events=" << summary.resync_events.size()
              << " elapsed_ms=" << static_cast<double>(summary.elapsed_ns) / 1'000'000.0
              << " peak_rss_kb=" << summary.peak_rss_kb << "\n";
    std::cout << "account=" << accountPath << "\n";
    return 0;
}

int runCompare(const std::vector<std::string>& args) {
    const std::string truthPath = optionValue(args, "--truth");
    const std::string accountPath = optionValue(args, "--account");
    const std::string summaryPath = optionValue(args, "--summary");
    const std::string reportPath = optionValue(args, "--report");
    const std::string textPath = optionValue(args, "--text");
    if (truthPath.empty() || accountPath.empty()) {
        printUsage();
        return 2;
    }

    const gsb::TruthManifest truth = gsb::loadTruthManifest(truthPath);
    const std::vector<gsb::FrameAccount> accounts = gsb::loadAccountJsonl(accountPath);
    std::unique_ptr<gsb::DecodeSummary> summary;
    if (!summaryPath.empty()) {
        summary = std::make_unique<gsb::DecodeSummary>(gsb::loadDecodeSummary(summaryPath));
    }
    const gsb::ComparisonReport report =
        gsb::compareManifests(truth, accounts, summary.get());

    if (!reportPath.empty()) {
        std::ofstream output(reportPath, std::ios::binary | std::ios::trunc);
        output << report.toJson().dump(2) << '\n';
    }
    if (!textPath.empty()) {
        std::ofstream output(textPath, std::ios::binary | std::ios::trunc);
        output << gsb::buildComparisonText(truth, accounts, report);
    }

    std::cout << report.summaryLine() << "\n";
    if (!textPath.empty()) std::cout << "comparison_text=" << textPath << "\n";
    if (!reportPath.empty()) std::cout << "report_json=" << reportPath << "\n";
    return report.pass ? 0 : 1;
}

std::uint32_t countMalformedFrames(const gsb::TruthManifest& truth) {
    std::uint32_t count = 0;
    for (const gsb::FrameAccount& frame : truth.frames) {
        if (frame.extension.length_mismatch || !frame.bit_errors.empty() || !frame.recoverable) {
            ++count;
        }
    }
    return count;
}

int runPerfCheck(const std::vector<std::string>& args) {
    const gsb::DecodeSummary clean =
        gsb::loadDecodeSummary(optionValue(args, "--clean-summary"));
    const gsb::DecodeSummary malformed =
        gsb::loadDecodeSummary(optionValue(args, "--malformed-summary"));
    const gsb::DecodeSummary pressure =
        gsb::loadDecodeSummary(optionValue(args, "--pressure-summary"));
    const gsb::TruthManifest malformedTruth =
        gsb::loadTruthManifest(optionValue(args, "--malformed-truth"));
    const gsb::TruthManifest pressureTruth =
        gsb::loadTruthManifest(optionValue(args, "--pressure-truth"));

    const double cleanMs = static_cast<double>(clean.elapsed_ns) / 1'000'000.0;
    const double malformedMs = static_cast<double>(malformed.elapsed_ns) / 1'000'000.0;
    const double pressureMs = static_cast<double>(pressure.elapsed_ns) / 1'000'000.0;
    const double timeRatio = malformedMs / std::max(1.0, cleanMs);
    const double malformedRate =
        static_cast<double>(countMalformedFrames(malformedTruth)) / malformedTruth.frame_count;
    const double pressureRate =
        static_cast<double>(countMalformedFrames(pressureTruth)) / pressureTruth.frame_count;
    const double rssGrowth = static_cast<double>(pressure.peak_rss_kb) /
                             static_cast<double>(std::max<long>(1, malformed.peak_rss_kb));

    bool pass = true;
    auto check = [&](bool condition, const std::string& message) {
        std::cout << (condition ? "PASS " : "FAIL ") << message << "\n";
        pass = pass && condition;
    };

    check(clean.file_bytes >= 200ULL * 1024ULL * 1024ULL,
          "clean archive >=200 MiB bytes=" + std::to_string(clean.file_bytes));
    check(malformed.file_bytes >= 200ULL * 1024ULL * 1024ULL,
          "malformed archive >=200 MiB bytes=" + std::to_string(malformed.file_bytes));
    check(malformed.frame_count >= 300, "malformed batch >=300 frames");
    check(malformedRate >= 0.25,
          "malformed ratio >=25% ratio=" + std::to_string(malformedRate));
    check(timeRatio <= 3.0,
          "decode time ratio malformed/clean <=3 ratio=" + std::to_string(timeRatio) +
          " clean_ms=" + std::to_string(cleanMs) + " malformed_ms=" + std::to_string(malformedMs));
    check(malformed.peak_rss_kb <= 512L * 1024L,
          "malformed peak RSS <=512 MiB rss_kb=" + std::to_string(malformed.peak_rss_kb));
    check(pressure.frame_count != malformed.frame_count, "pressure changed frame scale");
    check(pressureRate >= 0.50, "pressure malformed ratio >=50% ratio=" + std::to_string(pressureRate));
    check(rssGrowth <= 1.30,
          "pressure RSS growth <=30% growth=" + std::to_string(rssGrowth) +
          " pressure_rss_kb=" + std::to_string(pressure.peak_rss_kb) +
          " malformed_rss_kb=" + std::to_string(malformed.peak_rss_kb));
    std::cout << "pressure_ms=" << pressureMs << "\n";
    return pass ? 0 : 1;
}

}  // namespace

int main(int argc, char** argv) {
    try {
        std::vector<std::string> arguments;
        for (int i = 1; i < argc; ++i) arguments.emplace_back(argv[i]);
        if (arguments.empty() || hasOption(arguments, "--help") || hasOption(arguments, "-h")) {
            printUsage();
            return arguments.empty() ? 0 : 0;
        }
        const std::string command = arguments.front();
        std::vector<std::string> rest(arguments.begin() + 1, arguments.end());
        if (command == "selftest") return gsb::runSelfTest();
        if (command == "generate") return runGenerate(rest);
        if (command == "decode") return runDecode(rest);
        if (command == "compare") return runCompare(rest);
        if (command == "perf-check") return runPerfCheck(rest);
        std::cerr << "unknown command: " << command << "\n";
        printUsage();
        return 2;
    } catch (const std::exception& error) {
        std::cerr << "error: " << error.what() << "\n";
        return 2;
    }
}
