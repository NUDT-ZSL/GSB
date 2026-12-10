#pragma once

#include "wxarchive/types.hpp"

#include <string_view>

namespace wxarchive {

ParseResult parse_metar(std::string_view body, std::string_view declared_type,
                        std::string_view declared_station,
                        const UnitHints& unit_hints);

}  // namespace wxarchive
