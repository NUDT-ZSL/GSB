#include "glacier/reachability.hpp"

#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <unistd.h>

namespace {

int failures = 0;

void Check(bool condition, const std::string& message) {
  if (!condition) {
    std::cerr << "FAIL: " << message << '\n';
    ++failures;
  }
}

std::filesystem::path WriteTemp(std::string_view name, std::string_view body) {
  const auto path = std::filesystem::temp_directory_path() / std::string(name);
  std::ofstream out(path, std::ios::binary);
  out << body;
  return path;
}

constexpr std::string_view kSegments =
    "segment_id\tobservation_start\tobservation_end\tupstream_refs\t"
    "downstream_refs\tvalid_weight\tmissing_flag\n"
    "A\t0\t1\t\tB\t1\t0\n"
    "B\t1\t2\tA\tC,E\t1\t0\n"
    "C\t2\t3\tB\tD\t1\t0\n"
    "D\t3\t4\tC\t\t1\t0\n"
    "E\t1\t2\tB\tF\t1\t0\n"
    "F\t2\t3\tE\t\t0\t0\n"
    "X\t0\t1\t\tY\t1\t0\n"
    "Y\t1\t2\tX\tX\t1\t0\n"
    "P\t0\t1\t\tP\t1\t0\n"
    "Q\t0\t1\t\tR\t1\t1\n"
    "R\t1\t2\tQ\t\t1\t0\n"
    "S\t0\t1\t\t\t1\t0\n";

constexpr std::string_view kDisplacements =
    "segment_id\tsample_time\tscaled_displacement\tvalid_sample_mask\n"
    "A\t0\t10\t1\n"
    "B\t1\t20\t1\n"
    "C\t2\t30\t1\n"
    "D\t3\t40\t1\n"
    "E\t1\t50\t1\n"
    "F\t2\t60\t0\n"
    "X\t0\t70\t1\n"
    "Y\t1\t80\t1\n"
    "P\t0\t90\t1\n"
    "Q\t0\t100\t1\n"
    "R\t1\t110\t1\n"
    "S\t0\t120\t1\n";

constexpr std::string_view kCycles =
    "cycle_id\tsegment_sequence\n"
    "XY\tX->Y->X\n"
    "self\tP\n";

}  // namespace

int main() {
  const auto root =
      std::filesystem::temp_directory_path() /
      ("glacier-unit-" + std::to_string(::getpid()));
  std::filesystem::create_directories(root);
  const auto segments = WriteTemp("glacier-segments.tsv", kSegments);
  const auto displacements =
      WriteTemp("glacier-displacements.tsv", kDisplacements);
  const auto cycles = WriteTemp("glacier-cycles.tsv", kCycles);

  std::string error;
  glacier::BuildOptions options;
  auto kernel = glacier::Kernel::LoadFromFiles(segments, displacements, cycles,
                                                options, &error);
  Check(kernel != nullptr, "kernel loads: " + error);
  if (!kernel) {
    return 1;
  }

  Check(kernel->Query("A", "D").verdict == glacier::Verdict::kReachable,
        "A reaches D");
  Check(kernel->Query("S", "S").verdict == glacier::Verdict::kReachable,
        "single usable segment reaches itself");
  Check(kernel->Query("A", "F").verdict == glacier::Verdict::kUnreachable,
        "zero-weight F may not carry transfer");
  Check(kernel->Query("F", "F").verdict == glacier::Verdict::kUnreachable,
        "blocked endpoint is unreachable");
  Check(kernel->Query("Q", "R").verdict == glacier::Verdict::kUnreachable,
        "missing Q may not carry transfer");
  Check(kernel->Query("X", "X").verdict == glacier::Verdict::kInvalid,
        "mutual cycle endpoint is invalid");
  Check(kernel->Query("P", "P").verdict == glacier::Verdict::kInvalid,
        "self cycle is invalid");
  Check(kernel->Query("NOPE", "A").verdict == glacier::Verdict::kInvalid,
        "unknown source is invalid");

  const auto empty =
      kernel->ProcessBatchLines("", "empty", "memory:empty");
  Check(empty.counters.queries == 0, "empty batch has zero queries");

  const auto batch = kernel->ProcessBatchLines(
      "source\ttarget\nA\tD\nA\tD\nA\tF\nX\tY\nbad\n", "main", "memory:main");
  Check(batch.counters.queries == 5, "all five query rows are counted");
  Check(batch.counters.reachable + batch.counters.unreachable +
            batch.counters.invalid ==
        batch.counters.queries,
        "batch counters conserve rows");
  Check(batch.counters.duplicate_queries == 1, "duplicate query is counted");
  Check(batch.settlement.size() == 1, "settlement set is deduplicated");
  Check(batch.resample.size() == 1, "resample set is deduplicated");
  Check(batch.invalid.size() == 2, "invalid set contains cycle and malformed");
  Check(batch.records[0].source_segment_line == 2, "source line evidence");
  Check(batch.records[0].target_segment_line == 5, "target line evidence");

  bool saw_mutual = false;
  bool saw_self = false;
  for (const auto& cycle : kernel->cycles()) {
    if (!cycle.registered && cycle.sequence.size() == 2) {
      saw_mutual = true;
    }
    if (!cycle.registered && cycle.sequence.size() == 1 &&
        cycle.sequence[0] == "P") {
      saw_self = true;
    }
  }
  Check(saw_mutual, "mutual cycle detected");
  Check(saw_self, "self cycle detected");

  std::filesystem::remove(segments);
  std::filesystem::remove(displacements);
  std::filesystem::remove(cycles);
  std::filesystem::remove_all(root);
  if (failures != 0) {
    std::cerr << failures << " unit test(s) failed\n";
    return 1;
  }
  std::cout << "glacier unit tests passed\n";
  return 0;
}
