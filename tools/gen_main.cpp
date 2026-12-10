#include <filesystem>
#include <fstream>
#include <iostream>

#include "birdstream/generator.hpp"

int main(int argc, char** argv) {
  std::filesystem::path dir = argc > 1 ? argv[1] : "samples";
  std::filesystem::create_directories(dir);

  struct Job {
    const char* name;
    birdstream::GenConfig config;
  };
  birdstream::GenConfig mainConfig;
  mainConfig.targetBytes = 800 * 1024;
  birdstream::GenConfig largeConfig;
  largeConfig.targetBytes = 4 * 1024 * 1024;

  std::ofstream mainOut(dir / "acoustic_events_800k.bs");
  mainOut << birdstream::generateStream(mainConfig);
  std::ofstream largeOut(dir / "acoustic_events_4m.bs");
  largeOut << birdstream::generateStream(largeConfig);
  std::ofstream edgeOut(dir / "edge_cases.bs");
  edgeOut << birdstream::generateEdgeStream();
  std::ofstream stressOut(dir / "stress_cases.bs");
  stressOut << birdstream::generateStressStream();

  std::cout << "samples written to " << dir.string() << '\n';
  return 0;
}
