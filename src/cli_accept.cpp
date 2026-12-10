#include "adjudicator.hpp"
#include "generator.hpp"
#include "jsonmini.hpp"
#include "loader.hpp"
#include "reference.hpp"
#include "report.hpp"

#include <sys/wait.h>
#include <unistd.h>

#include <cstdlib>
#include <filesystem>
#include <iostream>
#include <string>

using namespace gsb;

namespace {

std::string optionValue(int argc, char** argv, const std::string& name,
                        const std::string& fallback) {
    for (int i = 1; i + 1 < argc; ++i) {
        if (name == argv[i]) return argv[i + 1];
    }
    return fallback;
}

double measureFreshProcessPeakRssKib(const std::string& scaleDirectory) {
    pid_t pid = fork();
    if (pid < 0) throw std::runtime_error("fork failed for memory probe");
    if (pid == 0) {
        try {
            Dataset dataset = loadDataset(scaleDirectory + "/trials.json",
                                          scaleDirectory + "/truth_ledger.json");
            Report report = adjudicateDataset(dataset);
            writeReports(report, dataset, scaleDirectory + "/reports");
            Json metrics = Json::objectValue();
            metrics.set("peak_rss_kib", Json::numberValue(report.peakRssKib));
            metrics.set("total_adjudication_ms",
                        Json::numberValue(report.totalAdjudicationMs));
            writeTextFile(scaleDirectory + "/process_metrics.json", metrics.dump(2));
            _exit(0);
        } catch (const std::exception& error) {
            std::cerr << "memory probe child failed: " << error.what() << "\n";
            _exit(2);
        }
    }

    int status = 0;
    waitpid(pid, &status, 0);
    if (!WIFEXITED(status) || WEXITSTATUS(status) != 0) {
        throw std::runtime_error("memory probe child exited abnormally");
    }
    Json metrics = Json::parse(readTextFile(scaleDirectory + "/process_metrics.json"));
    const Json* peak = metrics.find("peak_rss_kib");
    if (peak == nullptr || !peak->isNumber()) {
        throw std::runtime_error("missing peak_rss_kib in process metrics");
    }
    return peak->number;
}

void finalizeMetrics(AcceptanceMetrics& metrics, double peakRssKib,
                     double memoryGrowthRatio, bool includeGrowth,
                     bool completenessOk) {
    metrics.peakRssKib = peakRssKib;
    metrics.memoryAbsolutePass = peakRssKib <= 192.0 * 1024.0;
    metrics.memoryGrowthRatio = memoryGrowthRatio;
    metrics.memoryGrowthPass = !includeGrowth || memoryGrowthRatio <= 2.0;

    if (!metrics.memoryAbsolutePass) {
        metrics.failures.push_back("峰值常驻 " + std::to_string(peakRssKib) +
                                   " KiB 超过 192 MiB");
    }
    if (includeGrowth && !metrics.memoryGrowthPass) {
        metrics.failures.push_back("10→40 件内存增幅 " +
                                   std::to_string(memoryGrowthRatio) + " 超过 2.0 倍");
    }
    if (!completenessOk) {
        metrics.failures.push_back("轮次或工件覆盖不完整，存在跳过判定");
    }

    metrics.qualityCoveragePass =
        metrics.coverage.outlierCovered == metrics.coverage.outlierInjections &&
        metrics.coverage.missingCovered == metrics.coverage.missingInjections &&
        metrics.coverage.allRoundsHaveVerdict;
    if (!metrics.qualityCoveragePass) {
        metrics.failures.push_back("极端/缺失注入覆盖不完整或存在无判定轮次");
    }

    metrics.allPassed =
        metrics.roundAgreementPass && metrics.intactFalseFailPass && metrics.flipPass &&
        metrics.releaseFloorPass && metrics.noBlanketPass && metrics.duplicatePass &&
        metrics.timingP95Pass && metrics.timingTotalPass && metrics.qualityCoveragePass &&
        metrics.memoryAbsolutePass && metrics.memoryGrowthPass && completenessOk;
}

}  // namespace

int main(int argc, char** argv) {
    try {
        std::string workdir = optionValue(argc, argv, "--workdir", "accept-work");
        std::string outFile = optionValue(argc, argv, "--out", "acceptance_report.json");
        std::filesystem::create_directories(workdir);
        std::filesystem::create_directories(
            std::filesystem::path(outFile).parent_path().empty()
                ? std::filesystem::path(".")
                : std::filesystem::path(outFile).parent_path());

        struct ScaleRun {
            int parts;
            AcceptanceMetrics metrics;
            double peakRssKib = 0.0;
            int partsTotal = 0;
        };
        std::vector<ScaleRun> runs;

        for (int parts : {10, 40}) {
            std::string scaleDirectory = workdir + "/n" + std::to_string(parts);
            std::filesystem::create_directories(scaleDirectory);

            GenConfig config;
            config.partsPerRound = parts;
            config.rounds = 10;
            config.seed = 20261210ULL;

            InjectionManifest manifest;
            Dataset dataset = generateDataset(config, &manifest);
            writeGeneratedFiles(dataset, manifest, scaleDirectory);

            Report report = adjudicateDataset(dataset);
            AcceptanceMetrics metrics =
                computeAcceptanceMetrics(dataset, report,
                                         "parts_per_round=" + std::to_string(parts));
            metrics.coverage = checkInjectionCoverage(dataset, report, manifest);

            double peakRssKib = measureFreshProcessPeakRssKib(scaleDirectory);
            int expectedDistinct = 2 * parts - 1;
            bool completenessOk =
                static_cast<int>(report.rounds.size()) == 10 &&
                report.partsTotal == expectedDistinct;
            if (!completenessOk) {
                metrics.failures.push_back(
                    "覆盖不完整：rounds=" + std::to_string(report.rounds.size()) +
                    " parts=" + std::to_string(report.partsTotal) +
                    " expectedParts=" + std::to_string(expectedDistinct));
            }
            ScaleRun run;
            run.parts = parts;
            run.metrics = std::move(metrics);
            run.peakRssKib = peakRssKib;
            run.partsTotal = report.partsTotal;
            runs.push_back(std::move(run));
        }

        double growthRatio = runs[1].peakRssKib / std::max(1.0, runs[0].peakRssKib);
        bool complete10 = runs[0].partsTotal == 19 && runs[0].metrics.rounds == 10;
        bool complete40 = runs[1].partsTotal == 79 && runs[1].metrics.rounds == 10;
        finalizeMetrics(runs[0].metrics, runs[0].peakRssKib, growthRatio, true, complete10);
        finalizeMetrics(runs[1].metrics, runs[1].peakRssKib, growthRatio, false, complete40);

        Json combined = Json::objectValue();
        combined.set("schema", Json::stringValue("gsb-acceptance-report/1"));
        combined.set("seed", Json::numberValue(20261210));
        combined.set("memory_growth_ratio_10_to_40", Json::numberValue(growthRatio));
        combined.set("overall_pass",
                     Json::boolValue(runs[0].metrics.allPassed &&
                                     runs[1].metrics.allPassed));
        combined.set("n10", acceptanceMetricsToJson(runs[0].metrics));
        combined.set("n40", acceptanceMetricsToJson(runs[1].metrics));
        writeTextFile(outFile, combined.dump(2));

        std::cout << "acceptance n10: agreement="
                  << runs[0].metrics.agreementMatches << "/10 flipMax="
                  << runs[0].metrics.maxFlipRatio << " releasable="
                  << runs[0].metrics.kernelReleasableParts << "/ledger="
                  << runs[0].metrics.ledgerSupportedParts << " dupUnmarked="
                  << runs[0].metrics.duplicateUnmarked << " p95="
                  << runs[0].metrics.p95Ms << "ms rss=" << runs[0].peakRssKib
                  << "KiB pass=" << runs[0].metrics.allPassed << "\n";
        std::cout << "acceptance n40: agreement="
                  << runs[1].metrics.agreementMatches << "/10 flipMax="
                  << runs[1].metrics.maxFlipRatio << " releasable="
                  << runs[1].metrics.kernelReleasableParts << "/ledger="
                  << runs[1].metrics.ledgerSupportedParts << " p95="
                  << runs[1].metrics.p95Ms << "ms rss=" << runs[1].peakRssKib
                  << "KiB pass=" << runs[1].metrics.allPassed << "\n";
        std::cout << "memory growth ratio=" << growthRatio
                  << " (limit 2.0); report written to " << outFile << "\n";

        bool overall = runs[0].metrics.allPassed && runs[1].metrics.allPassed;
        if (!overall) {
            for (const std::string& failure : runs[0].metrics.failures)
                std::cerr << "n10 failure: " << failure << "\n";
            for (const std::string& failure : runs[1].metrics.failures)
                std::cerr << "n40 failure: " << failure << "\n";
        }
        return overall ? 0 : 1;
    } catch (const std::exception& error) {
        std::cerr << "gsb_accept failed: " << error.what() << "\n";
        return 2;
    }
}
