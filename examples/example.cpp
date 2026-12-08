#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>

#include "gsb/AccountJson.h"
#include "gsb/Compare.h"
#include "gsb/Decoder.h"
#include "gsb/Generator.h"
#include "gsb/TruthJson.h"

namespace {

std::string optionValue(int argc, char** argv, const std::string& name,
                        const std::string& defaultValue) {
    for (int i = 1; i < argc; ++i) {
        if (name == argv[i] && i + 1 < argc) return argv[i + 1];
    }
    return defaultValue;
}

void writeAccountJson(const std::string& path, const std::vector<gsb::FrameAccount>& accounts) {
    gsb::JsonValue root = gsb::JsonValue::array();
    for (const gsb::FrameAccount& account : accounts) {
        root.push(gsb::frameAccountToJson(account, true));
    }
    std::ofstream output(path, std::ios::binary | std::ios::trunc);
    output << root.dump(2) << '\n';
}

}  // namespace

int main(int argc, char** argv) {
    try {
        const std::string outputDirectory = optionValue(argc, argv, "--out", "work/example");
        const std::uint64_t seed = static_cast<std::uint64_t>(
            std::stoull(optionValue(argc, argv, "--seed", "20261209")));

        std::filesystem::create_directories(outputDirectory);
        const std::string archivePath =
            (std::filesystem::path(outputDirectory) / "archive.gsb").string();
        const std::string truthPath =
            (std::filesystem::path(outputDirectory) / "truth.json").string();
        const std::string accountJsonlPath =
            (std::filesystem::path(outputDirectory) / "account.jsonl").string();
        const std::string repeatAccountJsonlPath =
            (std::filesystem::path(outputDirectory) / "account-repeat.jsonl").string();
        const std::string accountJsonPath =
            (std::filesystem::path(outputDirectory) / "account.json").string();
        const std::string comparisonPath =
            (std::filesystem::path(outputDirectory) / "comparison.txt").string();
        const std::string reportPath =
            (std::filesystem::path(outputDirectory) / "comparison-report.json").string();

        std::cout << "Generating deterministic demo corpus under " << outputDirectory
                  << " seed=" << seed << "...\n";
        gsb::generateProfile(gsb::profileDemo(), outputDirectory, seed);

        std::vector<gsb::FrameAccount> accounts;
        std::ofstream accountOutput(accountJsonlPath, std::ios::binary | std::ios::trunc);
        const gsb::DecodeSummary summary = gsb::decodeArchive(
            archivePath, gsb::DecodeOptions{}, [&](const gsb::FrameAccount& frame) {
                gsb::FrameAccount account = frame;
                accountOutput << gsb::accountJsonLine(account);
                accounts.push_back(account);
            });
        accountOutput.close();
        writeAccountJson(accountJsonPath, accounts);

        std::ofstream repeatOutput(repeatAccountJsonlPath, std::ios::binary | std::ios::trunc);
        gsb::decodeArchive(archivePath, gsb::DecodeOptions{},
                           [&](const gsb::FrameAccount& frame) {
                               gsb::FrameAccount account = frame;
                               repeatOutput << gsb::accountJsonLine(account);
                           });
        repeatOutput.close();
        const std::string firstAccountBytes = gsb::readTextFile(accountJsonlPath);
        const std::string repeatAccountBytes = gsb::readTextFile(repeatAccountJsonlPath);
        const bool deterministic = firstAccountBytes == repeatAccountBytes;
        std::cout << "Repeat decode account bytes identical: " << (deterministic ? "YES" : "NO")
                  << "\n";

        const gsb::TruthManifest truth = gsb::loadTruthManifest(truthPath);
        const gsb::ComparisonReport report =
            gsb::compareManifests(truth, accounts, &summary);
        const std::string comparisonText = gsb::buildComparisonText(truth, accounts, report);
        std::ofstream comparisonOutput(comparisonPath, std::ios::binary | std::ios::trunc);
        comparisonOutput << comparisonText;
        std::ofstream reportOutput(reportPath, std::ios::binary | std::ios::trunc);
        reportOutput << report.toJson().dump(2) << '\n';

        std::cout << comparisonText << '\n';
        std::cout << report.summaryLine() << "\n";
        std::cout << "Files:\n  " << truthPath << "\n  " << accountJsonPath << "\n  "
                  << accountJsonlPath << "\n  " << comparisonPath << "\n  " << reportPath << "\n";
        if (!deterministic) return 1;
        return report.pass ? 0 : 1;
    } catch (const std::exception& error) {
        std::cerr << "example failed: " << error.what() << '\n';
        return 2;
    }
}
