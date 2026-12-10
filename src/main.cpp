#include "gsb/compensation.hpp"

#include <charconv>
#include <cmath>
#include <iostream>
#include <optional>
#include <string>

namespace {

void usage() {
    std::cout
        << "gsb_compensate --config <campaign.ini> [options]\n"
        << "  --observations <csv>       override [input].observations\n"
        << "  --reference <csv>          override [input].reference\n"
        << "  --output <json>            override [output].json\n"
        << "  --ledger-csv <csv>         also write the per-interval ledger as CSV\n"
        << "  --baseline-time-ms <ms>    measured sequential-baseline elapsed time\n"
        << "  --require-publish          exit 3 unless every acceptance gate passes\n"
        << "  --help\n\n"
        << "The JSON result is written even when the publication decision is withhold.\n";
}

bool parseDoubleArg(const std::string& text, double& value) {
    try {
        std::size_t used = 0;
        value = std::stod(text, &used);
        return used == text.size() && std::isfinite(value);
    } catch (const std::exception&) {
        return false;
    }
}

}  // namespace

int main(int argc, char** argv) {
    std::string config_path;
    std::string observations;
    std::string reference;
    std::string output;
    std::string ledger_csv;
    std::optional<double> baseline_ms;
    bool require_publish = false;

    for (int i = 1; i < argc; ++i) {
        const std::string arg = argv[i];
        auto next = [&](std::string& target) {
            if (i + 1 >= argc) {
                std::cerr << "missing value after " << arg << '\n';
                return false;
            }
            target = argv[++i];
            return true;
        };
        if (arg == "--help" || arg == "-h") {
            usage();
            return 0;
        } else if (arg == "--config") {
            if (!next(config_path)) return 2;
        } else if (arg == "--observations") {
            if (!next(observations)) return 2;
        } else if (arg == "--reference") {
            if (!next(reference)) return 2;
        } else if (arg == "--output") {
            if (!next(output)) return 2;
        } else if (arg == "--ledger-csv") {
            if (!next(ledger_csv)) return 2;
        } else if (arg == "--require-publish") {
            require_publish = true;
        } else if (arg == "--baseline-time-ms") {
            std::string value;
            if (!next(value)) return 2;
            double parsed = 0.0;
            if (!parseDoubleArg(value, parsed) || parsed <= 0.0) {
                std::cerr << "invalid --baseline-time-ms: " << value << '\n';
                return 2;
            }
            baseline_ms = parsed;
        } else {
            std::cerr << "unknown option: " << arg << '\n';
            usage();
            return 2;
        }
    }
    if (config_path.empty()) {
        std::cerr << "--config is required\n";
        usage();
        return 2;
    }

    auto loaded = gsb::loadConfig(config_path);
    if (!loaded.ok) {
        std::cerr << loaded.error << '\n';
        return 2;
    }
    auto config = loaded.config;
    if (!observations.empty()) config.observations_path = observations;
    if (!reference.empty()) config.reference_path = reference;
    if (!output.empty()) config.output_path = output;
    if (!ledger_csv.empty()) config.ledger_csv_path = ledger_csv;

    gsb::RunOptions options;
    options.output_json = config.output_path;
    options.ledger_csv = config.ledger_csv_path;
    options.baseline_time_ms = baseline_ms;

    std::string error;
    const auto report = gsb::runCampaign(config, options, error);
    if (!error.empty()) {
        std::cerr << error << '\n';
        return 1;
    }

    std::cout << "decision=" << report.publication_decision
              << " copies=" << report.copies.size()
              << " drift=" << report.drift_relative_range
              << " quantile=" << report.max_quantile_relative_deviation
              << " tail=" << report.max_tail_relative_deviation
              << " correction=" << report.tail_correction_fraction
              << " elapsed_ms=" << report.performance.elapsed_ms
              << " peak_rss_bytes=" << report.performance.peak_rss_bytes
              << '\n';
    if (!report.publication_reasons.empty()) {
        std::cout << "withhold_reasons=";
        for (std::size_t i = 0; i < report.publication_reasons.size(); ++i) {
            if (i != 0) std::cout << ',';
            std::cout << report.publication_reasons[i];
        }
        std::cout << '\n';
    }
    if (require_publish && !report.published) {
        return 3;
    }
    return 0;
}
