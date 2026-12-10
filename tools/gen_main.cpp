#include <cstdint>
#include <algorithm>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>

#include "chessstream/generator.hpp"

using namespace chessstream;
namespace fs = std::filesystem;

namespace {

void writeBinaryFile(const fs::path& path, const std::string& bytes) {
  std::ofstream out(path, std::ios::binary | std::ios::trunc);
  if (!out) throw std::runtime_error("cannot write " + path.string());
  out.write(bytes.data(), static_cast<std::streamsize>(bytes.size()));
  if (!out) throw std::runtime_error("write failed " + path.string());
}

void printCorpus(const std::string& label, const Corpus& corpus) {
  std::uint64_t nodes = 0;
  std::uint32_t minNodes = 9999, maxNodes = 0;
  for (const PlannedBranch& branch : corpus.branches) {
    nodes += branch.nodes.size();
    minNodes = std::min(minNodes, static_cast<std::uint32_t>(branch.nodes.size()));
    maxNodes = std::max(maxNodes, static_cast<std::uint32_t>(branch.nodes.size()));
  }
  std::cout << label << ": bytes=" << corpus.bytes.size()
            << " (" << corpus.bytes.size() / (1024.0 * 1024.0) << " MiB)"
            << " branches=" << corpus.branches.size()
            << " nodes=" << nodes << " nodes/branch=[" << minNodes << ","
            << maxNodes << "]\n";
}

}  // namespace

int main(int argc, char** argv) {
  try {
    fs::path dir = argc > 1 ? fs::path(argv[1])
                            : fs::path(CHESSSTREAM_SOURCE_DIR) / "artifacts" /
                                  "corpus";
    fs::create_directories(dir);

    Corpus scale = generateScaleCorpus();
    writeBinaryFile(dir / "chess_scale.bin", scale.bytes);
    printCorpus("chess_scale ", scale);

    Corpus fault = generateFaultCorpus();
    writeBinaryFile(dir / "chess_fault.bin", fault.bytes);
    printCorpus("chess_fault ", fault);

    Corpus single = generateSingleBranchCorpus();
    writeBinaryFile(dir / "edge_single.bin", single.bytes);
    printCorpus("edge_single ", single);

    Corpus samePos = generateSamePositionIdCorpus();
    writeBinaryFile(dir / "edge_same_position.bin", samePos.bytes);
    printCorpus("edge_samepos", samePos);

    std::string empty = generateEmptyStream();
    writeBinaryFile(dir / "edge_empty.bin", empty);
    std::string malformed = generateBlockMalformedStream();
    writeBinaryFile(dir / "edge_block_malformed.bin", malformed);
    std::string mini = generateMiniStream();
    writeBinaryFile(dir / "mini.bin", mini);

    std::cout << "edge_empty: bytes=0\n";
    std::cout << "edge_block_malformed: bytes=" << malformed.size() << "\n";
    std::cout << "mini: bytes=" << mini.size() << "\n";
    std::cout << "corpus written to " << dir.string() << '\n';
    return 0;
  } catch (const std::exception& error) {
    std::cerr << "chess_gen failed: " << error.what() << '\n';
    return 1;
  }
}
