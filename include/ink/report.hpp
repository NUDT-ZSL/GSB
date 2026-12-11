#pragma once

#include "ink/types.hpp"

#include <ostream>
#include <string>
#include <string_view>

namespace ink {

void write_ledger_json(std::ostream& out, const SessionResult& result,
                       std::string_view source_name, bool include_chunks);
void write_return_jsonl(std::ostream& out, const SessionResult& result);
void write_ingest_jsonl(std::ostream& out, const SessionResult& result);

std::string json_escape(std::string_view value);

}  // namespace ink
