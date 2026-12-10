#include "adjudicator.hpp"
#include "loader.hpp"
#include "report.hpp"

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

}  // namespace

int main(int argc, char** argv) {
    try {
        std::string dataDirectory = optionValue(argc, argv, "--data", "data");
        std::string trialsPath = optionValue(argc, argv, "--trials", "");
        std::string ledgerPath = optionValue(argc, argv, "--ledger", "");
        std::string outDirectory = optionValue(argc, argv, "--outdir", "reports");

        Dataset dataset;
        if (!trialsPath.empty()) {
            dataset = loadDataset(trialsPath, ledgerPath);
        } else {
            dataset = loadDatasetFromDirectory(dataDirectory);
        }

        Report report = adjudicateDataset(dataset);
        writeReports(report, dataset, outDirectory);

        std::cout << "batch_decision=" << report.batchDecision << "\n";
        std::cout << "rounds comparable/retest/not_comparable: "
                  << report.roundsComparable << "/" << report.roundsRetest << "/"
                  << report.roundsNotComparable << "\n";
        std::cout << "parts release/conditional/retest/hold: "
                  << report.partsReleasable << "/" << report.partsConditional << "/"
                  << report.partsRetest << "/" << report.partsHold << "\n";
        std::cout << "outlier_flags=" << report.outliers.size()
                  << " missing_flags=" << report.missing.size()
                  << " duplicates=" << report.duplicates.size() << "\n";
        std::cout << "total_ms=" << report.totalAdjudicationMs
                  << " p95_round_ms=" << report.p95RoundMsNearestRank
                  << " peak_rss_kib=" << report.peakRssKib << "\n";
        std::cout << "reports written to " << outDirectory << "\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "gsb_adjudicate failed: " << error.what() << "\n";
        return 1;
    }
}
