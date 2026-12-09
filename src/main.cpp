#include "vib_workflow.hpp"

#include <cstdlib>

using namespace vib;

namespace {

void printUsage() {
    std::cout <<
        "VIB-AUDIT fixed-capacity vibration archive verification kernel\n\n"
        "Usage:\n"
        "  vib_audit selftest\n"
        "  vib_audit gen-dataset --out FILE --points N --length N --missing RATE\n"
        "                         --spike RATE --segments K --seed N\n"
        "  vib_audit gen-boundaries --dir DIR\n"
        "  vib_audit points --input FILE\n"
        "  vib_audit reference --input FILE\n"
        "  vib_audit audit --input FILE --out DIR --capacity C [--strict]\n"
        "  vib_audit perf --input FILE --out DIR --capacity C\n"
        "  vib_audit recompute --input FILE --run-dir DIR --point ID --out FILE\n"
        "  vib_audit matrix --work-dir DIR [--quick]\n"
        "  vib_audit run-all --work-dir DIR\n";
}

std::string optionValue(const std::vector<std::string>& args,
                        const std::string& name,
                        const std::string& fallback = "") {
    for (size_t i = 0; i + 1 < args.size(); ++i) {
        if (args[i] == name) return args[i + 1];
    }
    return fallback;
}

std::string metricText(f64 value) {
    return std::isfinite(value) ? f17(value) : "NA";
}

bool hasOption(const std::vector<std::string>& args, const std::string& name) {
    return std::find(args.begin(), args.end(), name) != args.end();
}

int runSelfTest() {
    {
        std::vector<f64> values = {0.0, 1.0, 2.0, 3.0};
        if (std::abs(quantileLinearSorted(values, 0.50) - 1.5) > 1e-12) {
            throw std::runtime_error("quantile p50 self-test failed");
        }
        if (std::abs(quantileLinearSorted(values, 0.99) - 2.97) > 1e-12) {
            throw std::runtime_error("quantile p99 self-test failed");
        }
    }
    {
        std::vector<i64> weights = {1, 1, 1};
        auto quotas = largestRemainderQuotas(weights, 7);
        if (quotas[0] + quotas[1] + quotas[2] != 7) {
            throw std::runtime_error("quota sum self-test failed");
        }
    }
    {
        if (relativeDeviation(0.0, 0.0) != 0.0 || relativeDeviation(1.0, 0.0) != 1.0) {
            throw std::runtime_error("zero relative deviation self-test failed");
        }
        if (fnv1aString("abc") != fnv1aString("abc")) {
            throw std::runtime_error("hash determinism self-test failed");
        }
    }

    const std::string input = "/tmp/vib-audit-selftest.vib.txt";
    const std::string runDir = "/tmp/vib-audit-selftest-run";
    std::filesystem::remove_all(runDir);
    GenConfig config;
    config.path = input;
    config.pointCount = 2;
    config.length = 20000;
    config.missingRate = 0.25;
    config.spikeRate = 0.01;
    config.segmentCount = 12;
    config.seed = 424242ULL;
    config.datasetId = "selftest";
    generateDataset(config);
    RunAuditSummary summary = runAuditFile(input, runDir, 256);
    if (!summary.overallPass) {
        throw std::runtime_error("end-to-end self-test audit did not pass");
    }
    RecomputeOutcome recompute = recomputePoint(input, runDir, "P001",
                                                runDir + "/recompute/P001.json");
    if (!recompute.reconciled || !recompute.trustworthy) {
        throw std::runtime_error("self-test recompute did not reconcile");
    }
    std::cout << "SELFTEST PASS: quantiles, allocation, hashes, generated audit and recompute\n";
    return 0;
}

} // namespace

int main(int argc, char** argv) {
    try {
        if (argc < 2) {
            printUsage();
            return 2;
        }
        const std::string command = argv[1];
        const std::vector<std::string> args(argv + 1, argv + argc);

        if (command == "selftest") {
            return runSelfTest();
        }
        if (command == "gen-boundaries") {
            generateBoundaryFixtures(optionValue(args, "--dir", "build/run/boundary-data"));
            std::cout << "boundary fixtures generated\n";
            return 0;
        }
        if (command == "gen-dataset") {
            GenConfig config;
            config.path = optionValue(args, "--out");
            if (config.path.empty()) throw std::runtime_error("gen-dataset requires --out");
            config.pointCount = std::stoi(optionValue(args, "--points", "3"));
            config.length = std::stoll(optionValue(args, "--length", "180000"));
            config.missingRate = std::stod(optionValue(args, "--missing", "0.28"));
            config.spikeRate = std::stod(optionValue(args, "--spike", "0.01"));
            config.segmentCount = std::stoi(optionValue(args, "--segments", "12"));
            config.seed = std::stoull(optionValue(args, "--seed", "20261209"));
            config.datasetId = optionValue(args, "--dataset-id", "cli-dataset");
            generateDataset(config);
            std::cout << "generated " << config.path << "\n";
            return 0;
        }
        if (command == "points") {
            const std::string input = optionValue(args, "--input");
            if (input.empty()) throw std::runtime_error("points requires --input");
            forEachPoint(input, [](const PointData& point) {
                std::cout << point.id << ' ' << point.declaredN << ' '
                          << point.segments.size() << " segments\n";
                return true;
            });
            return 0;
        }
        if (command == "reference") {
            const std::string input = optionValue(args, "--input");
            ReferenceScanResult reference = scanReference(input);
            std::cout << "reference rows=" << reference.rows
                      << " valid=" << reference.valid
                      << " missing=" << reference.missing
                      << " elapsed_ms=" << f17(reference.elapsedMs) << "\n";
            return 0;
        }
        if (command == "audit") {
            const std::string input = optionValue(args, "--input");
            const std::string out = optionValue(args, "--out");
            const i64 capacity = std::stoll(optionValue(args, "--capacity", "2048"));
            if (input.empty() || out.empty()) throw std::runtime_error("audit requires --input and --out");
            RunAuditSummary summary = runAuditFile(input, out, capacity);
            std::cout << "AUDIT " << (summary.overallPass ? "PASS" : "REJECTED")
                      << " points=" << summary.acceptedCount << '/' << summary.pointCount
                      << " elapsed_ms=" << f17(summary.elapsedMs)
                      << " peak_rss_kib=" << summary.peakRssKiB << "\n";
            for (const PointBrief& point : summary.points) {
                std::cout << "  " << point.pointId << ' ' << point.adjudication
                          << " share_mae=" << f17(point.shareMae)
                          << " share_max=" << f17(point.shareMax)
                          << " rel=" << metricText(point.relP50) << ','
                          << metricText(point.relP90) << ','
                          << metricText(point.relP99) << "\n";
            }
            return hasOption(args, "--strict") && !summary.overallPass ? 1 : 0;
        }
        if (command == "perf") {
            const std::string input = optionValue(args, "--input");
            const std::string out = optionValue(args, "--out");
            const i64 capacity = std::stoll(optionValue(args, "--capacity", "2048"));
            PerformanceResult performance = runPerformanceCheck(input, out, capacity);
            std::cout << "PERF time_ratio=" << f17(performance.timeRatio)
                      << " pass=" << (performance.timePass ? "1" : "0")
                      << " memory_ratio=" << f17(performance.memoryRatio)
                      << " pass=" << (performance.memoryPass ? "1" : "0") << "\n";
            return (performance.timePass && performance.memoryPass) ? 0 : 1;
        }
        if (command == "recompute") {
            const std::string input = optionValue(args, "--input");
            const std::string runDir = optionValue(args, "--run-dir");
            const std::string pointId = optionValue(args, "--point");
            const std::string out = optionValue(args, "--out");
            if (input.empty() || runDir.empty() || pointId.empty() || out.empty()) {
                throw std::runtime_error("recompute requires --input --run-dir --point --out");
            }
            RecomputeOutcome outcome = recomputePoint(input, runDir, pointId, out);
            std::cout << "RECOMPUTE " << outcome.verdict
                      << " reconciled=" << (outcome.reconciled ? "true" : "false")
                      << " trustworthy=" << (outcome.trustworthy ? "true" : "false")
                      << " rel=" << metricText(outcome.relP50) << ','
                      << metricText(outcome.relP90) << ','
                      << metricText(outcome.relP99) << '\n';
            for (const std::string& mismatch : outcome.mismatches) {
                std::cout << "  MISMATCH " << mismatch << "\n";
            }
            return outcome.reconciled ? 0 : 3;
        }
        if (command == "matrix") {
            const std::string workDir = optionValue(args, "--work-dir", "build/run/matrix");
            const bool pass = runMatrix(workDir, hasOption(args, "--quick"));
            std::cout << "MATRIX " << (pass ? "PASS" : "FAIL") << " reports=" << workDir << "\n";
            return pass ? 0 : 1;
        }
        if (command == "run-all") {
            const std::string workDir = optionValue(args, "--work-dir", "build/run");
            return runAllWorkflow(workDir) ? 0 : 1;
        }
        printUsage();
        return 2;
    } catch (const std::exception& error) {
        std::cerr << "ERROR: " << error.what() << '\n';
        return 2;
    }
}
