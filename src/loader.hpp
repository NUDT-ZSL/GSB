#pragma once

#include "data.hpp"

#include <string>

namespace gsb {

std::string readTextFile(const std::string& path);

Dataset loadDataset(const std::string& trialsPath, const std::string& ledgerPath);

Dataset loadDatasetFromDirectory(const std::string& directory);

void writeTextFile(const std::string& path, const std::string& content);

}  // namespace gsb
