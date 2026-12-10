cmake_minimum_required(VERSION 3.16)

project(energy_ledger CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

add_compile_options(-Wall -Wextra -Wno-unused-parameter -Wno-pedantic)

find_package(Threads REQUIRED)

list(APPEND CMAKE_PREFIX_PATH
  "$ENV{HOME}/.local/gtest-1.17"
  "/home/liang/.local/gtest-1.17"
  "/tmp/gtest-debs/extracted/usr"
  "${CMAKE_CURRENT_SOURCE_DIR}/third_party/gtest"
)

add_library(energyledger_core STATIC
  src/util.cpp
  src/ledger.cpp
  src/engine.cpp
  src/generator.cpp
  src/report.cpp
)

target_include_directories(energyledger_core PUBLIC
  "${CMAKE_CURRENT_SOURCE_DIR}/include"
)
target_link_libraries(energyledger_core PUBLIC Threads::Threads)

add_executable(energy_ledger tools/cli_main.cpp)
target_link_libraries(energy_ledger PRIVATE energyledger_core)

add_executable(energy_tests tests/test_core.cpp)
target_link_libraries(energy_tests PRIVATE energyledger_core)

enable_testing()
add_test(NAME energy_core_unit COMMAND energy_tests)

find_package(GTest QUIET CONFIG)
if(GTest_FOUND)
  add_executable(energy_gtest tests/test_gtest.cpp)
  target_link_libraries(energy_gtest PRIVATE energyledger_core GTest::gtest_main)
  add_test(NAME energy_google_test COMMAND energy_gtest)
  message(STATUS "GoogleTest found: ${GTest_DIR}")
else()
  message(STATUS "GoogleTest not found; built-in energy_tests remains available")
endif()

add_custom_target(generate-standard-corpus
  COMMAND energy_ledger generate-corpus
          --out "${CMAKE_CURRENT_SOURCE_DIR}/artifacts/corpus/standard"
          --seed 20261211
  DEPENDS energy_ledger
  WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
  COMMENT "Generate deterministic standard energy ledger corpus"
)
