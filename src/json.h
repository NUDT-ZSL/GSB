#pragma once

#include <string>
#include <string_view>

#include "gsb/model.h"

namespace gsb::detail {

void appendJsonString(std::string& out, std::string_view value);
std::string jsonString(std::string_view value);
std::string jsonNumber(double value);
std::string snapshotToJson(const Snapshot& snapshot, bool pretty);

}  // namespace gsb::detail
