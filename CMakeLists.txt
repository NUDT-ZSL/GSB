cmake_minimum_required(VERSION 3.16)
project(birdstream_gateway LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()

add_compile_options(-Wall -Wextra -Wpedantic)

include(FetchContent)
FetchContent_Declare(
  googletest
  URL https://github.com/google/googletest/archive/refs/tags/v1.17.0.tar.gz
)
set(gtest_force_shared_crt ON CACHE BOOL "" FORCE)
set(INSTALL_GTEST OFF CACHE BOOL "" FORCE)
FetchContent_MakeAvailable(googletest)

enable_testing()

add_library(birdstream_core STATIC
  src/protocol.cpp
  src/parser.cpp
  src/sinks.cpp
  src/runner.cpp
  src/generator.cpp
)
target_include_directories(birdstream_core PUBLIC include)

add_executable(birdstream_cli tools/cli_main.cpp)
target_link_libraries(birdstream_cli PRIVATE birdstream_core)

add_executable(birdstream_bench tools/bench_main.cpp)
target_link_libraries(birdstream_bench PRIVATE birdstream_core)

add_executable(birdstream_gen tools/gen_main.cpp)
target_link_libraries(birdstream_gen PRIVATE birdstream_core)

add_executable(birdstream_tests
  tests/test_parser.cpp
  tests/test_chunk_equivalence.cpp
  tests/test_edge_cases.cpp
  tests/test_audit.cpp
  tests/test_perf.cpp
)
target_include_directories(birdstream_tests PRIVATE tests)
target_link_libraries(birdstream_tests PRIVATE birdstream_core GTest::gtest GTest::gtest_main)

include(GoogleTest)
gtest_discover_tests(birdstream_tests
  PROPERTIES TIMEOUT 120
  WORKING_DIRECTORY "${CMAKE_SOURCE_DIR}")
target_compile_definitions(birdstream_tests PRIVATE
  BIRDSTREAM_SOURCE_DIR="${CMAKE_SOURCE_DIR}")

# 重新生成工程自带字节样本：cmake --build build --target regen-samples
add_custom_target(regen-samples
  COMMAND birdstream_gen "${CMAKE_SOURCE_DIR}/samples"
  DEPENDS birdstream_gen
  WORKING_DIRECTORY "${CMAKE_SOURCE_DIR}"
  COMMENT "Regenerating bundled acoustic-call event stream samples")
