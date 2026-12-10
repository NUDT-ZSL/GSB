#pragma once

#include <istream>
#include <string>

#include "phyto/types.hpp"

namespace phyto {

class LedgerParser {
 public:
  explicit LedgerParser(ParseConfig config = {});

  bool parse_stream(std::istream& input, ParsedState& out, std::string& error);
  bool parse_file(const std::string& path, ParsedState& out, std::string& error);
  bool load_taxonomy(const std::string& path, ParsedState& out, std::string& error);
  bool load_length_spec(const std::string& path, ParsedState& out, std::string& error);
  bool load_previous_report(const std::string& path, PriorReport& out, std::string& error);

 private:
  ParseConfig config_;
};

bool parse_decimal_fp(const std::string& text, i64& out, std::string* error = nullptr);
bool parse_integer(const std::string& text, i64& out);
bool parse_bool_flag(const std::string& text, bool& out);

}  // namespace phyto
