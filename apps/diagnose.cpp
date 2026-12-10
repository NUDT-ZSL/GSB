#include "celllab/celllab.hpp"

int main(int argc, char** argv) {
  return celllab::diagnoseCli(argc, argv).exit_code;
}
