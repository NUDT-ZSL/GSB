cmake_minimum_required(VERSION 3.20)

project(tvstep LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

option(TVSTEP_BUILD_TESTS "Build the test executable" ON)
option(TVSTEP_BUILD_BENCH "Build the standalone benchmark driver" ON)

add_library(tvstep_core
  src/parser.cpp
  src/protocol.cpp
)
target_include_directories(tvstep_core PUBLIC include)
target_compile_options(tvstep_core PRIVATE
  $<$<CXX_COMPILER_ID:GNU,Clang>:-Wall -Wextra -Wpedantic -Wconversion -Wshadow>
)

add_executable(tvstep tools/tvstep_cli.cpp)
target_link_libraries(tvstep PRIVATE tvstep_core)
target_compile_options(tvstep PRIVATE
  $<$<CXX_COMPILER_ID:GNU,Clang>:-Wall -Wextra -Wpedantic>
)

if(TVSTEP_BUILD_BENCH)
  add_executable(tvstep_bench tools/tvstep_bench.cpp)
  target_link_libraries(tvstep_bench PRIVATE tvstep_core)
endif()

if(TVSTEP_BUILD_TESTS)
  find_package(GTest QUIET)
  if(GTest_FOUND)
    add_executable(tvstep_tests tests/test_parser.cpp)
    target_link_libraries(tvstep_tests PRIVATE tvstep_core GTest::gtest GTest::gtest_main)
  else()
    add_executable(tvstep_tests tests/test_parser.cpp)
    target_link_libraries(tvstep_tests PRIVATE tvstep_core)
    target_compile_definitions(tvstep_tests PRIVATE TVSTEP_MINIMAL_TEST_MAIN=1)
  endif()
  include(CTest)
  add_test(NAME tvstep_tests COMMAND tvstep_tests)
endif()

install(TARGETS tvstep tvstep_core)
