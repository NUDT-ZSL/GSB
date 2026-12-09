#pragma once

#include <cstdlib>
#include <iostream>
#include <string>

namespace landscape::cli {

inline std::string option_value(int argc, char** argv, const std::string& name,
                               const std::string& fallback = "") {
  for (int i = 1; i < argc; ++i) {
    const std::string argument = argv[i];
    if (argument == name && i + 1 < argc) return argv[++i];
    const std::string prefix = name + "=";
    if (argument.rfind(prefix, 0) == 0) return argument.substr(prefix.size());
  }
  return fallback;
}

inline bool has_option(int argc, char** argv, const std::string& name) {
  for (int i = 1; i < argc; ++i) {
    if (name == argv[i]) return true;
    if (std::string(argv[i]).rfind(name + "=", 0) == 0) return true;
  }
  return false;
}

inline int parse_int(const std::string& value, int fallback) {
  if (value.empty()) return fallback;
  try {
    return std::stoi(value);
  } catch (...) {
    return fallback;
  }
}

inline void fail(const std::string& message) {
  std::cerr << "error: " << message << '\n';
  std::exit(2);
}

}  // namespace landscape::cli
