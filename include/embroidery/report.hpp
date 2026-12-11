#pragma once

#include "embroidery/model.hpp"

#include <string>

namespace embroidery {

std::string RenderReportJson(const AnalysisResult& result);
void WriteCellsCsv(const AnalysisResult& result, const std::string& path);

}  // namespace embroidery
