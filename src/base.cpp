#include "egk/egk.hpp"

#include <stdexcept>

namespace egk {

const char* valueName(Value v) noexcept {
  switch (v) {
    case Value::Loss:
      return "loss";
    case Value::Draw:
      return "draw";
    case Value::Win:
      return "win";
  }
  return "draw";
}

Value parseValue(std::string_view s) {
  if (s == "win") return Value::Win;
  if (s == "loss") return Value::Loss;
  if (s == "draw") return Value::Draw;
  throw std::runtime_error("bad value token");
}

const char* reasonName(Reason r) noexcept {
  switch (r) {
    case Reason::NotExpandedTerminal:
      return "not_expanded_terminal";
    case Reason::NotExpandedCutoff:
      return "not_expanded_cutoff";
    case Reason::CutoffStop:
      return "cutoff_stop";
    case Reason::Cycle:
      return "cycle";
    case Reason::Duplicate:
      return "duplicate";
    case Reason::Inferior:
      return "inferior";
    case Reason::BestKept:
      return "best_kept";
  }
  return "best_kept";
}

uint64_t fnv1a(std::string_view s) noexcept {
  uint64_t h = 1469598103934665603ULL;
  for (unsigned char c : s) {
    h ^= c;
    h *= 1099511628211ULL;
  }
  return h;
}

}  // namespace egk
