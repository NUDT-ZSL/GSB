cmake_minimum_required(VERSION 3.16)

# This evaluation image keeps a stale ~/.local/bin/g++ wrapper that points at a
# removed relay toolchain. Prefer the system GCC 15 when the caller did not pick
# a compiler explicitly (CXX env / -DCMAKE_CXX_COMPILER).
if(NOT DEFINED CMAKE_CXX_COMPILER AND NOT "$ENV{CXX}" AND EXISTS "/usr/bin/g++-15")
  set(CMAKE_CXX_COMPILER "/usr/bin/g++-15" CACHE FILEPATH "C++ compiler" FORCE)
endif()

project(chessstream LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

add_compile_options(-Wall -Wextra -Wpedantic -Wno-unused-parameter)

# ---------------------------------------------------------------------------
# GoogleTest: use an explicit source tree when provided (offline reuse),
# otherwise fetch the same pinned release used by the reference toolchain.
# ---------------------------------------------------------------------------
include(FetchContent)

set(CHESSSTREAM_GTEST_SRC "" CACHE PATH "Existing googletest source directory")
if(NOT CHESSSTREAM_GTEST_SRC AND DEFINED ENV{CHESSSTREAM_GTEST_SRC})
  set(CHESSSTREAM_GTEST_SRC "$ENV{CHESSSTREAM_GTEST_SRC}")
endif()

if(CHESSSTREAM_GTEST_SRC AND EXISTS "${CHESSSTREAM_GTEST_SRC}/CMakeLists.txt")
  FetchContent_Declare(googletest SOURCE_DIR "${CHESSSTREAM_GTEST_SRC}")
else()
  FetchContent_Declare(
    googletest
    URL https://github.com/google/googletest/archive/refs/tags/v1.17.0.tar.gz
  )
endif()
set(gtest_force_shared_crt ON CACHE BOOL "" FORCE)
set(INSTALL_GTEST OFF CACHE BOOL "" FORCE)
FetchContent_MakeAvailable(googletest)

enable_testing()

# ---------------------------------------------------------------------------
# Core streaming receiver library
# ---------------------------------------------------------------------------
add_library(chessstream_core STATIC
  src/protocol.cpp
  src/store.cpp
  src/receiver.cpp
  src/generator.cpp
  src/scheduler.cpp
  src/runner.cpp
  src/ledger.cpp
)
target_include_directories(chessstream_core PUBLIC
  "${CMAKE_CURRENT_SOURCE_DIR}/include")
target_compile_definitions(chessstream_core PUBLIC
  CHESSSTREAM_SOURCE_DIR="${CMAKE_CURRENT_SOURCE_DIR}")

# ---------------------------------------------------------------------------
# Command line tools
# ---------------------------------------------------------------------------
add_executable(chess_gen tools/gen_main.cpp)
target_link_libraries(chess_gen PRIVATE chessstream_core)

add_executable(chess_bench tools/bench_main.cpp)
target_link_libraries(chess_bench PRIVATE chessstream_core)

add_executable(chess_acceptance tools/acceptance_main.cpp)
target_link_libraries(chess_acceptance PRIVATE chessstream_core)

add_executable(chess_cli tools/cli_main.cpp)
target_link_libraries(chess_cli PRIVATE chessstream_core)

# Regenerate the local corpora into artifacts/corpus.
add_custom_target(regen-corpus
  COMMAND chess_gen "${CMAKE_CURRENT_SOURCE_DIR}/artifacts/corpus"
  DEPENDS chess_gen
  WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
  COMMENT "Generating chessstream scale/fault/edge corpora")

# ---------------------------------------------------------------------------
# GoogleTest suite
# ---------------------------------------------------------------------------
add_executable(chess_tests
  tests/test_protocol.cpp
  tests/test_tree.cpp
  tests/test_chunk_equivalence.cpp
  tests/test_fault_boundary.cpp
  tests/test_ledger_audit.cpp
  tests/test_perf.cpp
)
target_include_directories(chess_tests PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/tests")
target_link_libraries(chess_tests PRIVATE chessstream_core GTest::gtest GTest::gtest_main)

include(GoogleTest)
gtest_discover_tests(chess_tests
  PROPERTIES TIMEOUT 600
  WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}")

# End-to-end acceptance driver: full 24-32 MiB corpus, five split shapes,
# fault isolation, boundaries, ledger size and perf/memory gates.
add_test(NAME full_acceptance
  COMMAND chess_acceptance --artifact-dir "${CMAKE_CURRENT_SOURCE_DIR}/artifacts/runs"
  WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}")
set_tests_properties(full_acceptance PROPERTIES TIMEOUT 900)
