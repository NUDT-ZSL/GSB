#pragma once

#include <cstddef>
#include <cstdint>
#include <memory>
#include <ostream>
#include <string>
#include <string_view>

#include "gsb/model.h"

namespace gsb {

struct AuditOptions {
  bool enabled = false;
  std::string directory = ".gsb-audit";
  std::uint64_t max_bytes = 256ull * 1024ull * 1024ull;
  std::uint64_t segment_bytes = 8ull * 1024ull * 1024ull;
};

struct KernelOptions {
  AuditOptions audit;
};

// Incremental, chunk-boundary-independent parser. Call feed() with arbitrary
// byte slices in arrival order, then finish() exactly once. Only complete
// fragments affect the active set.
class Kernel {
 public:
  explicit Kernel(KernelOptions options = {});
  ~Kernel();

  Kernel(Kernel&&) noexcept;
  Kernel& operator=(Kernel&&) noexcept;

  Kernel(const Kernel&) = delete;
  Kernel& operator=(const Kernel&) = delete;

  void feed(const void* data, std::size_t size);
  void feed(std::string_view bytes);
  void finish();

  Snapshot snapshot() const;

  // Streams the same JSON document as snapshot(), without materializing an
  // intermediate Snapshot copy. extra_members is an optional comma-separated
  // object member list inserted at the root level.
  void writeSnapshotJson(std::ostream& out, bool pretty = false,
                         std::string_view extra_members = {}) const;

 private:
  class Impl;
  std::unique_ptr<Impl> impl_;
};

}  // namespace gsb
