#pragma once

#include "vib_audit.hpp"

namespace vib {

struct PerformanceResult {
    ReferenceScanResult reference;
    RunAuditSummary audit;
    f64 timeRatio = 0.0;
    u64 rssBytes = 0;
    f64 memoryRatio = 0.0;
    bool timePass = false;
    bool memoryPass = false;
};

inline PerformanceResult runPerformanceCheck(const std::string& inputPath,
                                             const std::string& outDir,
                                             i64 capacity) {
    PerformanceResult result;
    result.reference = scanReference(inputPath);
    result.audit = runAuditFile(inputPath, outDir, capacity);
    result.timeRatio = result.reference.elapsedMs > 0.0 ?
        result.audit.elapsedMs / result.reference.elapsedMs : std::numeric_limits<f64>::infinity();
    result.rssBytes = peakRssKiB() * 1024ULL;
    const u64 inputBytes = fileSizeBytes(inputPath);
    result.memoryRatio = inputBytes > 0 ?
        static_cast<f64>(result.rssBytes) / static_cast<f64>(inputBytes) :
        std::numeric_limits<f64>::infinity();
    result.timePass = std::isfinite(result.timeRatio) && result.timeRatio <= 3.0 + 1e-12;
    result.memoryPass = std::isfinite(result.memoryRatio) && result.memoryRatio <= 2.0 + 1e-12;

    std::ostringstream json;
    json << "{\n"
         << "  \"schema\": \"vib-performance/1\",\n"
         << "  \"input\": " << jsonString(inputPath) << ",\n"
         << "  \"input_bytes\": " << inputBytes << ",\n"
         << "  \"reference_scan_ms\": " << jsonNumber(result.reference.elapsedMs) << ",\n"
         << "  \"audit_total_ms\": " << jsonNumber(result.audit.elapsedMs) << ",\n"
         << "  \"time_ratio_audit_over_reference\": " << jsonNumber(result.timeRatio) << ",\n"
         << "  \"time_limit\": 3.0,\n"
         << "  \"time_pass\": " << (result.timePass ? "true" : "false") << ",\n"
         << "  \"peak_rss_kib\": " << peakRssKiB() << ",\n"
         << "  \"peak_rss_bytes\": " << result.rssBytes << ",\n"
         << "  \"memory_ratio_rss_over_input\": " << jsonNumber(result.memoryRatio) << ",\n"
         << "  \"memory_limit\": 2.0,\n"
         << "  \"memory_pass\": " << (result.memoryPass ? "true" : "false") << "\n"
         << "}\n";
    writeTextFile(outDir + "/performance.json", json.str());
    return result;
}

struct MatrixProfile {
    std::string name;
    int points = 3;
    i64 length = 50000;
    f64 missingRate = 0.20;
    f64 spikeRate = 0.01;
    i64 capacity = 256;
    int segmentCount = 12;
    u64 seed = 810001ULL;
};

inline std::vector<MatrixProfile> matrixProfiles(bool quick) {
    std::vector<MatrixProfile> profiles = {
        {"01_min_capacity", 3, 50000, 0.20, 0.01, 256},
        {"02_capacity512", 3, 80000, 0.25, 0.01, 512},
        {"03_capacity1024", 4, 120000, 0.28, 0.01, 1024},
        {"04_points16", 16, 75000, 0.30, 0.01, 2048},
        {"05_mid_config", 12, 250000, 0.35, 0.01, 4096},
        {"06_points24", 24, 100000, 0.25, 0.01, 8192},
        {"07_length1m", 4, 1000000, 0.22, 0.01, 16384},
        {"08_max_points", 32, 50000, 0.20, 0.01, 32768},
        {"09_max_length_capacity", 3, 2000000, 0.20, 0.01, 65536},
        {"10_missing50", 6, 120000, 0.50, 0.01, 2048},
        {"11_missing10", 6, 120000, 0.10, 0.01, 2048},
    };
    if (quick) profiles.resize(3);
    return profiles;
}

struct MatrixProfileResult {
    MatrixProfile config;
    std::string status = "NOT_RUN";
    bool pass = false;
    int pointCount = 0;
    int acceptedCount = 0;
    f64 worstShareMae = 0.0;
    f64 worstShareMax = 0.0;
    f64 worstRelP50 = 0.0;
    f64 worstRelP90 = 0.0;
    f64 worstRelP99 = 0.0;
    bool recomputeOk = false;
    f64 elapsedMs = 0.0;
    std::string error;
};

inline f64 worstFinite(f64 current, f64 candidate) {
    return std::isfinite(candidate) ? std::max(current, candidate) : current;
}

inline bool runMatrix(const std::string& workDir, bool quick = false) {
    ensureDir(workDir + "/data");
    ensureDir(workDir + "/reports");
    const auto profiles = matrixProfiles(quick);
    std::ofstream csv(workDir + "/matrix-metrics.csv", std::ios::trunc);
    if (!csv) throw std::runtime_error("cannot write matrix metrics CSV");
    csv << "profile,status,pass,points,accepted,capacity,length,points_config,missing_rate,"
           "worst_share_mae,worst_share_max,worst_rel_p50,worst_rel_p90,worst_rel_p99,"
           "recompute_ok,elapsed_ms,error\n";

    std::vector<MatrixProfileResult> results;
    bool allPass = true;
    for (const MatrixProfile& profile : profiles) {
        std::cerr << "[matrix] " << profile.name << " P=" << profile.points
                  << " N=" << profile.length << " C=" << profile.capacity << "\n";
        MatrixProfileResult result;
        result.config = profile;
        const f64 start = nowMs();
        try {
            const std::string input = workDir + "/data/" + profile.name + ".vib.txt";
            GenConfig config;
            config.path = input;
            config.pointCount = profile.points;
            config.length = profile.length;
            config.missingRate = profile.missingRate;
            config.spikeRate = profile.spikeRate;
            config.segmentCount = profile.segmentCount;
            config.seed = profile.seed + static_cast<u64>(results.size()) * 1009ULL;
            config.datasetId = profile.name;
            generateDataset(config);

            const std::string outDir = workDir + "/reports/" + profile.name;
            RunAuditSummary summary = runAuditFile(input, outDir, profile.capacity);
            result.pointCount = summary.pointCount;
            result.acceptedCount = summary.acceptedCount;
            for (const PointBrief& point : summary.points) {
                result.worstShareMae = worstFinite(result.worstShareMae, point.shareMae);
                result.worstShareMax = worstFinite(result.worstShareMax, point.shareMax);
                result.worstRelP50 = worstFinite(result.worstRelP50, point.relP50);
                result.worstRelP90 = worstFinite(result.worstRelP90, point.relP90);
                result.worstRelP99 = worstFinite(result.worstRelP99, point.relP99);
            }
            const std::string firstPoint = summary.points.front().pointId;
            const std::string recomputePath = outDir + "/recompute/" + firstPoint + ".json";
            RecomputeOutcome recompute = recomputePoint(input, outDir, firstPoint, recomputePath);
            result.recomputeOk = recompute.reconciled && recompute.trustworthy;
            result.pass = summary.overallPass && result.recomputeOk &&
                          result.worstShareMae <= SHARE_MAE_LIMIT + 1e-12 &&
                          result.worstShareMax <= SHARE_MAX_LIMIT + 1e-12 &&
                          result.worstRelP50 <= LIMIT_P50 + 1e-12 &&
                          result.worstRelP90 <= LIMIT_P90 + 1e-12 &&
                          result.worstRelP99 <= LIMIT_P99 + 1e-12;
            result.status = result.pass ? "PASS" : "METRIC_FAILURE";
            if (!result.recomputeOk) result.error = "independent recompute mismatch";
        } catch (const std::exception& error) {
            result.status = "KERNEL_ERROR";
            result.pass = false;
            result.error = error.what();
        }
        result.elapsedMs = nowMs() - start;
        allPass = allPass && result.pass;
        results.push_back(result);
        csv << csvField(profile.name) << ','
            << result.status << ','
            << (result.pass ? 1 : 0) << ','
            << result.pointCount << ','
            << result.acceptedCount << ','
            << profile.capacity << ','
            << profile.length << ','
            << profile.points << ','
            << f17(profile.missingRate) << ','
            << metricCell(result.worstShareMae) << ','
            << metricCell(result.worstShareMax) << ','
            << metricCell(result.worstRelP50) << ','
            << metricCell(result.worstRelP90) << ','
            << metricCell(result.worstRelP99) << ','
            << (result.recomputeOk ? 1 : 0) << ','
            << f17(result.elapsedMs) << ','
            << csvField(result.error) << '\n';
        csv.flush();
        std::cerr << "[matrix] " << profile.name << " -> " << result.status
                  << " (" << f17(result.elapsedMs) << " ms)\n";
    }
    csv.close();

    std::ostringstream json;
    json << "{\n  \"schema\": \"vib-matrix-summary/1\",\n"
         << "  \"quick\": " << (quick ? "true" : "false") << ",\n"
         << "  \"all_pass\": " << (allPass ? "true" : "false") << ",\n"
         << "  \"profiles\": [\n";
    for (size_t i = 0; i < results.size(); ++i) {
        const MatrixProfileResult& result = results[i];
        json << "    {\"name\": " << jsonString(result.config.name)
             << ", \"status\": " << jsonString(result.status)
             << ", \"pass\": " << (result.pass ? "true" : "false")
             << ", \"points\": " << result.pointCount
             << ", \"accepted\": " << result.acceptedCount
             << ", \"capacity\": " << result.config.capacity
             << ", \"length\": " << result.config.length
             << ", \"point_count_config\": " << result.config.points
             << ", \"missing_rate\": " << jsonNumber(result.config.missingRate)
             << ", \"worst_share_mae\": " << jsonNumber(result.worstShareMae)
             << ", \"worst_share_max\": " << jsonNumber(result.worstShareMax)
             << ", \"worst_rel_p50\": " << jsonNumber(result.worstRelP50)
             << ", \"worst_rel_p90\": " << jsonNumber(result.worstRelP90)
             << ", \"worst_rel_p99\": " << jsonNumber(result.worstRelP99)
             << ", \"recompute_ok\": " << (result.recomputeOk ? "true" : "false")
             << ", \"elapsed_ms\": " << jsonNumber(result.elapsedMs)
             << ", \"error\": " << jsonString(result.error) << "}"
             << (i + 1 == results.size() ? "\n" : ",\n");
    }
    json << "  ]\n}\n";
    writeTextFile(workDir + "/matrix-summary.json", json.str());
    return allPass;
}

inline bool runAllWorkflow(const std::string& root) {
    ensureDir(root);
    const std::string dataDir = root + "/data";
    const std::string reportRoot = root + "/reports";
    ensureDir(dataDir);
    ensureDir(reportRoot);

    std::vector<std::string> verdictLines;
    bool overall = true;
    auto record = [&](bool passed, const std::string& message) {
        verdictLines.push_back(std::string(passed ? "PASS" : "FAIL") + " | " + message);
        overall = overall && passed;
        std::cout << (passed ? "[PASS] " : "[FAIL] ") << message << "\n";
    };

    const std::string mainInput = dataDir + "/main.vib.txt";
    GenConfig mainConfig;
    mainConfig.path = mainInput;
    mainConfig.pointCount = 3;
    mainConfig.length = 180000;
    mainConfig.missingRate = 0.28;
    mainConfig.spikeRate = 0.01;
    mainConfig.segmentCount = 12;
    mainConfig.seed = 20261209ULL;
    mainConfig.datasetId = "main-alternating";
    generateDataset(mainConfig);
    const std::string mainDir = reportRoot + "/main";
    PerformanceResult performance = runPerformanceCheck(mainInput, mainDir, 2048);
    record(performance.timePass,
           "main performance time ratio " + f17(performance.timeRatio) + " <= 3.0");
    record(performance.memoryPass,
           "main peak RSS/input " + f17(performance.memoryRatio) + " <= 2.0");
    record(performance.audit.overallPass,
           "main 3 points x 180000 cycles: conservation, shares and quantiles pass");

    for (int point = 0; point < mainConfig.pointCount; ++point) {
        const std::string pointId = "P" + leftPad3(point + 1);
        const std::string recomputePath = mainDir + "/recompute/" + pointId + ".json";
        RecomputeOutcome recompute = recomputePoint(mainInput, mainDir, pointId, recomputePath);
        record(recompute.reconciled && recompute.trustworthy,
               "independent recompute matches first run for " + pointId +
               " (p50=" + metricCell(recompute.relP50) +
               ", p90=" + metricCell(recompute.relP90) +
               ", p99=" + metricCell(recompute.relP99) + ")");
    }

    struct CoverageCase { std::string name; f64 missingRate; i64 capacity; u64 seed; };
    const std::vector<CoverageCase> coverageCases = {
        {"coverage10", 0.10, 1024, 91001ULL},
        {"coverage50", 0.50, 1024, 91050ULL},
    };
    for (const CoverageCase& coverage : coverageCases) {
        const std::string input = dataDir + "/" + coverage.name + ".vib.txt";
        GenConfig config;
        config.path = input;
        config.pointCount = 3;
        config.length = 120000;
        config.missingRate = coverage.missingRate;
        config.spikeRate = 0.01;
        config.segmentCount = 12;
        config.seed = coverage.seed;
        config.datasetId = coverage.name;
        generateDataset(config);
        const std::string outDir = reportRoot + "/" + coverage.name;
        RunAuditSummary summary = runAuditFile(input, outDir, coverage.capacity);
        record(summary.overallPass,
               coverage.name + " missing coverage " + f17(coverage.missingRate) +
               " meets unchanged p50/p90/p99 and share limits");
        RecomputeOutcome recompute = recomputePoint(input, outDir, "P001",
                                                    outDir + "/recompute/P001.json");
        record(recompute.reconciled && recompute.trustworthy,
               coverage.name + " recompute P001 reconciles");
    }

    generateBoundaryFixtures(dataDir + "/boundary");
    struct BoundaryCase {
        std::string file;
        std::string pointId;
        std::string reportName;
        bool expectedAccepted;
        std::string expectedAdjudication;
    };
    const std::vector<BoundaryCase> boundaryCases = {
        {"zero_point.vib.txt", "B-ZERO-POINT", "boundary-zero-point", true, "ACCEPTED"},
        {"constant_point.vib.txt", "B-CONSTANT", "boundary-constant-point", true, "ACCEPTED"},
        {"single_point.vib.txt", "B-SINGLE", "boundary-single-point", true, "BOUNDARY_ALL_VALID_RETAINED"},
        {"zero_segment.vib.txt", "B-ZERO-SEGMENT", "boundary-zero-segment", true, "ACCEPTED"},
        {"all_missing.vib.txt", "B-ALL-MISSING", "boundary-all-missing", false, "REJECTED_ALL_MISSING"},
    };
    for (const BoundaryCase& boundary : boundaryCases) {
        const std::string input = dataDir + "/boundary/" + boundary.file;
        const std::string outDir = reportRoot + "/" + boundary.reportName;
        RunAuditSummary summary = runAuditFile(input, outDir, 256);
        const PointBrief* brief = nullptr;
        for (const PointBrief& candidate : summary.points) {
            if (candidate.pointId == boundary.pointId) brief = &candidate;
        }
        bool ruled = brief != nullptr && brief->accepted == boundary.expectedAccepted &&
                      brief->adjudication == boundary.expectedAdjudication;
        record(ruled, "boundary ruling " + boundary.pointId + " -> " +
               (brief ? brief->adjudication : "MISSING_POINT"));
        RecomputeOutcome recompute = recomputePoint(
            input, outDir, boundary.pointId, outDir + "/recompute/" + boundary.pointId + ".json");
        record(recompute.reconciled && recompute.trustworthy == boundary.expectedAccepted,
               "boundary recompute " + boundary.pointId + " is consistent with ruling");
    }

    const bool matrixPass = runMatrix(root + "/matrix", false);
    record(matrixPass, "multi-tier matrix covers P=3..32, N=50000..2000000, C=256..65536");

    std::ostringstream verdict;
    verdict << "VIB-AUDIT FULL ACCEPTANCE VERDICT\n";
    verdict << "generated_at_utc: " << currentUtcTimestamp() << "\n";
    for (const std::string& line : verdictLines) verdict << line << '\n';
    verdict << (overall ? "OVERALL: PASS\n" : "OVERALL: FAIL\n");
    writeTextFile(root + "/FINAL_VERDICT.txt", verdict.str());
    std::cout << verdict.str();
    return overall;
}

} // namespace vib
