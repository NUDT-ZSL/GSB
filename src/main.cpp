#include "channel.hpp"

#include <chrono>
#include <cstdio>
#include <ctime>
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

namespace {

std::string argValue(int argc, char** argv, const std::string& key, const std::string& fallback = "") {
    for (int i = 1; i < argc; ++i) {
        std::string a = argv[i];
        if (a == key && i + 1 < argc) return argv[++i];
        if (a.rfind(key + "=", 0) == 0) return a.substr(key.size() + 1);
    }
    return fallback;
}

bool hasFlag(int argc, char** argv, const std::string& key) {
    for (int i = 1; i < argc; ++i)
        if (key == argv[i]) return true;
    return false;
}

std::string nowUtcIso() {
    std::time_t t = std::time(nullptr);
    std::tm tm{};
#if defined(_WIN32)
    gmtime_s(&tm, &t);
#else
    gmtime_r(&t, &tm);
#endif
    char buf[32];
    std::strftime(buf, sizeof(buf), "%Y-%m-%dT%H:%M:%SZ", &tm);
    return buf;
}

std::string cutFingerprint(const gsb::Cut& cut) {
    std::string s = cut.id;
    for (const auto& sh : cut.sheets) {
        s += '|';
        s += sh.id;
        s += ':';
        s += std::to_string(sh.xmin);
        s += ',';
        s += std::to_string(sh.ymin);
        s += ',';
        s += std::to_string(sh.xmax);
        s += ',';
        s += std::to_string(sh.ymax);
    }
    return std::to_string(gsb::fnv1a64Str(s));
}

int cmdReview(int argc, char** argv) {
    std::string dir = argValue(argc, argv, "--bundle");
    std::string cutId = argValue(argc, argv, "--cut");
    std::string out = argValue(argc, argv, "--out");
    std::string manifest = argValue(argc, argv, "--manifest");
    std::string datasetVersion = argValue(argc, argv, "--dataset-version", "unknown");
    int threads = std::stoi(argValue(argc, argv, "--threads", "0"));
    if (threads <= 0) threads = static_cast<int>(std::thread::hardware_concurrency());
    if (dir.empty() || cutId.empty() || out.empty()) {
        std::cerr << "usage: gsb-channel review --bundle DIR --cut CUT_ID --out decisions.jsonl "
                     "[--manifest m.json] [--dataset-version ID] [--threads N]\n";
        return 2;
    }
    gsb::Bundle bundle = gsb::loadBundle(dir, true);
    const gsb::Cut* cut = bundle.findCut(cutId);
    if (!cut) {
        std::cerr << "error: cut config not found: " << cutId << "\n";
        return 2;
    }
    gsb::reviewToJsonlFile(bundle, out, threads);

    if (!manifest.empty()) {
        int64_t edgeCount = 0;
        for (const auto& p : bundle.polygons) edgeCount += static_cast<int64_t>(p.vertices.size());
        std::ofstream mf(manifest, std::ios::trunc);
        if (!mf) throw std::runtime_error("cannot write manifest: " + manifest);
        mf << "{\n"
           << "  \"tool\": \"gsb-channel\",\n"
           << "  \"engine_version\": \"1.0.0\",\n"
           << "  \"command\": \"review\",\n"
           << "  \"started_at_utc\": \"" << nowUtcIso() << "\",\n"
           << "  \"dataset_version_id\": \"" << datasetVersion << "\",\n"
           << "  \"bundle_dir\": \"" << dir << "\",\n"
           << "  \"cut_config_id\": \"" << cutId << "\",\n"
           << "  \"cut_fnv1a\": \"" << cutFingerprint(*cut) << "\",\n"
           << "  \"points\": " << bundle.points.size() << ",\n"
           << "  \"polygons\": " << bundle.polygons.size() << ",\n"
           << "  \"edges\": " << edgeCount << ",\n"
           << "  \"threads\": " << threads << ",\n"
           << "  \"output\": \"" << out << "\"\n"
           << "}\n";
    }
    std::cout << "reviewed points=" << bundle.points.size()
              << " polygons=" << bundle.polygons.size()
              << " cut=" << cutId << " out=" << out << "\n";
    return 0;
}

std::string benchJson(const gsb::BenchReport& r) {
    std::ostringstream o;
    o << "{\n"
      << "  \"batches\": " << r.batches << ",\n"
      << "  \"warmup\": " << r.warmup << ",\n"
      << "  \"threads\": " << r.threads << ",\n"
      << "  \"point_count\": " << r.pointCount << ",\n"
      << "  \"polygon_count\": " << r.polygonCount << ",\n"
      << "  \"edge_count\": " << r.edgeCount << ",\n"
      << "  \"load_seconds\": " << r.loadSeconds << ",\n"
      << "  \"loop_seconds\": " << r.loopSeconds << ",\n"
      << "  \"throughput_batches_per_s\": " << r.throughputBps << ",\n"
      << "  \"p50_ms\": " << r.p50Ms << ",\n"
      << "  \"p95_ms\": " << r.p95Ms << ",\n"
      << "  \"p99_ms\": " << r.p99Ms << ",\n"
      << "  \"max_ms\": " << r.maxMs << ",\n"
      << "  \"mean_ms\": " << r.meanMs << ",\n"
      << "  \"peak_rss_kb\": " << r.rssKb << ",\n"
      << "  \"vm_hwm_kb\": " << r.vmHwmKb << ",\n"
      << "  \"vm_rss_kb\": " << r.vmRssKb << ",\n"
      << "  \"checksum\": \"" << std::hex << r.checksum << std::dec << "\",\n"
      << "  \"sample_ns\": [";
    for (size_t i = 0; i < r.sampleNs.size(); ++i) {
        if (i) o << ',';
        o << r.sampleNs[i];
    }
    o << "]\n}\n";
    return o.str();
}

int cmdBench(int argc, char** argv) {
    std::string dir = argValue(argc, argv, "--bundle");
    int batches = std::stoi(argValue(argc, argv, "--batches", "500"));
    int warmup = std::stoi(argValue(argc, argv, "--warmup", "3"));
    int threads = std::stoi(argValue(argc, argv, "--threads", "0"));
    std::string jsonPath = argValue(argc, argv, "--json");
    bool serialize = !hasFlag(argc, argv, "--no-serialize");
    bool stream = hasFlag(argc, argv, "--stream");
    if (dir.empty()) {
        std::cerr << "usage: gsb-channel bench --bundle DIR [--batches 500] [--warmup 3] [--threads N] [--json PATH]\n";
        return 2;
    }
    gsb::Bundle bundle = gsb::loadBundle(dir, !stream);
    gsb::BenchReport report = gsb::runBenchmark(bundle, batches, warmup, threads,
                                                serialize, stream);
    std::string json = benchJson(report);
    std::cout << json;
    if (!jsonPath.empty()) {
        std::ofstream out(jsonPath, std::ios::trunc);
        if (!out) throw std::runtime_error("cannot write bench json: " + jsonPath);
        out << json;
    }
    return 0;
}

int cmdImpact(int argc, char** argv) {
    std::string dir = argValue(argc, argv, "--bundle");
    std::string revisions = argValue(argc, argv, "--revisions");
    std::string cutId = argValue(argc, argv, "--cut");
    std::string out = argValue(argc, argv, "--out");
    if (dir.empty() || revisions.empty() || cutId.empty() || out.empty()) {
        std::cerr << "usage: gsb-channel impact --bundle DIR --revisions revisions.json "
                     "--cut CUT_ID --out impact.json\n";
        return 2;
    }
    gsb::Bundle base = gsb::loadBundle(dir, false);
    std::string json = gsb::buildImpactJson(base, revisions, cutId);
    std::ofstream of(out, std::ios::trunc);
    if (!of) throw std::runtime_error("cannot write impact: " + out);
    of << json;
    std::cout << "impact written: " << out << "\n";
    return 0;
}

} // namespace

int main(int argc, char** argv) {
    try {
        if (argc < 2) {
            std::cout << "gsb-channel 1.0.0 — channel survey point attribution engine\n"
                      << "commands: review | bench | impact | selftest | version\n";
            return 0;
        }
        std::string cmd = argv[1];
        if (cmd == "version" || hasFlag(argc, argv, "--version")) {
            std::cout << "gsb-channel 1.0.0\n";
            return 0;
        }
        if (cmd == "selftest") return gsb::runSelfTest();
        if (cmd == "review") return cmdReview(argc, argv);
        if (cmd == "bench") return cmdBench(argc, argv);
        if (cmd == "impact") return cmdImpact(argc, argv);
        std::cerr << "unknown command: " << cmd << "\n";
        return 2;
    } catch (const std::exception& e) {
        std::cerr << "fatal: " << e.what() << "\n";
        return 1;
    }
}
