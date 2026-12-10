cmake_minimum_required(VERSION 3.16)

if(NOT DEFINED CMAKE_CXX_COMPILER AND NOT "$ENV{CXX}" AND EXISTS "/usr/bin/g++-15")
  set(CMAKE_CXX_COMPILER "/usr/bin/g++-15" CACHE FILEPATH "C++ compiler" FORCE)
endif()

project(segmentledger LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

include(CheckIPOSupported)
check_ipo_supported(RESULT ipo_supported OUTPUT ipo_error)
if(ipo_supported)
  set(CMAKE_INTERPROCEDURAL_OPTIMIZATION_RELEASE TRUE)
endif()

add_compile_options(-Wall -Wextra -Wno-unused-parameter -Wno-pedantic)

add_library(segmentledger_core STATIC
  src/util.cpp
  src/declaration.cpp
  src/ledger.cpp
  src/generator.cpp
)
target_include_directories(segmentledger_core PUBLIC
  "${CMAKE_CURRENT_SOURCE_DIR}/include"
)

add_executable(segment_ledger tools/cli_main.cpp)
target_link_libraries(segment_ledger PRIVATE segmentledger_core)

add_executable(segment_bench tools/bench_main.cpp)
target_link_libraries(segment_bench PRIVATE segmentledger_core)

add_executable(segment_tests tests/test_core.cpp)
target_link_libraries(segment_tests PRIVATE segmentledger_core)

enable_testing()
add_test(NAME segment_unit_tests COMMAND segment_tests)

add_custom_target(regen-corpus
  COMMAND segment_ledger gen-corpus "${CMAKE_CURRENT_SOURCE_DIR}/artifacts/corpus"
  DEPENDS segment_ledger
  WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
  COMMENT "Generating deterministic segment-ledger corpora"
)
