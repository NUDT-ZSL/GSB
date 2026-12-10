#pragma once

#include "data.hpp"
#include "jsonmini.hpp"

#include <string>

namespace gsb {

Dataset generateDataset(const GenConfig& config, InjectionManifest* manifestOut = nullptr);

void writeGeneratedFiles(const Dataset& dataset, const InjectionManifest& manifest,
                        const std::string& directory);

Json manifestToJson(const InjectionManifest& manifest);

}  // namespace gsb
