#include "celllab/celllab.hpp"

int main(int argc, char** argv) {
  return celllab::queryCli(argc, argv).exit_code;
}
