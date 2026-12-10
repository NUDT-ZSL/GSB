#include "celllab/celllab.hpp"

int main(int argc, char** argv) {
  return celllab::generateCli(argc, argv).exit_code;
}
