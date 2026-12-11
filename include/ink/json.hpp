#pragma once

#include "ink/types.hpp"

#include <cstdint>
#include <string>
#include <string_view>

namespace ink {

struct ParsedNotification {
    std::string message_id;
    std::string print_id;
    std::string order_id;
    std::uint32_t declared_depth = 0;
    std::uint32_t actual_depth = 0;
    std::uint64_t member_count = 0;
    std::uint32_t max_members_per_object = 0;
    std::string expanded_value;
    std::uint64_t expanded_bytes = 0;
    std::string marker;
    bool has_ref = false;
    std::string ref;
    Shape shape = Shape::Normal;
    std::vector<BudgetHit> budget_hits;
    bool ok = false;
    std::uint32_t error_level = 0;
    std::uint32_t error_payload_offset = 0;
    std::string error;
};

struct JsonParseContext {
    const Budgets& budgets;
    std::uint64_t absolute_payload_base = 0;
    std::string_view payload;
};

ParsedNotification parse_notification(const JsonParseContext& context);

std::uint32_t crc32(std::string_view bytes);

}  // namespace ink
