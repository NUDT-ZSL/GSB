#include "gsb/compensation.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <map>
#include <set>
#include <sstream>
#include <string>
#include <vector>

namespace {

struct CopyDefinition {
    std::string id;
    std::vector<double> lengths;
    std::vector<double> boundaries;
};

struct GeneratedRow {
    std::size_t copy_index = 0;
    double start_s = 0.0;
    double end_s = 0.0;
    double exposure_s = 0.0;
    std::int64_t latent_count = 0;
};

std::uint64_t mix(std::uint64_t x) {
    x += 0x9e3779b97f4a7c15ULL;
    x = (x ^ (x >> 30U)) * 0xbf58476d1ce4e5b9ULL;
    x = (x ^ (x >> 27U)) * 0x94d049bb133111ebULL;
    return x ^ (x >> 31U);
}

double uniform01(std::uint64_t key) {
    const std::uint64_t value = mix(key);
    return static_cast<double>(value >> 11U)
        * (1.0 / 9007199254740992.0);
}

std::int64_t poissonQuantile(double mean, double probability) {
    if (!(mean > 0.0)) {
        return 0;
    }
    if (probability <= 0.0) {
        return 0;
    }
    double term = std::exp(-mean);
    double cdf = term;
    std::int64_t count = 0;
    while (cdf < probability && count < 1000000) {
        ++count;
        term *= mean / static_cast<double>(count);
        cdf += term;
    }
    return count;
}

double formatValue(double value) {
    std::ostringstream out;
    out << std::setprecision(12) << value;
    return std::stod(out.str());
}

std::string formatText(double value) {
    std::ostringstream out;
    out << std::setprecision(12) << value;
    return out.str();
}

std::vector<GeneratedRow> generateCopy(const CopyDefinition& copy,
                                       std::size_t copy_index,
                                       double rate,
                                       std::uint64_t seed,
                                       std::set<std::int64_t>& exposure_keys) {
    std::vector<GeneratedRow> rows;
    std::uint64_t sequence = seed;
    for (std::size_t segment = 0; segment + 1 < copy.boundaries.size(); ++segment) {
        double position = copy.boundaries[segment];
        const double end = copy.boundaries[segment + 1];
        std::size_t pattern = 0;
        while (position < end - 1e-9) {
            const double requested = copy.lengths[pattern % copy.lengths.size()];
            const double duration = std::min(requested, end - position);
            if (!(duration > 1e-9)) {
                break;
            }
            GeneratedRow row;
            row.copy_index = copy_index;
            row.start_s = formatValue(position);
            row.end_s = formatValue(position + duration);
            row.exposure_s = formatValue(duration);
            row.latent_count = poissonQuantile(
                rate * duration, uniform01(sequence ^ (pattern * 0x9e3779b97f4a7c15ULL)));
            ++sequence;
            rows.push_back(row);
            position += duration;
            ++pattern;
        }
    }
    if (!rows.empty()) {
        rows.back().end_s = copy.boundaries.back();
    }

    double target = rate * (copy.boundaries.back() - copy.boundaries.front());
    std::int64_t target_count = static_cast<std::int64_t>(std::llround(target));
    std::int64_t current = 0;
    for (const auto& row : rows) {
        current += row.latent_count;
    }
    std::int64_t difference = target_count - current;
    if (difference > 0) {
        for (std::int64_t i = 0; i < difference && !rows.empty(); ++i) {
            const std::size_t index = static_cast<std::size_t>(
                mix(seed + static_cast<std::uint64_t>(i) * 17ULL) % rows.size());
            ++rows[index].latent_count;
        }
    } else {
        for (std::int64_t i = 0; i < -difference && !rows.empty(); ++i) {
            const std::size_t index = static_cast<std::size_t>(
                mix(seed + static_cast<std::uint64_t>(i) * 19ULL) % rows.size());
            if (rows[index].latent_count > 0) {
                --rows[index].latent_count;
            }
        }
    }
    for (const auto& row : rows) {
        exposure_keys.insert(static_cast<std::int64_t>(
            std::llround(row.exposure_s * 1e9)));
    }
    return rows;
}

std::vector<std::int64_t> generateReferenceCounts(double rate, double exposure,
                                                   int count,
                                                   std::uint64_t seed) {
    std::vector<std::int64_t> values;
    values.reserve(static_cast<std::size_t>(count));
    for (int i = 0; i < count; ++i) {
        values.push_back(poissonQuantile(
            rate * exposure,
            uniform01(seed + static_cast<std::uint64_t>(i) * 0x9e3779b97f4a7c15ULL)));
    }
    const std::int64_t target = static_cast<std::int64_t>(
        std::llround(rate * exposure * static_cast<double>(count)));
    std::int64_t current = 0;
    for (const auto value : values) current += value;
    std::int64_t difference = target - current;
    if (difference > 0) {
        for (std::int64_t i = 0; i < difference && !values.empty(); ++i) {
            ++values[static_cast<std::size_t>(
                mix(seed + static_cast<std::uint64_t>(i) * 23ULL) % values.size())];
        }
    } else {
        for (std::int64_t i = 0; i < -difference && !values.empty(); ++i) {
            auto& value = values[static_cast<std::size_t>(
                mix(seed + static_cast<std::uint64_t>(i) * 29ULL) % values.size())];
            if (value > 0) --value;
        }
    }
    return values;
}

void writeConfig(const std::filesystem::path& path,
                 const std::vector<CopyDefinition>& copies,
                 const std::string& observations,
                 const std::string& reference,
                 const std::string& result,
                 const std::string& ledger,
                 bool require_performance) {
    std::ofstream out(path);
    out << "# Generated deterministic fixture. All paths are relative to this file.\n"
        << "[input]\n"
        << "observations=" << observations << "\n"
        << "reference=" << reference << "\n\n"
        << "[output]\n"
        << "json=" << result << "\n"
        << "ledger_csv=" << ledger << "\n\n"
        << "[campaign]\n"
        << "max_drift_relative=0.008\n"
        << "max_quantile_relative=0.03\n"
        << "max_tail_relative=0.05\n"
        << "max_time_ratio=3.0\n"
        << "max_memory_ratio=1.5\n"
        << "hard_max_time_ratio=4.0\n"
        << "hard_max_memory_ratio=1.9\n"
        << "time_swap_step=0.3\n"
        << "memory_swap_step=0.1\n"
        << "min_tail_correction_fraction=0.01\n"
        << "quantiles=0.10,0.20,0.30,0.40,0.50,0.60,0.70,0.80,0.90\n"
        << "require_performance_evidence=" << (require_performance ? "true" : "false")
        << "\n\n";
    for (const auto& copy : copies) {
        out << "[copy." << copy.id << "]\n";
        out << "exposure_lengths_s=";
        for (std::size_t i = 0; i < copy.lengths.size(); ++i) {
            if (i != 0) out << ',';
            out << formatText(copy.lengths[i]);
        }
        out << "\nboundaries_s=";
        for (std::size_t i = 0; i < copy.boundaries.size(); ++i) {
            if (i != 0) out << ',';
            out << formatText(copy.boundaries[i]);
        }
        out << "\n\n";
    }
}

void writeMainProfile(const std::filesystem::path& dir, bool performance_profile) {
    std::filesystem::create_directories(dir);
    // A high event scale keeps empirical-count quantile granularity well below
    // the 3% acceptance tolerance while preserving the same exposure mix.
    constexpr double rate = 160.0;
    constexpr int cap = 440;
    const double timeline_end = performance_profile ? 100000.0 : 28000.0;
    std::vector<CopyDefinition> copies;
    copies.push_back({"A_exp1", {1.0},
        {0.0, timeline_end * 0.20, timeline_end * 0.40,
         timeline_end * 0.60, timeline_end * 0.80, timeline_end}});
    copies.push_back({"B_exp2", {2.0},
        {0.0, timeline_end * 0.25, timeline_end * 0.50,
         timeline_end * 0.75, timeline_end}});
    copies.push_back({"C_mixed_short_long", {0.5, 3.0},
        {0.0, timeline_end * 0.25, timeline_end * 0.50,
         timeline_end * 0.75, timeline_end}});
    copies.push_back({"D_very_short_high_count",
        {0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 4.0},
        {0.0, timeline_end * 0.25, timeline_end * 0.50,
         timeline_end * 0.75, timeline_end}});
    copies.push_back({"E_exp05", {0.5},
        {0.0, timeline_end * 0.25, timeline_end * 0.50,
         timeline_end * 0.75, timeline_end}});

    std::vector<GeneratedRow> rows;
    std::set<std::int64_t> exposure_keys;
    for (std::size_t i = 0; i < copies.size(); ++i) {
        auto generated = generateCopy(copies[i], i, rate,
            0x51ed270b12f3ULL + static_cast<std::uint64_t>(i) * 0x9e3779b97f4a7c15ULL,
            exposure_keys);
        std::size_t local = 0;
        for (auto& row : generated) {
            row.copy_index = i;
            rows.push_back(row);
            ++local;
        }
    }

    std::ofstream observations(dir / "observations.csv");
    observations << "copy_id,interval_id,start_s,end_s,event_count,exposure_s,"
                    "saturation_cap,saturated,delivery_sequence\n";
    std::vector<std::uint64_t> per_copy(static_cast<std::size_t>(copies.size()), 0);
    for (const auto& row : rows) {
        const auto& copy = copies[row.copy_index];
        const std::uint64_t sequence = per_copy[row.copy_index]++;
        const std::int64_t observed = std::min<std::int64_t>(row.latent_count, cap);
        const bool saturated = row.latent_count >= cap;
        observations << copy.id << ',' << copy.id << '-'
                     << std::setw(7) << std::setfill('0') << sequence << ','
                     << formatText(row.start_s) << ',' << formatText(row.end_s) << ','
                     << observed << ',' << formatText(row.exposure_s) << ','
                     << cap << ',' << (saturated ? 1 : 0) << ',' << sequence << '\n';
    }

    std::ofstream reference(dir / "reference.csv");
    reference << "reference_id,exposure_s,event_count,saturation_cap\n";
    const int reference_count = performance_profile ? 8000 : 5000;
    std::uint64_t ref_id = 0;
    for (const auto key : exposure_keys) {
        const double exposure = static_cast<double>(key) / 1e9;
        if (!(exposure > 0.0)) continue;
        auto values = generateReferenceCounts(rate, exposure, reference_count,
            0xa5a5a5a5ULL ^ static_cast<std::uint64_t>(key));
        for (const auto value : values) {
            reference << "R" << std::setw(8) << std::setfill('0') << ref_id++ << ','
                      << formatText(exposure) << ',' << value << ',' << cap << '\n';
        }
    }

    const bool perf_evidence = true;
    writeConfig(dir / "campaign.ini", copies, "observations.csv", "reference.csv",
                performance_profile ? "perf_result.json" : "result.json",
                "", perf_evidence);
    std::cout << "main profile: " << rows.size() << " intervals, reference rows="
              << ref_id << ", directory=" << dir << '\n';
}

void writeEdgeProfile(const std::filesystem::path& dir) {
    std::filesystem::create_directories(dir);
    std::vector<CopyDefinition> copies = {
        {"edge_all_saturated", {0.5}, {0.0, 2.0}},
        {"edge_single_short", {0.1}, {0.0, 1.0}},
        {"edge_boundary_split", {1.0}, {0.0, 1.0, 3.0}},
        {"edge_zero_exposure", {1.0}, {0.0, 2.0}},
        {"edge_duplicate", {1.0}, {0.0, 2.0}},
    };
    std::ofstream observations(dir / "observations.csv");
    observations << "copy_id,interval_id,start_s,end_s,event_count,exposure_s,"
                    "saturation_cap,saturated,delivery_sequence\n";
    auto row = [&](const std::string& copy, const std::string& id,
                   double start, double end, std::int64_t count,
                   double exposure, int cap, bool saturated, std::int64_t seq) {
        observations << copy << ',' << id << ',' << formatText(start) << ','
                     << formatText(end) << ',' << count << ',' << formatText(exposure)
                     << ',' << cap << ',' << (saturated ? 1 : 0) << ',' << seq << '\n';
    };
    row("edge_all_saturated", "as-1", 0.0, 0.5, 10, 0.5, 10, true, 0);
    row("edge_all_saturated", "as-2", 0.5, 1.0, 10, 0.5, 10, true, 1);
    row("edge_all_saturated", "as-3", 1.0, 1.5, 10, 0.5, 10, true, 2);
    row("edge_all_saturated", "as-4", 1.5, 2.0, 10, 0.5, 10, true, 3);
    row("edge_single_short", "short-1", 0.0, 0.1, 5, 0.1, 5, true, 0);
    row("edge_boundary_split", "split-unsat-a", 0.0, 0.4, 1, 0.4, 20, false, 0);
    row("edge_boundary_split", "split-sat", 0.5, 2.5, 20, 2.0, 20, true, 1);
    row("edge_boundary_split", "split-unsat-b", 2.7, 3.0, 2, 0.3, 20, false, 2);
    row("edge_zero_exposure", "zero-exp", 0.0, 1.0, 0, 0.0, 20, false, 0);
    row("edge_zero_exposure", "zero-mix-ok", 1.0, 2.0, 3, 1.0, 20, false, 1);
    row("edge_duplicate", "dup-1", 0.0, 1.0, 3, 1.0, 20, false, 0);
    row("edge_duplicate", "dup-1", 0.0, 1.0, 3, 1.0, 20, false, 1);
    row("edge_duplicate", "dup-conflict", 1.0, 2.0, 4, 1.0, 20, false, 2);
    row("edge_duplicate", "dup-conflict", 1.0, 2.0, 7, 1.0, 20, false, 3);

    std::ofstream reference(dir / "reference.csv");
    reference << "reference_id,exposure_s,event_count,saturation_cap\n";
    reference << "edge-r1,0.1,2,20\nedge-r2,0.5,8,20\nedge-r3,1.0,15,20\n";
    writeConfig(dir / "campaign.ini", copies, "observations.csv", "reference.csv",
                "result.json", "ledger.csv", false);

    std::vector<CopyDefinition> all_saturated_copies = {
        {"all_sat_a", {0.5}, {0.0, 1.0, 2.0}},
        {"all_sat_b", {1.0}, {0.0, 2.0, 4.0}},
    };
    std::ofstream all_saturated_observations(dir / "all_saturated_observations.csv");
    all_saturated_observations
        << "copy_id,interval_id,start_s,end_s,event_count,exposure_s,"
           "saturation_cap,saturated,delivery_sequence\n";
    for (const auto& copy : all_saturated_copies) {
        for (std::size_t segment = 0; segment + 1 < copy.boundaries.size(); ++segment) {
            double position = copy.boundaries[segment];
            std::size_t index = 0;
            while (position < copy.boundaries[segment + 1] - 1e-9) {
                const double duration = std::min(copy.lengths.front(),
                    copy.boundaries[segment + 1] - position);
                all_saturated_observations
                    << copy.id << ',' << copy.id << '-' << segment << '-' << index << ','
                    << formatText(position) << ',' << formatText(position + duration) << ','
                    << 10 << ',' << formatText(duration) << ',' << 10 << ','
                    << 1 << ',' << index << '\n';
                position += duration;
                ++index;
            }
        }
    }
    writeConfig(dir / "all_saturated_campaign.ini", all_saturated_copies,
                "all_saturated_observations.csv", "reference.csv",
                "all_saturated_result.json", "", false);
    std::cout << "edge profile directory=" << dir << '\n';
}

}  // namespace

int main(int argc, char** argv) {
    std::string output;
    std::string profile = "main";
    for (int i = 1; i < argc; ++i) {
        const std::string arg = argv[i];
        if (arg == "--out" && i + 1 < argc) {
            output = argv[++i];
        } else if (arg == "--profile" && i + 1 < argc) {
            profile = argv[++i];
        }
    }
    if (output.empty()) {
        std::cerr << "usage: gsb_generate_fixtures --out <dir> "
                     "[--profile main|perf|edge|all]\n";
        return 2;
    }
    const auto base = std::filesystem::path(output);
    std::filesystem::create_directories(base);
    if (profile == "main" || profile == "all") {
        writeMainProfile(base / "main", false);
    }
    if (profile == "perf" || profile == "all") {
        writeMainProfile(base / "perf", true);
    }
    if (profile == "edge" || profile == "all") {
        writeEdgeProfile(base / "edge");
    }
    return 0;
}
