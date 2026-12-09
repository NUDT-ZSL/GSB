#include "waste_assign.h"
#include "json.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <map>
#include <numeric>
#include <optional>
#include <sstream>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

namespace fs = std::filesystem;
using waste::Assignment;
using waste::AssignmentCache;
using waste::Geometry;
using waste::Kernel;
using waste::KernelMode;
using waste::Point;
using waste::ReuseStats;
using waste::ServiceArea;
using waste::evidence_category_name;

namespace {

struct Event {
    std::string event_id;
    std::string container_id;
    std::string shift_id;
    std::int64_t x = 0;
    std::int64_t y = 0;
    std::int64_t net_weight_g = 0;
};

struct BatchSpec {
    std::string batch_id;
    fs::path path;
    std::uint64_t declared_event_count = 0;
};

struct Manifest {
    fs::path geometry_path;
    std::vector<BatchSpec> batches;
    std::uint64_t event_count = 0;
};

struct ReasonStat {
    std::uint64_t count = 0;
    std::int64_t net_weight_g = 0;
};

class DayAccumulator {
public:
    explicit DayAccumulator(const Geometry& geometry) : geometry_(geometry) {
        area_counts_.assign(geometry.areas.size(), 0);
        area_weights_.assign(geometry.areas.size(), 0);
        region_counts_.assign(geometry.regions.size(), 0);
        region_weights_.assign(geometry.regions.size(), 0);
        for (std::size_t i = 0; i < geometry_.areas.size(); ++i) {
            area_index_[geometry_.areas[i].area_id] = static_cast<std::uint32_t>(i);
            area_region_index_.push_back(
                static_cast<std::uint32_t>(std::lower_bound(
                    geometry_.regions.begin(), geometry_.regions.end(), geometry_.areas[i].region_id,
                    [](const waste::Region& region, const std::string& id) { return region.region_id < id; }) -
                    geometry_.regions.begin()));
        }
    }

    void add(const Event& event, const Assignment& assignment) {
        ++event_count_;
        event_weight_g_ += event.net_weight_g;
        if (!assignment.assigned) {
            ReasonStat& reason = reasons_[evidence_category_name(assignment.category)];
            ++reason.count;
            reason.net_weight_g += event.net_weight_g;
            ++unassigned_count_;
            unassigned_weight_g_ += event.net_weight_g;
            return;
        }
        auto it = area_index_.find(assignment.area_id);
        if (it == area_index_.end()) {
            throw std::runtime_error("kernel returned unknown area_id: " + assignment.area_id);
        }
        std::size_t area_index = it->second;
        std::size_t region_index = area_region_index_[area_index];
        ++area_counts_[area_index];
        area_weights_[area_index] += event.net_weight_g;
        ++region_counts_[region_index];
        region_weights_[region_index] += event.net_weight_g;
        ++assigned_count_;
        assigned_weight_g_ += event.net_weight_g;
    }

    void write_region_summary(const fs::path& path, const std::string& fingerprint) const {
        std::ofstream out(path, std::ios::binary);
        require_stream(out, path);
        out << "{\"schema\":\"waste-region-summary-v1\",\"geometry_fingerprint\":";
        waste::json::write_escaped(out, fingerprint);
        out << ",\"regions\":[";
        for (std::size_t r = 0; r < geometry_.regions.size(); ++r) {
            if (r != 0) out << ',';
            const auto& region = geometry_.regions[r];
            out << "{\"region_id\":";
            waste::json::write_escaped(out, region.region_id);
            out << ",\"name\":";
            waste::json::write_escaped(out, region.name);
            out << ",\"service_count\":" << region_counts_[r]
                << ",\"net_weight_g\":" << region_weights_[r] << ",\"areas\":[";
            bool first_area = true;
            for (std::size_t a = 0; a < geometry_.areas.size(); ++a) {
                if (geometry_.areas[a].region_id != region.region_id) {
                    continue;
                }
                if (!first_area) out << ',';
                first_area = false;
                out << "{\"area_id\":";
                waste::json::write_escaped(out, geometry_.areas[a].area_id);
                out << ",\"service_count\":" << area_counts_[a]
                    << ",\"net_weight_g\":" << area_weights_[a] << '}';
            }
            out << "]}";
        }
        out << "],\"totals\":";
        write_totals(out);
        out << "}\n";
    }

    void write_area_summary(const fs::path& path, const std::string& fingerprint) const {
        std::ofstream out(path, std::ios::binary);
        require_stream(out, path);
        out << "{\"schema\":\"waste-area-summary-v1\",\"geometry_fingerprint\":";
        waste::json::write_escaped(out, fingerprint);
        out << ",\"areas\":[";
        for (std::size_t a = 0; a < geometry_.areas.size(); ++a) {
            if (a != 0) out << ',';
            out << "{\"area_id\":";
            waste::json::write_escaped(out, geometry_.areas[a].area_id);
            out << ",\"region_id\":";
            waste::json::write_escaped(out, geometry_.areas[a].region_id);
            out << ",\"service_count\":" << area_counts_[a]
                << ",\"net_weight_g\":" << area_weights_[a] << '}';
        }
        out << "],\"totals\":";
        write_totals(out);
        out << "}\n";
    }

    void write_unassigned_summary(const fs::path& path, const std::string& fingerprint) const {
        std::ofstream out(path, std::ios::binary);
        require_stream(out, path);
        out << "{\"schema\":\"waste-unassigned-summary-v1\",\"geometry_fingerprint\":";
        waste::json::write_escaped(out, fingerprint);
        out << ",\"reasons\":[";
        bool first = true;
        for (const auto& item : reasons_) {
            if (!first) out << ',';
            first = false;
            out << "{\"reason\":";
            waste::json::write_escaped(out, item.first);
            out << ",\"event_count\":" << item.second.count
                << ",\"net_weight_g\":" << item.second.net_weight_g << '}';
        }
        out << "],\"total_unassigned_count\":" << unassigned_count_
            << ",\"total_unassigned_net_weight_g\":" << unassigned_weight_g_ << "}\n";
    }

    std::uint64_t event_count() const { return event_count_; }
    std::uint64_t assigned_count() const { return assigned_count_; }
    std::uint64_t unassigned_count() const { return unassigned_count_; }
    std::int64_t assigned_weight_g() const { return assigned_weight_g_; }
    std::int64_t unassigned_weight_g() const { return unassigned_weight_g_; }

private:
    static void require_stream(const std::ofstream& out, const fs::path& path) {
        if (!out) {
            throw std::runtime_error("cannot write " + path.string());
        }
    }

    void write_totals(std::ostream& out) const {
        out << "{\"event_count\":" << event_count_
            << ",\"net_weight_g\":" << event_weight_g_
            << ",\"assigned_event_count\":" << assigned_count_
            << ",\"assigned_net_weight_g\":" << assigned_weight_g_
            << ",\"unassigned_event_count\":" << unassigned_count_
            << ",\"unassigned_net_weight_g\":" << unassigned_weight_g_ << '}';
    }

    const Geometry& geometry_;
    std::unordered_map<std::string, std::uint32_t> area_index_;
    std::vector<std::uint32_t> area_region_index_;
    std::vector<std::uint64_t> area_counts_;
    std::vector<std::int64_t> area_weights_;
    std::vector<std::uint64_t> region_counts_;
    std::vector<std::int64_t> region_weights_;
    std::map<std::string, ReasonStat> reasons_;
    std::uint64_t event_count_ = 0;
    std::uint64_t assigned_count_ = 0;
    std::uint64_t unassigned_count_ = 0;
    std::int64_t event_weight_g_ = 0;
    std::int64_t assigned_weight_g_ = 0;
    std::int64_t unassigned_weight_g_ = 0;
};

class OutputSink {
public:
    OutputSink(const fs::path& directory, const Geometry& geometry, const std::string& fingerprint)
        : accumulator_(geometry), fingerprint_(fingerprint) {
        fs::create_directories(directory);
        decisions_.open(directory / "decisions.jsonl", std::ios::binary);
        evidence_.open(directory / "evidence.jsonl", std::ios::binary);
        if (!decisions_ || !evidence_) {
            throw std::runtime_error("cannot create decision/evidence output files");
        }
        directory_ = directory;
    }

    void emit(const Event& event, const Assignment& assignment) {
        accumulator_.add(event, assignment);
        write_decision(event, assignment);
        write_evidence(event, assignment);
    }

    void finalize(const std::string& fingerprint, const fs::path& metrics_path,
                  const std::string& metrics_json) {
        (void)fingerprint;
        decisions_.flush();
        evidence_.flush();
        accumulator_.write_region_summary(directory_ / "region_summary.json", fingerprint_);
        accumulator_.write_area_summary(directory_ / "area_summary.json", fingerprint_);
        accumulator_.write_unassigned_summary(directory_ / "unassigned_summary.json", fingerprint_);
        std::ofstream metrics(metrics_path, std::ios::binary);
        if (!metrics) {
            throw std::runtime_error("cannot write metrics: " + metrics_path.string());
        }
        metrics << metrics_json;
    }

    const DayAccumulator& accumulator() const { return accumulator_; }

private:
    void write_decision(const Event& event, const Assignment& assignment) {
        decisions_ << "{\"event_id\":";
        waste::json::write_escaped(decisions_, event.event_id);
        decisions_ << ",\"container_id\":";
        waste::json::write_escaped(decisions_, event.container_id);
        decisions_ << ",\"shift_id\":";
        waste::json::write_escaped(decisions_, event.shift_id);
        decisions_ << ",\"x\":" << event.x << ",\"y\":" << event.y
                   << ",\"net_weight_g\":" << event.net_weight_g
                   << ",\"assigned\":" << (assignment.assigned ? "true" : "false")
                   << ",\"region_id\":";
        waste::json::write_escaped(decisions_, assignment.region_id);
        decisions_ << ",\"area_id\":";
        waste::json::write_escaped(decisions_, assignment.area_id);
        decisions_ << ",\"evidence_category\":";
        waste::json::write_escaped(decisions_, evidence_category_name(assignment.category));
        decisions_ << ",\"boundary_flag\":" << (assignment.boundary_flag ? "true" : "false")
                   << ",\"boundary_kind\":";
        waste::json::write_escaped(decisions_, assignment.boundary_kind);
        decisions_ << ",\"boundary_rule\":";
        waste::json::write_escaped(decisions_, assignment.boundary_rule);
        decisions_ << ",\"boundary_candidates\":";
        write_string_array(decisions_, assignment.boundary_candidates);
        decisions_ << ",\"hole_id\":";
        waste::json::write_escaped(decisions_, assignment.hole_id);
        decisions_ << ",\"geometry_fingerprint\":";
        waste::json::write_escaped(decisions_, fingerprint_);
        decisions_ << "}\n";
    }

    void write_evidence(const Event& event, const Assignment& assignment) {
        evidence_ << "{\"event_id\":";
        waste::json::write_escaped(evidence_, event.event_id);
        evidence_ << ",\"decision_id\":";
        waste::json::write_escaped(evidence_, event.event_id);
        evidence_ << ",\"region_id\":";
        waste::json::write_escaped(evidence_, assignment.region_id);
        evidence_ << ",\"area_id\":";
        waste::json::write_escaped(evidence_, assignment.area_id);
        evidence_ << ",\"evidence_category\":";
        waste::json::write_escaped(evidence_, evidence_category_name(assignment.category));
        evidence_ << ",\"boundary_flag\":" << (assignment.boundary_flag ? "true" : "false")
                  << ",\"boundary_kind\":";
        waste::json::write_escaped(evidence_, assignment.boundary_kind);
        evidence_ << ",\"boundary_rule\":";
        waste::json::write_escaped(evidence_, assignment.boundary_rule);
        evidence_ << ",\"boundary_candidates\":";
        write_string_array(evidence_, assignment.boundary_candidates);
        evidence_ << ",\"hole_id\":";
        waste::json::write_escaped(evidence_, assignment.hole_id);
        evidence_ << ",\"detail\":";
        waste::json::write_escaped(evidence_, assignment.detail);
        evidence_ << ",\"geometry_fingerprint\":";
        waste::json::write_escaped(evidence_, fingerprint_);
        evidence_ << "}\n";
    }

    static void write_string_array(std::ostream& out, const std::vector<std::string>& values) {
        out << '[';
        for (std::size_t i = 0; i < values.size(); ++i) {
            if (i != 0) out << ',';
            waste::json::write_escaped(out, values[i]);
        }
        out << ']';
    }

    fs::path directory_;
    std::ofstream decisions_;
    std::ofstream evidence_;
    DayAccumulator accumulator_;
    std::string fingerprint_;
};

std::int64_t now_ns() {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
               std::chrono::steady_clock::now().time_since_epoch())
        .count();
}

std::string utc_now() {
    std::time_t now = std::time(nullptr);
    std::tm tm{};
    gmtime_r(&now, &tm);
    char buffer[32];
    std::strftime(buffer, sizeof(buffer), "%Y-%m-%dT%H:%M:%SZ", &tm);
    return buffer;
}

std::uint64_t peak_rss_kb() {
    std::ifstream status("/proc/self/status");
    std::string line;
    while (std::getline(status, line)) {
        if (line.rfind("VmHWM:", 0) == 0 || line.rfind("VmRSS:", 0) == 0) {
            std::istringstream in(line);
            std::string key;
            std::uint64_t value = 0;
            in >> key >> value;
            if (key == "VmHWM:") {
                return value;
            }
        }
    }
    return 0;
}

Event parse_event(const waste::json::Value& value, const std::string& source, std::uint64_t line_number) {
    try {
        Event event;
        event.event_id = value.at("event_id").as_string();
        const auto* container = value.find("container_id");
        event.container_id = container != nullptr ? container->as_string() : "";
        const auto* shift = value.find("shift_id");
        event.shift_id = shift != nullptr ? shift->as_string() : "";
        event.x = value.at("x").as_i64();
        event.y = value.at("y").as_i64();
        event.net_weight_g = value.at("net_weight_g").as_i64();
        if (event.event_id.empty()) {
            throw std::runtime_error("empty event_id");
        }
        if (event.net_weight_g < 0) {
            throw std::runtime_error("net_weight_g must be non-negative");
        }
        return event;
    } catch (const std::exception& error) {
        throw std::runtime_error(source + ":" + std::to_string(line_number) + ": " + error.what());
    }
}

template <typename OnEvent>
std::uint64_t stream_events(const fs::path& path, OnEvent&& on_event) {
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        throw std::runtime_error("cannot open events file: " + path.string());
    }
    std::uint64_t count = 0;
    std::string line;
    std::uint64_t line_number = 0;
    while (std::getline(in, line)) {
        ++line_number;
        if (!line.empty() && line.back() == '\r') {
            line.pop_back();
        }
        if (line.empty()) {
            continue;
        }
        waste::json::Value value = waste::json::parse(line);
        Event event = parse_event(value, path.string(), line_number);
        ++count;
        on_event(event);
    }
    return count;
}

KernelMode parse_mode(const std::string& value) {
    if (value == "fast" || value == "indexed") {
        return KernelMode::Indexed;
    }
    if (value == "naive" || value == "recompute") {
        return KernelMode::Recompute;
    }
    throw std::runtime_error("mode must be fast or naive");
}

std::string mode_name(KernelMode mode) {
    return mode == KernelMode::Indexed ? "fast" : "naive";
}

Manifest load_manifest(const fs::path& manifest_path) {
    waste::json::Value root = waste::json::parse_file(manifest_path.string());
    Manifest manifest;
    fs::path base = manifest_path.parent_path();
    manifest.geometry_path = base / root.at("geometry").as_string();
    const auto* total = root.find("event_count");
    manifest.event_count = total != nullptr ? static_cast<std::uint64_t>(total->as_i64()) : 0;
    const auto& batches = root.at("batches");
    if (!batches.is_array()) {
        throw std::runtime_error("manifest batches must be an array");
    }
    for (const auto& item : batches.as_array()) {
        BatchSpec batch;
        batch.batch_id = item.at("batch_id").as_string();
        batch.path = base / item.at("path").as_string();
        if (const auto* count = item.find("event_count")) {
            batch.declared_event_count = static_cast<std::uint64_t>(count->as_i64());
        }
        manifest.batches.push_back(std::move(batch));
    }
    return manifest;
}

std::optional<std::string> argument(int argc, char** argv, const std::string& name) {
    for (int i = 2; i + 1 < argc; ++i) {
        if (argv[i] == name) {
            return std::string(argv[i + 1]);
        }
    }
    return std::nullopt;
}

std::string require_argument(int argc, char** argv, const std::string& name) {
    auto value = argument(argc, argv, name);
    if (!value) {
        throw std::runtime_error("missing required argument " + name);
    }
    return *value;
}

std::int64_t integer_argument(int argc, char** argv, const std::string& name, std::int64_t fallback) {
    auto value = argument(argc, argv, name);
    if (!value) {
        return fallback;
    }
    try {
        return std::stoll(*value);
    } catch (const std::exception&) {
        throw std::runtime_error("invalid integer for " + name + ": " + *value);
    }
}

void configure_cache(AssignmentCache& cache, ReuseStats& stats, int argc, char** argv,
                     const std::string& fingerprint) {
    auto state_in = argument(argc, argv, "--state-in");
    if (!state_in) {
        return;
    }
    if (!fs::exists(*state_in)) {
        return;
    }
    stats.state_loaded = true;
    bool loaded = cache.load(*state_in, fingerprint);
    stats.state_invalidated = !loaded;
    if (!loaded) {
        cache.clear();
    }
}

std::string metrics_json(KernelMode mode, const std::string& fingerprint, std::uint64_t event_count,
                         const DayAccumulator& accumulator, const ReuseStats& reuse,
                         std::int64_t elapsed_ns, std::uint64_t batch_count,
                         const std::optional<std::string>& timings_path) {
    std::ostringstream out;
    out << "{\"schema\":\"waste-metrics-v1\",\"mode\":\"" << mode_name(mode) << "\","
        << "\"geometry_fingerprint\":";
    waste::json::write_escaped(out, fingerprint);
    out << ",\"event_count\":" << event_count
        << ",\"assigned_event_count\":" << accumulator.assigned_count()
        << ",\"unassigned_event_count\":" << accumulator.unassigned_count()
        << ",\"assigned_net_weight_g\":" << accumulator.assigned_weight_g()
        << ",\"unassigned_net_weight_g\":" << accumulator.unassigned_weight_g()
        << ",\"batch_count\":" << batch_count
        << ",\"elapsed_ns\":" << elapsed_ns
        << ",\"throughput_events_per_sec\":";
    if (elapsed_ns > 0) {
        out << std::fixed << std::setprecision(3)
            << (static_cast<double>(event_count) * 1e9 / static_cast<double>(elapsed_ns));
    } else {
        out << "0";
    }
    out << ",\"peak_rss_kb\":" << peak_rss_kb()
        << ",\"state_loaded\":" << (reuse.state_loaded ? "true" : "false")
        << ",\"state_invalidated\":" << (reuse.state_invalidated ? "true" : "false")
        << ",\"state_lookup_count\":" << reuse.lookup_count
        << ",\"state_hit_count\":" << reuse.hit_count
        << ",\"state_miss_count\":" << reuse.miss_count;
    if (timings_path) {
        out << ",\"batch_timings_path\":";
        waste::json::write_escaped(out, *timings_path);
    }
    out << ",\"generated_utc\":";
    waste::json::write_escaped(out, utc_now());
    out << "}\n";
    return out.str();
}

void write_timing(std::ofstream& out, const std::string& batch_id, std::uint64_t event_count,
                  std::int64_t elapsed_ns, const std::string& mode, std::uint64_t pass) {
    out << "{\"batch_id\":";
    waste::json::write_escaped(out, batch_id);
    out << ",\"event_count\":" << event_count
        << ",\"elapsed_ns\":" << elapsed_ns
        << ",\"mode\":";
    waste::json::write_escaped(out, mode);
    out << ",\"pass\":" << pass << "}\n";
}

int command_version() {
    std::cout << "{\"schema\":\"waste-assign-version-v1\",\"version\":\"1.0.0\","
              << "\"coordinate_type\":\"int64_integer_grid\","
              << "\"boundary_rule\":\"min_area_id\","
              << "\"compiler\":\"" << __VERSION__ << "\"}\n";
    return 0;
}

int command_process(int argc, char** argv) {
    fs::path geometry_path = require_argument(argc, argv, "--geometry");
    fs::path events_path = require_argument(argc, argv, "--events");
    fs::path out_dir = require_argument(argc, argv, "--out");
    std::string batch_id = argument(argc, argv, "--batch-id").value_or("single-batch");
    KernelMode mode = parse_mode(argument(argc, argv, "--mode").value_or("fast"));
    std::int64_t cell_size = integer_argument(argc, argv, "--grid-cell-size", 128);

    Geometry geometry = waste::load_geometry(geometry_path.string(), cell_size);
    Kernel kernel(geometry, mode, cell_size);
    OutputSink sink(out_dir, kernel.geometry(), kernel.geometry_fingerprint());
    AssignmentCache cache(&kernel.geometry());
    ReuseStats reuse;
    configure_cache(cache, reuse, argc, argv, kernel.geometry_fingerprint());
    AssignmentCache* active_cache =
        (argument(argc, argv, "--state-in") || argument(argc, argv, "--state-out")) ? &cache : nullptr;

    std::int64_t start = now_ns();
    std::uint64_t count = stream_events(events_path, [&](const Event& event) {
        Assignment assignment = kernel.assign(Point{event.x, event.y}, active_cache, &reuse);
        sink.emit(event, assignment);
    });
    std::int64_t elapsed = now_ns() - start;

    const DayAccumulator& final_accumulator = sink.accumulator();
    if (count != final_accumulator.event_count()) {
        throw std::runtime_error("internal event/accounting count mismatch");
    }
    std::ofstream single_timings(out_dir / "batch_timings.jsonl", std::ios::binary);
    if (!single_timings) {
        throw std::runtime_error("cannot write single-batch timings");
    }
    write_timing(single_timings, batch_id, count, elapsed, mode_name(mode), 0);
    single_timings.flush();
    sink.finalize(kernel.geometry_fingerprint(), out_dir / "metrics.json",
                  metrics_json(mode, kernel.geometry_fingerprint(), count, final_accumulator,
                               reuse, elapsed, 1, std::optional<std::string>("batch_timings.jsonl")));
    if (auto state_out = argument(argc, argv, "--state-out")) {
        cache.save(*state_out, kernel.geometry_fingerprint());
    }
    std::cout << "{\"status\":\"ok\",\"batch_id\":";
    waste::json::write_escaped(std::cout, batch_id);
    std::cout << ",\"event_count\":" << count << ",\"elapsed_ns\":" << elapsed
              << ",\"out_dir\":";
    waste::json::write_escaped(std::cout, out_dir.string());
    std::cout << "}\n";
    return 0;
}

int command_process_manifest(int argc, char** argv) {
    fs::path manifest_path = require_argument(argc, argv, "--manifest");
    fs::path out_dir = require_argument(argc, argv, "--out-dir");
    KernelMode mode = parse_mode(argument(argc, argv, "--mode").value_or("fast"));
    std::int64_t cell_size = integer_argument(argc, argv, "--grid-cell-size", 128);
    Manifest manifest = load_manifest(manifest_path);

    Geometry geometry = waste::load_geometry(manifest.geometry_path.string(), cell_size);
    Kernel kernel(geometry, mode, cell_size);
    OutputSink sink(out_dir, kernel.geometry(), kernel.geometry_fingerprint());
    AssignmentCache cache(&kernel.geometry());
    ReuseStats reuse;
    configure_cache(cache, reuse, argc, argv, kernel.geometry_fingerprint());
    AssignmentCache* active_cache =
        (argument(argc, argv, "--state-in") || argument(argc, argv, "--state-out")) ? &cache : nullptr;

    fs::path timings_path = argument(argc, argv, "--timings").value_or((out_dir / "batch_timings.jsonl").string());
    if (!timings_path.is_absolute()) {
        // The caller-provided path is interpreted relative to the current directory.
    }
    std::ofstream timings(timings_path, std::ios::binary);
    if (!timings) {
        throw std::runtime_error("cannot write timings: " + timings_path.string());
    }
    std::int64_t start = now_ns();
    std::uint64_t total_events = 0;
    for (const BatchSpec& batch : manifest.batches) {
        std::int64_t batch_start = now_ns();
        std::uint64_t count = stream_events(batch.path, [&](const Event& event) {
            Assignment assignment = kernel.assign(Point{event.x, event.y}, active_cache, &reuse);
            sink.emit(event, assignment);
        });
        std::int64_t batch_elapsed = now_ns() - batch_start;
        write_timing(timings, batch.batch_id, count, batch_elapsed, mode_name(mode), 0);
        total_events += count;
    }
    timings.flush();
    std::int64_t elapsed = now_ns() - start;
    const DayAccumulator& final_accumulator = sink.accumulator();
    if (total_events != final_accumulator.event_count()) {
        throw std::runtime_error("internal event/accounting count mismatch");
    }
    sink.finalize(kernel.geometry_fingerprint(), out_dir / "metrics.json",
                  metrics_json(mode, kernel.geometry_fingerprint(), total_events, final_accumulator,
                               reuse, elapsed, manifest.batches.size(),
                               std::optional<std::string>(timings_path.string())));
    if (auto state_out = argument(argc, argv, "--state-out")) {
        cache.save(*state_out, kernel.geometry_fingerprint());
    }
    std::cout << "{\"status\":\"ok\",\"event_count\":" << total_events
              << ",\"batch_count\":" << manifest.batches.size()
              << ",\"elapsed_ns\":" << elapsed << ",\"out_dir\":";
    waste::json::write_escaped(std::cout, out_dir.string());
    std::cout << "}\n";
    return 0;
}

int command_bench(int argc, char** argv) {
    fs::path manifest_path = require_argument(argc, argv, "--manifest");
    KernelMode mode = parse_mode(require_argument(argc, argv, "--mode"));
    std::int64_t repeat = integer_argument(argc, argv, "--repeat", 3);
    std::int64_t warmup = integer_argument(argc, argv, "--warmup", 1);
    std::int64_t cell_size = integer_argument(argc, argv, "--grid-cell-size", 128);
    fs::path timings_path = require_argument(argc, argv, "--timings");
    Manifest manifest = load_manifest(manifest_path);
    Geometry geometry = waste::load_geometry(manifest.geometry_path.string(), cell_size);
    Kernel kernel(geometry, mode, cell_size);
    DayAccumulator accumulator(kernel.geometry());
    std::ofstream timings(timings_path, std::ios::binary);
    if (!timings) {
        throw std::runtime_error("cannot write timings: " + timings_path.string());
    }

    auto run_pass = [&](std::uint64_t pass, bool measured, std::uint64_t& events_out) {
        for (const BatchSpec& batch : manifest.batches) {
            std::int64_t start = now_ns();
            std::uint64_t count = stream_events(batch.path, [&](const Event& event) {
                Assignment assignment = kernel.assign(Point{event.x, event.y});
                accumulator.add(event, assignment);
            });
            std::int64_t elapsed = now_ns() - start;
            events_out += count;
            if (measured) {
                write_timing(timings, batch.batch_id, count, elapsed, mode_name(mode), pass);
            }
        }
    };

    for (std::int64_t i = 0; i < warmup; ++i) {
        std::uint64_t ignored = 0;
        run_pass(static_cast<std::uint64_t>(i), false, ignored);
    }
    std::uint64_t measured_events = 0;
    std::int64_t measured_start = now_ns();
    for (std::int64_t i = 0; i < repeat; ++i) {
        run_pass(static_cast<std::uint64_t>(i), true, measured_events);
    }
    std::int64_t elapsed = now_ns() - measured_start;
    timings.flush();
    std::cout << "{\"schema\":\"waste-bench-summary-v1\",\"mode\":\"" << mode_name(mode)
              << "\",\"repeat\":" << repeat << ",\"warmup\":" << warmup
              << ",\"batch_count\":" << (manifest.batches.size() * static_cast<std::uint64_t>(repeat))
              << ",\"event_count\":" << measured_events
              << ",\"elapsed_ns\":" << elapsed << ",\"throughput_events_per_sec\":"
              << std::fixed << std::setprecision(3)
              << (elapsed > 0 ? static_cast<double>(measured_events) * 1e9 / static_cast<double>(elapsed) : 0.0)
              << ",\"peak_rss_kb\":" << peak_rss_kb()
              << ",\"timings_path\":";
    waste::json::write_escaped(std::cout, timings_path.string());
    std::cout << "}\n";
    return 0;
}

int command_geometry_info(int argc, char** argv) {
    fs::path geometry_path = require_argument(argc, argv, "--geometry");
    std::int64_t cell_size = integer_argument(argc, argv, "--grid-cell-size", 128);
    Geometry geometry = waste::load_geometry(geometry_path.string(), cell_size);
    Kernel kernel(geometry, KernelMode::Indexed, cell_size);
    std::cout << "{\"schema\":\"waste-geometry-info-v1\",\"geometry_fingerprint\":";
    waste::json::write_escaped(std::cout, kernel.geometry_fingerprint());
    std::cout << ",\"regions\":" << geometry.regions.size()
              << ",\"areas\":" << geometry.areas.size()
              << ",\"min_x\":" << geometry.min_x << ",\"min_y\":" << geometry.min_y
              << ",\"max_x\":" << geometry.max_x << ",\"max_y\":" << geometry.max_y
              << ",\"grid_cell_size\":" << cell_size << "}\n";
    return 0;
}

int usage() {
    std::cerr << "usage:\n"
              << "  wasteassign version\n"
              << "  wasteassign geometry-info --geometry G [--grid-cell-size N]\n"
              << "  wasteassign process --geometry G --events E --out DIR [--batch-id ID]\n"
              << "       [--mode fast|naive] [--grid-cell-size N] [--state-in F --state-out F]\n"
              << "  wasteassign process-manifest --manifest M --out-dir DIR [--mode fast|naive]\n"
              << "       [--timings F] [--grid-cell-size N] [--state-in F --state-out F]\n"
              << "  wasteassign bench --manifest M --mode fast|naive --repeat N --warmup N --timings F\n";
    return 2;
}

}  // namespace

int main(int argc, char** argv) {
    try {
        if (argc < 2) {
            return usage();
        }
        std::string command = argv[1];
        if (command == "version") {
            return command_version();
        }
        if (command == "geometry-info") {
            return command_geometry_info(argc, argv);
        }
        if (command == "process") {
            return command_process(argc, argv);
        }
        if (command == "process-manifest") {
            return command_process_manifest(argc, argv);
        }
        if (command == "bench") {
            return command_bench(argc, argv);
        }
        std::cerr << "unknown command: " << command << "\n";
        return usage();
    } catch (const std::exception& error) {
        std::cerr << "error: " << error.what() << "\n";
        return 1;
    }
}
