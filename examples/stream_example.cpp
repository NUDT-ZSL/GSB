#include "ocean/attribution.hpp"
#include "ocean/reference.hpp"
#include "ocean/types.hpp"

#include <iostream>
#include <string>
#include <vector>

using namespace ocean;

namespace {

class PrintSink final : public AccountSink {
 public:
  std::size_t count = 0;
  void emit(const ObjectRecord& r) override {
    ++count;
    std::cout << "record doc=" << r.doc_index << " depth=" << r.depth
              << " key=[" << r.key_token.start << ',' << r.key_token.end << ')'
              << " open=" << r.open_offset << " close="
              << (r.end_type == EndType::MatchedBrace ? std::to_string(r.close_offset)
                                                      : std::string("eof"))
              << " end=" << endTypeName(r.end_type)
              << " path=" << r.key_path << '\n';
  }
};

std::string sampleStream() {
  return R"({
  "mission:name": "海洋滑翔机示例",
  "metadata": {
    "glider:id": "海翼-01",
    "多字节键": "深度区间 100\u7c73"
  },
  "samples": [
    {"depth:m": 10.5, "note": "切断在多字节中"}
  ]
}
@@OCEAN_DOC_END@@

{
  "doc:type": "task_parameters",
  "parameter": {"depth:limit": 7000}
}
@@OCEAN_DOC_END@@
)";
}

int runEmbedded() {
  const std::string stream = sampleStream();
  PrintSink sink;
  StreamingAttributor kernel(sink);

  std::vector<PendingIdentity> pending;
  std::size_t last_pending = 0;
  std::cout << "Feeding " << stream.size() << " bytes in 2-byte chunks with zero chunks...\n";
  kernel.feed(nullptr, 0);
  for (std::size_t offset = 0; offset < stream.size(); offset += 2) {
    std::size_t length = std::min<std::size_t>(2, stream.size() - offset);
    kernel.feed(stream.data() + offset, length);
    kernel.feed("", 0);
    kernel.collectPendingIdentities(pending);
    if (pending.size() != last_pending) {
      std::cout << "  offset=" << kernel.bytesProcessed() << " pending=" << pending.size() << '\n';
      for (const auto& p : pending) {
        std::cout << "    suspend doc=" << p.doc_index << " depth=" << p.depth
                  << " key=[" << p.key_token.start << ',' << p.key_token.end << ')'
                  << " open=" << p.open_offset << '\n';
      }
      last_pending = pending.size();
    }
  }
  kernel.finish();

  ReferenceResult truth = parseWholeStream(stream);
  std::cout << "kernel records=" << sink.count << " whole-reference records=" << truth.records.size()
            << " final pending=" << kernel.pendingObjectCount() << '\n';
  return sink.count == truth.records.size() && kernel.pendingObjectCount() == 0 ? 0 : 1;
}

int runFile(const std::string& path, const std::string& mode_name) {
  ChunkMode mode;
  if (!parseChunkMode(mode_name, mode)) {
    std::cerr << "unknown mode: " << mode_name << '\n';
    return 2;
  }
  PrintSink sink;
  std::vector<PendingView> pending;
  PipelineStats stats = runFilePipeline(path, mode, 20261209, &sink, "", &pending, false);
  std::cout << "file=" << path << " mode=" << chunkModeName(mode)
            << " bytes=" << stats.input_bytes << " chunks=" << stats.chunks
            << " records=" << stats.records << " pending=" << pending.size()
            << " rss_kb=" << stats.peak_rss_kb << '\n';
  return pending.empty() ? 0 : 1;
}

}  // namespace

int main(int argc, char** argv) {
  try {
    if (argc >= 2) return runFile(argv[1], argc >= 3 ? argv[2] : "byte");
    return runEmbedded();
  } catch (const std::exception& error) {
    std::cerr << "example failed: " << error.what() << '\n';
    return 1;
  }
}
