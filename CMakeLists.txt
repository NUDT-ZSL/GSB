cmake_minimum_required(VERSION 3.20)
project(nightwatch_archive LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

include(CheckIPOSupported)
check_ipo_supported(RESULT NW_IPO_SUPPORTED)
if(NW_IPO_SUPPORTED)
  set(CMAKE_INTERPROCEDURAL_OPTIMIZATION_RELEASE ON)
endif()

option(NW_BUILD_TESTS "Build the small C++ unit test executable" ON)
option(NW_NATIVE "Build with -march=native" OFF)

add_library(nightwatch_core
  src/archive.cpp
  src/sha256.cpp
)

target_include_directories(nightwatch_core PUBLIC
  ${CMAKE_CURRENT_SOURCE_DIR}/include
)

target_compile_options(nightwatch_core PRIVATE
  -O3
  -Wall
  -Wextra
  -Wpedantic
)

if(NW_NATIVE)
  target_compile_options(nightwatch_core PRIVATE -march=native)
endif()

add_executable(nightarchive tools/cli_main.cpp)
target_link_libraries(nightarchive PRIVATE nightwatch_core)
target_compile_options(nightarchive PRIVATE -O3 -Wall -Wextra)

add_executable(nightarchive_bench tools/bench_main.cpp)
target_link_libraries(nightarchive_bench PRIVATE nightwatch_core)
target_compile_options(nightarchive_bench PRIVATE -O3 -Wall -Wextra)

if(NW_NATIVE)
  target_compile_options(nightarchive PRIVATE -march=native)
  target_compile_options(nightarchive_bench PRIVATE -march=native)
endif()

if(NW_BUILD_TESTS)
  enable_testing()
  add_executable(nightwatch_tests tests/test_core.cpp)
  target_link_libraries(nightwatch_tests PRIVATE nightwatch_core)
  target_compile_definitions(nightwatch_tests PRIVATE
    NW_SOURCE_DIR="${CMAKE_CURRENT_SOURCE_DIR}"
  )
  target_compile_options(nightwatch_tests PRIVATE -O2 -Wall -Wextra)
  add_test(NAME nightwatch_core COMMAND nightwatch_tests)
endif()
