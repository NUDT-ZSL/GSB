#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <string>

namespace {

std::string gbStation() {
  // 东站 encoded as GB18030.
  return std::string("\xB6\xAB\xD5\xBE", 4);
}

void usage() {
  std::cout
      << "gsb_gen - deterministic maintenance-progress stream generator\n"
      << "Usage: gsb_gen [--docs N] [--sections N]\n";
}

}  // namespace

int main(int argc, char** argv) {
  std::uint64_t docs = 1;
  std::uint64_t sections = 50000;
  for (int i = 1; i < argc; ++i) {
    const std::string arg = argv[i];
    auto next = [&](std::uint64_t* out) {
      if (i + 1 >= argc) {
        return false;
      }
      char* end = nullptr;
      const unsigned long long value =
          std::strtoull(argv[++i], &end, 10);
      if (*end != '\0' || value == 0) {
        return false;
      }
      *out = value;
      return true;
    };
    if (arg == "--docs") {
      if (!next(&docs)) {
        usage();
        return 2;
      }
    } else if (arg == "--sections") {
      if (!next(&sections)) {
        usage();
        return 2;
      }
    } else if (arg == "--help" || arg == "-h") {
      usage();
      return 0;
    } else {
      usage();
      return 2;
    }
  }

  std::ios::sync_with_stdio(false);
  const std::string gb = gbStation();
  std::uint64_t bytes = 0;
  for (std::uint64_t d = 0; d < docs; ++d) {
    std::cout << "<?xml version=\"1.0\" encoding=\"GB18030\"?>"
                 "<progress document-id=\"gen-" << d << "\">"
                 "<station name=\"" << (d % 2 == 0 ? gb : "京")
              << "\"><interval id=\"I-" << (d % 17) << "\">\n";
    for (std::uint64_t s = 0; s < sections; ++s) {
      const std::uint64_t id = d * sections + s;
      if (s % 997 == 0 && s > 0) {
        std::cout << "<!-- boundary comment " << id
                  << " 断面 --><work-section id=\"S-" << id
                  << "\" station=\"" << gb << "\" interval=\"I-" << (d % 17)
                  << "\" start=\"01:00\" end=\"02:00\" status=\"planned\" "
                     "budget=\""
                  << (s % 11) << "\"/>\n";
        std::cout << "<cancel section-id=\"S-" << (id - 1) << "\"/>"
                     "<correction section-id=\"S-"
                  << (id - 1) << "\" start=\"03:00\" end=\"04:00\"/>\n";
      } else if (s % 1013 == 0) {
        std::cout << "<work-section id=\"S-" << id
                  << "\" length=\"1\" station=\"" << gb
                  << "\" interval=\"I-" << (d % 17)
                  << "\" start=\"01:00\" end=\"02:00\" status=\"planned\" "
                     "budget=\"2\">malformed</work-section>\n";
      } else {
        std::cout << "<work-section id=\"S-" << id << "\" station=\""
                  << (s % 3 == 0 ? gb : "京") << "\" interval=\"I-"
                  << (d % 17) << "\" start=\"00:0" << (s % 10)
                  << "\" end=\"01:0" << ((s + 1) % 10)
                  << "\" status=\"planned\" budget=\"" << (s % 7)
                  << "\"/>\n";
      }
      if ((s & 4095) == 0) {
        bytes += 16384;
      }
    }
    std::cout << "</interval></station></progress>\n";
  }
  (void)bytes;
  return 0;
}
