#include "generator.hpp"
#include "loader.hpp"

#include <cstdint>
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

int intOption(int argc, char** argv, const std::string& name, int fallback) {
    std::string value = optionValue(argc, argv, name, "");
    if (value.empty()) return fallback;
    return std::stoi(value);
}

uint64_t seedOption(int argc, char** argv, const std::string& name, uint64_t fallback) {
    std::string value = optionValue(argc, argv, name, "");
    if (value.empty()) return fallback;
    return static_cast<uint64_t>(std::stoull(value));
}

}  // namespace

int main(int argc, char** argv) {
    try {
        GenConfig config;
        config.partsPerRound = intOption(argc, argv, "--parts", 10);
        config.rounds = intOption(argc, argv, "--rounds", 10);
        config.seed = seedOption(argc, argv, "--seed", 20261210ULL);
        std::string outDirectory = optionValue(argc, argv, "--out", "data");

        if (config.partsPerRound < 4 || config.partsPerRound > 200) {
            std::cerr << "gsb_gen: --parts must be between 4 and 200\n";
            return 2;
        }

        InjectionManifest manifest;
        Dataset dataset = generateDataset(config, &manifest);
        writeGeneratedFiles(dataset, manifest, outDirectory);

        std::cout << "generated " << dataset.rounds.size() << " rounds, "
                  << dataset.ledger.size() << " ledger parts, "
                  << manifest.outliers.size() << " outlier injections, "
                  << manifest.missing.size() << " missing injections\n";
        std::cout << "wrote trials.json, truth_ledger.json, ground_truth.json to "
                  << outDirectory << "\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "gsb_gen failed: " << error.what() << "\n";
        return 1;
    }
}
