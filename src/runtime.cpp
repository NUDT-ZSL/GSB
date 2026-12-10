#include "nightpatrol/runtime.hpp"

#include <fstream>
#include <string>
#include <sys/resource.h>

namespace nightpatrol {

std::uint64_t read_peak_rss_kib() {
  std::ifstream status("/proc/self/status");
  std::string line;
  while (std::getline(status, line)) {
    if (line.rfind("VmHWM:", 0) == 0) {
      std::size_t colon = line.find(':');
      return static_cast<std::uint64_t>(std::stoull(line.substr(colon + 1)));
    }
  }
  struct rusage usage {};
  if (getrusage(RUSAGE_SELF, &usage) == 0) {
    return static_cast<std::uint64_t>(usage.ru_maxrss);
  }
  return 0;
}

}  // namespace nightpatrol
